import AppKit
import WebKit
import PDFKit
import Vision
import ImageIO
import UniformTypeIdentifiers
import CoreText

/// Only the personal workspace may request a picker. JavaScript supplies no path or bytes.
@MainActor
final class LocalMedia: NSObject, WKScriptMessageHandlerWithReply {
    private weak var workspace: Workspace?
    private var busy = false

    init(_ workspace: Workspace) { self.workspace = workspace }

    private func trusted(_ message: WKScriptMessage, _ owner: Workspace, _ origin: URL) -> Bool {
        let frame = message.frameInfo
        let source = frame.securityOrigin
        return !owner.example && !owner.failed && !owner.app.quitting && owner.origin == origin &&
            message.name == "aiOSMedia" && frame.isMainFrame && source.protocol == "http" &&
            source.host == "127.0.0.1" && source.port == origin.port && message.webView != nil &&
            message.webView === owner.browser && owner.allowed(owner.browser?.url) &&
            owner.browser?.url?.path != "/monitor"
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping @MainActor @Sendable (Any?, String?) -> Void) {
        guard message.body as? String == "choose", let owner = workspace,
              let origin = owner.origin, trusted(message, owner, origin) else {
            replyHandler(nil, "Open the Mac workspace to extract text.")
            return
        }
        guard !busy, owner.window.attachedSheet == nil else {
            replyHandler(nil, "Finish the current selection first.")
            return
        }
        busy = true
        Task {
            defer { busy = false }
            do {
                guard await owner.service.healthy(origin), trusted(message, owner, origin) else {
                    throw LaunchFailure("Reconnect to the Mac workspace first.")
                }
                if App.smoke { replyHandler(NSNull(), nil); return }
                let panel = NSOpenPanel()
                panel.allowedContentTypes = [.pdf, .jpeg, .png, .heic]
                panel.resolvesAliases = false
                panel.title = "Extract Text on This Mac"
                panel.prompt = "Extract Text"
                panel.message = "Choose a PDF (up to 100 pages) or a still image, up to 50 MiB. Review the extracted text before saving it."
                guard await panel.beginSheetModal(for: owner.window) == .OK, let url = panel.url else {
                    replyHandler(NSNull(), nil)
                    return
                }
                guard trusted(message, owner, origin) else { throw LaunchFailure("The workspace changed. Try again.") }
                let result = try await Task.detached(priority: .userInitiated) { try MediaText.read(url) }.value
                guard await owner.service.healthy(origin), trusted(message, owner, origin) else {
                    throw LaunchFailure("The workspace changed. Choose the file again.")
                }
                replyHandler(result, nil)
            } catch let error as LaunchFailure {
                replyHandler(nil, error.localizedDescription)
            } catch {
                replyHandler(nil, "Couldn’t read this file. Check access or choose a different PDF or image.")
            }
        }
    }
}

private enum MediaText {
    private static let limit = 50 * 1024 * 1024
    private static let tooLong = LaunchFailure("Extracted text exceeds 250,000 UTF-8 bytes. Split the file and try again.")

    static func read(_ url: URL) throws -> [String: String] {
        let fd = Darwin.open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard fd >= 0 else { throw LaunchFailure("Choose a readable file, skipping links.") }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
              info.st_size <= limit, let bytes = try handle.read(upToCount: limit + 1), bytes.count <= limit else {
            throw LaunchFailure("Choose a non-empty PDF or still image up to 50 MiB.")
        }
        let content: String
        switch url.pathExtension.lowercased() {
        case "pdf": content = try pdf(bytes)
        case "jpg", "jpeg", "png", "heic":
            guard let source = CGImageSourceCreateWithData(bytes as CFData, nil),
                  let type = CGImageSourceGetType(source) as String?,
                  [UTType.png, .jpeg, .heic].contains(where: { $0.identifier == type }),
                  CGImageSourceGetCount(source) == 1 else {
                throw LaunchFailure("Choose a single still PNG, JPEG, or HEIC image.")
            }
            let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                            kCGImageSourceCreateThumbnailWithTransform: true,
                                            kCGImageSourceThumbnailMaxPixelSize: 4096]
            guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else {
                throw LaunchFailure("This image couldn’t be decoded.")
            }
            content = try recognize(image)
        default: throw LaunchFailure("Choose a PDF, PNG, JPEG, or HEIC file.")
        }
        return try validated(name: url.lastPathComponent + ".txt", content: content)
    }

    private static func validated(name: String, content: String) throws -> [String: String] {
        let unsafe = CharacterSet.controlCharacters.union(.illegalCharacters).union(CharacterSet(charactersIn: "/\\:"))
        guard name.unicodeScalars.count <= 128, name.rangeOfCharacter(from: unsafe) == nil else {
            throw LaunchFailure("Use a simple filename of up to 124 characters before adding .txt.")
        }
        guard content.utf8.count <= 250_000 else { throw tooLong }
        guard !content.contains("\0"), !content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw LaunchFailure("No usable text found. Try a clearer image or a different PDF.")
        }
        return ["name": name, "content": content]
    }

    private static func recognize(_ image: CGImage) throws -> String {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.automaticallyDetectsLanguage = true
        request.usesLanguageCorrection = true
        do { try VNImageRequestHandler(cgImage: image).perform([request]) }
        catch { throw LaunchFailure("Text recognition failed on this Mac. Try a clearer image.") }
        return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
    }

    private static func pdf(_ data: Data) throws -> String {
        guard let document = PDFDocument(data: data) else { throw LaunchFailure("This PDF couldn’t be opened.") }
        guard !document.isLocked, document.allowsCopying else {
            throw LaunchFailure("This PDF is locked or does not allow copying.")
        }
        guard (1...100).contains(document.pageCount) else { throw LaunchFailure("Choose a PDF with 1–100 pages.") }
        var output = ""
        var hasText = false
        for index in 0..<document.pageCount {
            let text = try autoreleasepool { () throws -> String in
                guard let page = document.page(at: index) else {
                    throw LaunchFailure("Couldn’t read PDF page \(index + 1).")
                }
                if let text = page.string, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    return text
                }
                guard let ref = page.pageRef else { throw LaunchFailure("Couldn’t render PDF page \(index + 1).") }
                let bounds = ref.getBoxRect(.cropBox)
                let rotated = abs(ref.rotationAngle % 180) == 90
                let width = rotated ? bounds.height : bounds.width
                let height = rotated ? bounds.width : bounds.height
                guard width.isFinite, height.isFinite, width >= 1, height >= 1 else {
                    throw LaunchFailure("Invalid dimensions on PDF page \(index + 1).")
                }
                let scale = 3000 / max(width, height)
                let w = Int(width * scale), h = Int(height * scale)
                guard let ctx = bitmap(w, h) else { throw LaunchFailure("Couldn’t allocate a PDF preview.") }
                let rect = CGRect(x: 0, y: 0, width: w, height: h)
                ctx.concatenate(ref.getDrawingTransform(.cropBox, rect: rect, rotate: 0, preserveAspectRatio: true))
                ctx.drawPDFPage(ref)
                guard let image = ctx.makeImage() else { throw LaunchFailure("Couldn’t render a PDF page.") }
                return try recognize(image)
            }
            if index > 0 { output += "\n\n" }
            if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                output += "[No text detected on page \(index + 1)]"
            } else {
                hasText = true
                output += text
            }
            if output.utf8.count > 250_000 { throw tooLong }
        }
        guard hasText else { throw LaunchFailure("No text detected on any page. Try a clearer PDF.") }
        return output
    }

    private static func bitmap(_ width: Int, _ height: Int) -> CGContext? {
        guard width > 0, height > 0, let context = CGContext(data: nil, width: width, height: height,
                bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return nil }
        context.setFillColor(gray: 1, alpha: 1)
        context.fill(CGRect(x: 0, y: 0, width: width, height: height))
        return context
    }
}

