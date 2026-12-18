import AppKit
import WebKit
import UniformTypeIdentifiers

@main @MainActor
final class App: NSObject, NSApplicationDelegate {
    static let smoke = CommandLine.arguments.contains("--test") || CommandLine.arguments.contains("--test-container")
    var sessions = [Bool: Workspace]()
    var quitting = false
    let recovery = DraftRecovery()
    private var stoppingExample = false

    lazy var selectionShortcut = SelectionShortcut { [weak self] text in
        guard let self, !self.quitting else { return }
        if !App.smoke { NSApp.activate(ignoringOtherApps: true) }
        self.native()
        self.sessions[false]?.ask(text: text)
    }

    static func main() {
        let app = NSApplication.shared
        let delegate = App()
        app.setActivationPolicy(.regular)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }

    func applicationWillFinishLaunching(_ notification: Notification) {
        if !App.smoke { NSApp.servicesProvider = selectionShortcut }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let bar = NSMenu()
        func menu(_ title: String) -> NSMenu {
            let item = bar.addItem(withTitle: title, action: nil, keyEquivalent: "")
            let menu = NSMenu(title: title)
            item.submenu = menu
            return menu
        }
        let app = menu("AI OS")
        app.addItem(withTitle: "About AI OS", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        let services = NSMenu(title: "Services")
        app.addItem(withTitle: "Services", action: nil, keyEquivalent: "").submenu = services
        NSApp.servicesMenu = services
        app.addItem(.separator())
        app.addItem(withTitle: "Hide AI OS", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "Quit AI OS", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let file = menu("File")
        file.addItem(withTitle: "Open Workspace", action: #selector(native), keyEquivalent: "1")
        file.addItem(withTitle: "Open Example Container", action: #selector(example), keyEquivalent: "2")
        file.addItem(withTitle: "Stop Example Container…", action: #selector(stopExample), keyEquivalent: "")
        file.addItem(.separator())
        if !App.smoke { selectionShortcut.install(in: file) }
        file.addItem(withTitle: "Ask AI OS About Copied Text", action: #selector(askCopied), keyEquivalent: "")
        file.addItem(withTitle: "Ask AI OS About Files…", action: #selector(askFiles), keyEquivalent: "o")
        file.addItem(.separator())
        recovery.install(in: file)
        file.addItem(withTitle: "Show Mac Agent Folder in Finder", action: #selector(reveal), keyEquivalent: "")
        file.addItem(.separator())
        file.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        let edit = menu("Edit")
        for (title, action, key) in [("Undo","undo:","z"), ("Redo","redo:","Z"), ("Cut","cut:","x"),
                                     ("Copy","copy:","c"), ("Paste","paste:","v"), ("Select All","selectAll:","a")] {
            edit.addItem(withTitle: title, action: Selector(action), keyEquivalent: key)
        }
        let window = menu("Window")
        window.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        window.addItem(withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        window.addItem(.separator())
        NSApp.windowsMenu = window
        NSApp.mainMenu = bar
        show(CommandLine.arguments.contains("--test-container"))
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc func native() { show(false) }
    @objc func example() {
        guard !stoppingExample else { NSSound.beep(); return }
        show(true)
    }
    @objc func stopExample() {
        guard !stoppingExample else { return }
        let alert = NSAlert()
        alert.messageText = "Stop the example container?"
        alert.informativeText = "This closes the Docker workspace and interrupts active tasks. Saved data stays in Docker. Unsent drafts will be lost."
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: "Stop Example")
        guard alert.runModal() == .alertSecondButtonReturn else { return }
        stoppingExample = true
        Task {
            defer { stoppingExample = false }
            if let session = sessions.removeValue(forKey: true) {
                session.window.close()
                await session.stop()
            }
            do { try await Service(example: true).stopExample() }
            catch { NSApp.presentError(error) }
        }
    }
    @objc func reveal() {
        if let folder = sessions[false]?.service.agentFolder { NSWorkspace.shared.open(folder) }
        else { NSSound.beep() }
    }

    @objc func askCopied() {
        native()
        sessions[false]?.ask(text: NSPasteboard.general.string(forType: .string) ?? "")
    }

    @objc func askFiles() {
        native()
        guard let session = sessions[false] else { return }
        let panel = NSOpenPanel()
        panel.title = "Ask AI OS About Files"
        panel.message = "Choose up to four UTF-8 text files, each 250 KB or smaller. Review them before importing."
        panel.allowsMultipleSelection = true
        panel.resolvesAliases = false
        panel.prompt = "Review"
        panel.beginSheetModal(for: session.window) { result in
            if result == .OK { session.ask(urls: panel.urls) }
        }
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        native()
        sessions[false]?.ask(urls: urls)
    }

    func show(_ example: Bool) {
        if sessions[example] == nil { sessions[example] = Workspace(app: self, example: example) }
        sessions[example]?.window.makeKeyAndOrderFront(nil)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows visible: Bool) -> Bool {
        if !visible { native() }
        return true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if !quitting {
            quitting = true
            selectionShortcut.stop()
            recovery.discard()
            Task {
                for session in sessions.values { await session.stop() }
                sender.reply(toApplicationShouldTerminate: true)
            }
        }
        return .terminateLater
    }
}

@MainActor
final class Workspace: NSObject, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, NSWindowDelegate {
    let window: NSWindow
    let example: Bool
    unowned let app: App
    var service: Service
    var task: Task<Void,Never>?
    var origin: URL?
    var browser: WKWebView?
    var monitor: NSWindow?
    var downloads = [WKDownload: (temporary: URL, destination: URL)]()
    var failed = false

    private var openingSelection = false

    // Keep the companion's selection limits and never pass paths into the page.
    private nonisolated static func readSelection(_ url: URL) throws -> [String: String] {
        let name = url.lastPathComponent
        let simple = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard url.isFileURL, !["", ".", ".."].contains(simple), name.unicodeScalars.count <= 128,
              !name.contains("\\"), name.rangeOfCharacter(from: .controlCharacters) == nil else {
            throw LaunchFailure("Choose local files with simple names of up to 128 characters.")
        }
        let fd = Darwin.open(url.path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)
        guard fd >= 0 else { throw LaunchFailure("Couldn’t open a selected file. Check access and skip links.") }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG else {
            throw LaunchFailure("Choose regular text files, skipping folders and links.")
        }
        guard info.st_size <= 250_000, var bytes = try handle.read(upToCount: 250_001), bytes.count <= 250_000 else {
            throw LaunchFailure("Choose non-empty files of at most 250 KB each.")
        }
        if bytes.starts(with: [0xef, 0xbb, 0xbf]) { bytes.removeFirst(3) }
        guard let text = String(data: bytes, encoding: .utf8), !text.contains("\0"),
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw LaunchFailure("Choose non-empty UTF-8 text files.")
        }
        return ["name": name, "text": text]
    }

    func ask(text: String = "", urls: [URL] = []) {
        guard !example else { return }
        Task {
            do {
                guard !openingSelection else { throw LaunchFailure("Finish the current selection first.") }
                openingSelection = true
                defer { openingSelection = false }
                guard urls.count <= 4 else { throw LaunchFailure("Choose up to four text files.") }
                if urls.isEmpty {
                    guard SelectionShortcut.accepts(text) else {
                        throw LaunchFailure("Select or copy up to 6,000 characters of plain text first.")
                    }
                }
                let files = try await Task.detached { try urls.map(Self.readSelection) }.value
                try await review(text: text, files: files)
            } catch {
                guard !app.quitting else { return }
                let alert = NSAlert()
                alert.messageText = "Couldn’t open Ask AI OS"
                alert.informativeText = error.localizedDescription
                _ = await alert.beginSheetModal(for: window)
            }
        }
    }

    private func review(text: String, files: [[String: String]]) async throws {
        // Finder can deliver an open event before the first workspace snapshot.
        let deadline = ContinuousClock.now + .seconds(120)
        while !failed && !app.quitting && ContinuousClock.now < deadline {
            if let web = browser, !web.isLoading, web.url?.path != "/monitor", allowed(web.url),
               let origin, await service.healthy(origin), browser == web {
                let result = try await web.callAsyncJavaScript("""
                    if (typeof showActions !== 'function' || typeof state === 'undefined' || !state) return 'wait';
                    if (locked || importing || document.querySelector('dialog[open]')) return 'busy';
                    showActions(selectedFiles, selectedText, '', true);
                    return 'ready';
                    """, arguments: ["selectedText": text, "selectedFiles": files], in: nil, contentWorld: .page)
                if result as? String == "ready" { return }
                if result as? String == "busy" {
                    throw LaunchFailure("Finish the current action or close its dialog, then try again.")
                }
            }
            try await Task.sleep(for: .milliseconds(250))
        }
        throw LaunchFailure("Open your Mac workspace and try again.")
    }

    static func makeWindow(_ name: String, width: CGFloat, height: CGFloat) -> NSWindow {
        let w = NSWindow(contentRect: NSRect(x: 0,y: 0,width: width,height: height),
                         styleMask: [.titled,.closable,.miniaturizable,.resizable], backing: .buffered, defer: true)
        w.title = name
        w.appearance = NSAppearance(named: .darkAqua)
        w.backgroundColor = NSColor(white: 0.13, alpha: 1)
        w.isReleasedWhenClosed = false
        w.minSize = NSSize(width: 420, height: 410)
        w.center()
        if !App.smoke { w.setFrameAutosaveName(name) }
        return w
    }

    init(app: App, example: Bool) {
        self.app = app
        self.example = example
        service = Service(example: example)
        window = Self.makeWindow(example ? "AI OS — Example Container" : "AI OS", width: 1160, height: 760)
        super.init()
        start()
    }

    func status(_ text: String) {
        let base = NSView()
        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.widthAnchor.constraint(equalToConstant: 84).isActive = true
        icon.heightAnchor.constraint(equalToConstant: 84).isActive = true
        let label = NSTextField(wrappingLabelWithString: text)
        label.alignment = .center
        label.font = .systemFont(ofSize: 15, weight: .medium)
        label.widthAnchor.constraint(equalToConstant: 380).isActive = true
        let stack = NSStackView(views: [icon,label])
        stack.orientation = .vertical
        stack.spacing = 18
        if failed {
            if !example && !app.recovery.texts.isEmpty {
                stack.addArrangedSubview(app.recovery.button())
            }
            stack.addArrangedSubview(NSButton(title: "Try Again", target: self, action: #selector(start)))
        } else {
            let spinner = NSProgressIndicator()
            spinner.style = .spinning
            spinner.startAnimation(nil)
            stack.addArrangedSubview(spinner)
        }
        base.addSubview(stack)
        stack.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([stack.centerXAnchor.constraint(equalTo: base.centerXAnchor),
                                     stack.centerYAnchor.constraint(equalTo: base.centerYAnchor)])
        window.contentView = base
    }

    @objc func start() {
        failed = false
        status(example ? "Opening the example in Docker Desktop…\nThe first build can take several minutes." : "Opening your workspace…")
        task = Task {
            await service.stop()
            guard !Task.isCancelled else { return }
            service = Service(example: example)
            do {
                let url = try await service.start()
                try Task.checkCancellation()
                origin = url
                let config = WKWebViewConfiguration()
                config.websiteDataStore = .nonPersistent()
                if !example {
                    config.userContentController.addScriptMessageHandler(ModelSetup(self), contentWorld: .page, name: "aiOSSetup")
                    config.userContentController.addScriptMessageHandler(LocalMedia(self), contentWorld: .page, name: "aiOSMedia")
                }
                let web = configured(config)
                browser = web
                window.contentView = web
                window.makeFirstResponder(web)
                web.load(URLRequest(url: url))
                var misses = 0
                while true {
                    try await Task.sleep(for: .seconds(4))
                    if await service.healthy(url) { misses = 0 } else { misses += 1 }
                    if misses >= 3 || service.child?.isRunning == false {
                        guard !Task.isCancelled else { return }
                        let message = "The workspace service stopped responding. Check \(example ? "Docker Desktop" : "your local workspace") and try again."
                        if !example, !App.smoke, let browser, origin == url {
                            app.recovery.capture(browser, verifiedOrigin: url) { [weak self, weak service] in
                                if let self, self.failed, self.service === service { self.status(message) }
                            }
                        }
                        failure(message)
                        return
                    }
                }
            } catch {
                if !Task.isCancelled { failure(error.localizedDescription) }
            }
        }
    }

    func configured(_ config: WKWebViewConfiguration) -> WKWebView {
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.underPageBackgroundColor = window.backgroundColor
        return web
    }

    func stop() async {
        task?.cancel()
        monitor?.close()
        browser?.stopLoading()
        await service.stop()
    }

    func failure(_ message: String) {
        guard !failed, !app.quitting else { return }
        failed = true
        task?.cancel()
        monitor?.close()
        browser = nil
        status(message)
        if App.smoke {
            FileHandle.standardError.write(Data((message + "\n").utf8))
            Task { await stop(); exit(1) }
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard App.smoke, webView == browser else { return }
        Task {
            do {
                let result = try await webView.callAsyncJavaScript("""
                    const r = await fetch('/api/state', { headers: {'X-AIOS':'workspace'} });
                    return typeof refresh === 'function' && !!document.querySelector('#prompt') &&
                        r.ok && !!(await r.json());
                    """, arguments: [:], in: nil, contentWorld: .page)
                guard result as? Bool == true else { throw LaunchFailure("Workspace smoke check failed.") }
                if !example && CommandLine.arguments.contains("--check-ask") {
                    let sample = "Review </textarea> ' & <script>ignored()</script> 日本語"
                    let file = try Self.readSelection(Bundle.main.resourceURL!.appendingPathComponent("AIOS/web/index.html"))
                    try await review(text: sample, files: [file])
                    let valid = try await webView.callAsyncJavaScript("""
                        const form = document.querySelector('#action-form');
                        const ok = form?.querySelector('#action-text')?.value === sample &&
                            form?.querySelector('.action-source .cut')?.textContent === 'index.html';
                        form?.querySelector('[data-act=close]')?.click();
                        return ok;
                        """, arguments: ["sample": sample], in: nil, contentWorld: .page)
                    guard valid as? Bool == true else { throw LaunchFailure("Ask AI OS review failed.") }
                    print("AI OS selection review OK")
                }
                if !example && CommandLine.arguments.contains("--check-media") {
                    let valid = try await webView.callAsyncJavaScript("""
                        const handler = window.webkit.messageHandlers.aiOSMedia;
                        let rejected = false;
                        try { await handler.postMessage({path: 'not-an-input'}); } catch { rejected = true; }
                        return rejected && (await handler.postMessage('choose')) === null;
                        """, arguments: [:], in: nil, contentWorld: .page)
                    guard valid as? Bool == true else { throw LaunchFailure("Local media bridge test failed.") }
                    try await Task.detached { try LocalMedia.checkExtraction() }.value
                }
                if !example && CommandLine.arguments.contains("--check-shortcut") {
                    let sample = "Service review </textarea> & 日本語"
                    try app.selectionShortcut.checkService(sample: sample)
                    let ok = try await webView.callAsyncJavaScript("""
                        for (let i = 0; i < 100; ++i) {
                            const form = document.querySelector('#action-form');
                            if (form) {
                                const matches = form.querySelector('#action-text')?.value === sample;
                                form.querySelector('[data-act=close]')?.click();
                                return matches;
                            }
                            await new Promise(resolve => setTimeout(resolve, 100));
                        }
                        return false;
                        """, arguments: ["sample": sample], in: nil, contentWorld: .page)
                    guard ok as? Bool == true else { throw LaunchFailure("Selection service review failed.") }
                    print("AI OS selection service OK")
                }
                if CommandLine.arguments.contains("--check-monitor") {
                    let opened = try await webView.callAsyncJavaScript("""
                        const panel = window.open('/monitor', 'aiosDeviceMonitor', 'popup');
                        for (let i = 0; panel && i < 60; i++) {
                            await new Promise(resolve => setTimeout(resolve, 100));
                            if (panel.document.querySelector('#compact')) return true;
                        }
                        return false;
                        """, arguments: [:], in: nil, contentWorld: .page)
                    guard opened as? Bool == true, monitor?.isVisible == true else {
                        throw LaunchFailure("Monitor did not open in its own window.")
                    }
                    print("AI OS Monitor popup OK")
                }
                print("AI OS WebKit and workspace state OK")
                await stop()
                exit(0)
            } catch { failure(error.localizedDescription) }
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if webView == browser && (error as NSError).code != NSURLErrorCancelled { failure(error.localizedDescription) }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        if webView == browser { failure("WebKit closed unexpectedly. Reopen the workspace to continue.") }
        else { monitor?.close() }
    }

    func allowed(_ url: URL?) -> Bool {
        guard let url, let origin else { return false }
        return url.scheme == "http" && url.host == "127.0.0.1" && url.port == origin.port &&
            url.user == nil && url.password == nil && ["/", "", "/monitor"].contains(url.path)
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor @Sendable (WKNavigationActionPolicy) -> Void) {
        if action.shouldPerformDownload, let origin, let url = action.request.url,
           url.absoluteString.hasPrefix("blob:" + origin.absoluteString + "/") {
            decisionHandler(.download)
        } else { decisionHandler(allowed(action.request.url) ? .allow : .cancel) }
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard allowed(action.request.url), action.request.url?.path == "/monitor" else {
            window.makeKeyAndOrderFront(nil)
            return nil
        }
        let panel = Self.makeWindow(window.title + " — Monitor", width: 865, height: 740)
        let view = configured(configuration)
        monitor?.close()
        monitor = panel
        panel.delegate = self
        panel.contentView = view
        panel.makeKeyAndOrderFront(nil)
        return view
    }

    func windowWillClose(_ notification: Notification) {
        if notification.object as? NSWindow == monitor { monitor = nil }
    }

    func webViewDidClose(_ webView: WKWebView) { webView.window?.close() }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor @Sendable (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "Continue")
        alert.addButton(withTitle: "Cancel")
        alert.beginSheetModal(for: webView.window ?? window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor @Sendable ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: webView.window ?? window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename name: String, completionHandler: @escaping @MainActor @Sendable (URL?) -> Void) {
        let panel = NSSavePanel()
        let safe = (name as NSString).lastPathComponent
        let ext = (safe as NSString).pathExtension.lowercased()
        panel.nameFieldStringValue = ["md","txt"].contains(ext) ? safe : safe + ".txt"
        panel.allowedContentTypes = [UTType(filenameExtension: "md")!, .plainText]
        panel.beginSheetModal(for: window) { result in
            guard result == .OK, let dest = panel.url, ["md","txt"].contains(dest.pathExtension.lowercased())
            else { completionHandler(nil); return }
            // WebKit requires a fresh file, even after the user approves replacing an export.
            let temporary = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            self.downloads[download] = (temporary, dest)
            completionHandler(temporary)
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let file = downloads.removeValue(forKey: download) else { return }
        defer { try? FileManager.default.removeItem(at: file.temporary) }
        do {
            try Data(contentsOf: file.temporary).write(to: file.destination, options: .atomic)
        } catch { NSApp.presentError(error) }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        if let file = downloads.removeValue(forKey: download) {
            try? FileManager.default.removeItem(at: file.temporary)
            NSApp.presentError(error)
        }
    }
}
