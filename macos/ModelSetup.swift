import AppKit
import WebKit

/// Only the verified main page in the personal workspace gets this bridge.
/// The page supplies no paths, URLs, arguments, or model names.
@MainActor
final class ModelSetup: NSObject, WKScriptMessageHandlerWithReply {
    private weak var workspace: Workspace?
    private var busy = false
    private var transfer: Process?
    private var archive: URL?

    init(_ workspace: Workspace) {
        self.workspace = workspace
        super.init()
    }

    private func trusted(_ message: WKScriptMessage, _ owner: Workspace, _ origin: URL) -> Bool {
        let frame = message.frameInfo
        let source = frame.securityOrigin
        return !owner.example && !owner.failed && !owner.app.quitting &&
            message.name == "aiOSSetup" && frame.isMainFrame &&
            source.protocol == "http" && source.host == "127.0.0.1" && source.port == origin.port &&
            owner.origin == origin && message.webView != nil && message.webView === owner.browser &&
            owner.allowed(owner.browser?.url) && owner.browser?.url?.path != "/monitor"
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping @MainActor @Sendable (Any?, String?) -> Void) {
        guard let owner = workspace, let origin = owner.origin, trusted(message, owner, origin),
              let request = message.body as? String else {
            replyHandler(nil, "Open the Mac workspace to set up Ollama.")
            return
        }
        if request == "progress" {
            let size = try? archive?.resourceValues(forKeys: [.fileSizeKey]).fileSize
            replyHandler(transfer == nil ? -1 : size ?? 0, nil)
            return
        }
        if request == "cancel" {
            if let transfer, transfer.isRunning { transfer.terminate() }
            replyHandler(true, nil)
            return
        }
        guard request == "start", !busy, !App.smoke else {
            replyHandler(nil, "Setup is unavailable or already running.")
            return
        }
        busy = true
        let service = owner.service
        Task {
            defer { busy = false }
            do {
                guard await service.healthy(origin), trusted(message, owner, origin) else {
                    throw LaunchFailure("Reconnect to the Mac workspace first.")
                }
                if await ready() { replyHandler(true, nil); return }
                let fm = FileManager.default
                let folder = try service.modelDirectory()
                let installed = fm.isExecutableFile(atPath: folder.appendingPathComponent("ollama/ollama").path)
                let existing = [URL(fileURLWithPath: "/Applications/Ollama.app"),
                                fm.homeDirectoryForCurrentUser.appendingPathComponent("Applications/Ollama.app")]
                    .first { Bundle(url: $0)?.bundleIdentifier == "com.electron.ollama" || Bundle(url: $0)?.bundleIdentifier == "com.ollama.ollama" }
                let app = installed ? nil : existing
                let alert = NSAlert()
                if let app {
                    alert.messageText = "Open Ollama?"
                    alert.informativeText = "Use \(app.path) with its existing settings and model library. You can finish setup in Ollama, then return here."
                } else {
                    alert.messageText = installed ? "Start your local Ollama engine?" : "Download Ollama for AI OS?"
                    alert.informativeText = (installed ? "" : "AI OS will download Ollama 0.40.22 (194 MB) from GitHub, verify it and install it in \(folder.path). ") +
                        "It runs on 127.0.0.1:11434 until you quit AI OS. Cloud models are disabled. Model downloads require a separate choice."
                }
                alert.addButton(withTitle: app != nil ? "Open Ollama" : installed ? "Start" : "Download and Start")
                alert.addButton(withTitle: "Cancel")
                guard await alert.beginSheetModal(for: owner.window) == .alertFirstButtonReturn else {
                    replyHandler(false, nil)
                    return
                }
                guard trusted(message, owner, origin), !service.stopped, owner.service === service,
                      await service.healthy(origin) else { throw LaunchFailure("Reopen the Mac workspace and try again.") }
                if await ready() { replyHandler(true, nil); return }
                if let app {
                    _ = try await NSWorkspace.shared.openApplication(at: app, configuration: .init())
                } else {
                    if !installed {
                        let free = try folder.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]).volumeAvailableCapacityForImportantUsage
                        if let free, free < 2_147_483_648 { throw LaunchFailure("Free at least 2 GiB on this Mac and retry.") }
                        try await install(in: folder, service: service)
                    }
                    if !(await ready()) {
                        _ = try launch("serve", in: folder, service: service)
                    }
                }
                for _ in 0..<60 {
                    guard !service.stopped else { throw LaunchFailure("Workspace closed.") }
                    if await ready() { replyHandler(true, nil); return }
                    if app == nil && service.modelProcess?.isRunning == false { break }
                    try await Task.sleep(for: .milliseconds(500))
                }
                throw LaunchFailure("Ollama hasn’t answered on 127.0.0.1:11434. Check its setup and choose Refresh.")
            } catch { replyHandler(nil, error.localizedDescription) }
        }
    }

    private func ready() async -> Bool {
        let url = URL(string: "http://127.0.0.1:11434/api/version")!
        return await Service.ollamaReady(url)
    }

    private func launch(_ mode: String, in folder: URL, service: Service) throws -> Process {
        guard !service.stopped, service.modelProcess?.isRunning != true else {
            throw LaunchFailure("Ollama is still starting. Try Refresh.")
        }
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/bash")
        proc.arguments = [Bundle.main.resourceURL!.appendingPathComponent("AIOS/scripts/local-ollama.sh").path, mode]
        proc.currentDirectoryURL = folder
        proc.environment = ["HOME": FileManager.default.homeDirectoryForCurrentUser.path,
                            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "AIOS_OLLAMA_RUNTIME": folder.path]
        for key in ["AIOS_OFFLINE", "AIOS_METERED", "AIOS_CPU_ONLY"] {
            proc.environment?[key] = ProcessInfo.processInfo.environment[key]
        }
        proc.standardInput = FileHandle.nullDevice
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        try proc.run()
        service.modelProcess = proc
        return proc
    }

    private func install(in folder: URL, service: Service) async throws {
        let process = try launch("install", in: folder, service: service)
        transfer = process
        archive = folder.appendingPathComponent("ollama-0.40.22.tgz")
        defer { transfer = nil; archive = nil }
        while process.isRunning { try await Task.sleep(for: .milliseconds(200)) }
        guard process.terminationStatus == 0 else {
            throw LaunchFailure(process.terminationStatus == 130 ? "Download paused. Start again to resume." :
                "Ollama download or verification failed. Check your connection, offline settings and free space, then retry.")
        }
    }
}