// Exercises the production picker-to-text path with disposable, computer-generated fixtures.
extension LocalMedia {
    nonisolated static func checkExtraction() throws {
        try MediaText.checkExtraction()
    }
}

private extension MediaText {
    static func checkExtraction() throws {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: folder, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: folder) }
        let problem = LaunchFailure("Couldn’t create the local media test fixtures.")
        func draw(_ text: String, in context: CGContext) {
            let font = CTFontCreateWithName("Helvetica-Bold" as CFString, 68, nil)
            let line = NSAttributedString(string: text, attributes: [NSAttributedString.Key(kCTFontAttributeName as String): font])
            context.setFillColor(gray: 0, alpha: 1)
            context.textPosition = CGPoint(x: 65, y: 83)
            CTLineDraw(CTLineCreateWithAttributedString(line), context)
        }
        guard let context = bitmap(960, 220) else { throw problem }
        draw("LOCAL MEDIA TEST", in: context)
        guard let image = context.makeImage() else { throw problem }
        for (suffix, type) in [("png", UTType.png), ("jpg", .jpeg), ("heic", .heic)] {
            let url = folder.appendingPathComponent("Scan.\(suffix)")
            guard let destination = CGImageDestinationCreateWithURL(url as CFURL, type.identifier as CFString, 1, nil) else {
                throw problem
            }
            CGImageDestinationAddImage(destination, image, nil)
            guard CGImageDestinationFinalize(destination) else { throw problem }
            let output = try read(url)
            guard output["name"] == "Scan.\(suffix).txt", output["content"]?.contains("LOCAL MEDIA TEST") == true else {
                throw LaunchFailure("Image recognition test failed for \(suffix).")
            }
            print("AI OS \(suffix) OCR OK")
        }
        let file = folder.appendingPathComponent("Mixed.pdf")
        var box = CGRect(x: 0, y: 0, width: 960, height: 220)
        guard let pdf = CGContext(file as CFURL, mediaBox: &box, nil) else { throw problem }
        pdf.beginPDFPage(nil)
        draw("DIGITAL PAGE", in: pdf)
        pdf.endPDFPage()
        pdf.beginPDFPage(nil)
        pdf.draw(image, in: box)
        pdf.endPDFPage()
        pdf.beginPDFPage(nil)
        pdf.endPDFPage()
        pdf.closePDF()
        let extracted = try read(file)
        guard extracted["name"] == "Mixed.pdf.txt",
              let text = extracted["content"], text.contains("DIGITAL PAGE"), text.contains("LOCAL MEDIA TEST"),
              text.contains("[No text detected on page 3]") else {
            throw LaunchFailure("PDF text and scan test failed.")
        }
        let exact = String(repeating: "é", count: 125_000)
        _ = try validated(name: "Test.txt", content: exact)
        guard (try? validated(name: "Test.txt", content: exact + "a")) == nil,
              (try? validated(name: "unsafe/filename.txt", content: "a")) == nil,
              (try? validated(name: "ok.txt", content: "  ")) == nil else {
            throw LaunchFailure("Media input limits failed.")
        }
        print("AI OS PDF selectable text and scanned page, UTF-8 and filename safeguards OK")
    }
}
