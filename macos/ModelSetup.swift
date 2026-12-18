import AppKit
import WebKit

/// Only the verified main page in the personal workspace gets this bridge.
/// The page supplies no paths, URLs, arguments, or model names.
@MainActor
final class ModelSetup: NSObject, WKScriptMessageHandlerWithReply {
    private weak var workspace: Workspace?
    private var current: SetupAttempt?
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
            replyHandler(archive == nil ? -1 : size ?? 0, nil)
            return
        }
        if request == "cancel" {
            replyHandler(current?.pause() ?? false, nil)
            return
        }
        guard request == "start", current == nil, !App.smoke else {
            replyHandler(nil, "Setup is unavailable or already running.")
            return
        }
        let attempt = SetupAttempt()
        current = attempt
        let service = owner.service
        Task {
            defer { current = nil }
            // Check again after every readiness probe. Pause, window failure or
            // workspace replacement can all happen during the asynchronous call.
            @MainActor func ready() async throws -> Bool {
                let url = URL(string: "http://127.0.0.1:11434/api/version")!
                let available = await Service.ollamaReady(url)
                try attempt.checkActive()
                guard !service.stopped, owner.service === service, trusted(message, owner, origin) else {
                    throw LaunchFailure("Reopen the Mac workspace and try again.")
                }
                return available
            }
            do {
                guard await service.healthy(origin), trusted(message, owner, origin) else {
                    throw LaunchFailure("Reconnect to the Mac workspace first.")
                }
                if try await ready() { replyHandler(true, nil); return }
                let fm = FileManager.default
                let folder = try service.modelDirectory()
                let installed = try SetupAttempt.runtimeInstalled(in: folder)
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
                if try await ready() { replyHandler(true, nil); return }
                if let app {
                    _ = try await NSWorkspace.shared.openApplication(at: app, configuration: .init())
                } else {
                    if !installed {
                        let free = try folder.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]).volumeAvailableCapacityForImportantUsage
                        if let free, free < 2_147_483_648 { throw LaunchFailure("Free at least 2 GiB on this Mac and retry.") }
                        try await install(in: folder, service: service, attempt: attempt)
                    }
                    if !(try await ready()) {
                        _ = try launch("serve", in: folder, service: service, attempt: attempt)
                    }
                }
                for _ in 0..<60 {
                    guard !service.stopped else { throw LaunchFailure("Workspace closed.") }
                    if try await ready() { replyHandler(true, nil); return }
                    if app == nil && service.modelProcess?.isRunning == false { break }
                    try await Task.sleep(for: .milliseconds(500))
                }
                throw LaunchFailure("Ollama hasn’t answered on 127.0.0.1:11434. Check its setup and choose Refresh.")
            } catch {
                // Leave an external Ollama alone. Only stop what this attempt launched.
                await attempt.cleanUp()
                replyHandler(nil, error.localizedDescription)
            }
        }
    }

    private func launch(_ mode: String, in folder: URL, service: Service, attempt: SetupAttempt) throws -> Process {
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
        try attempt.run(proc)
        service.modelProcess = proc
        return proc
    }

    private func install(in folder: URL, service: Service, attempt: SetupAttempt) async throws {
        let process = try launch("install", in: folder, service: service, attempt: attempt)
        archive = folder.appendingPathComponent("ollama-0.40.22.tgz")
        defer { archive = nil }
        while process.isRunning {
            try attempt.checkActive()
            try await Task.sleep(for: .milliseconds(200))
        }
        try attempt.checkActive()
        try SetupAttempt.checkInstallExit(process.terminationStatus)
    }
}

/// Retain cancellation through the gap between installation and startup. The
/// web view can still show Pause after the installer has already exited.
@MainActor
final class SetupAttempt {
    private var owned: Process?
    private var paused = false

    func pause() -> Bool {
        guard owned != nil else { return false }
        paused = true
        return true
    }

    func checkActive() throws {
        if paused { throw LaunchFailure("Setup paused. Choose Retry setup to continue.") }
    }

    func run(_ process: Process) throws {
        try checkActive()
        try process.run()
        owned = process
    }

    func cleanUp() async {
        if let owned { await Service.terminate([owned]) }
    }

    private static let invalidRuntime = LaunchFailure("Local Models contains an invalid Ollama installation. Check the ollama folder and executable before retrying.")

    static func runtimeInstalled(in folder: URL) throws -> Bool {
        let directory = folder.appendingPathComponent("ollama")
        let binary = directory.appendingPathComponent("ollama")
        for (url, expected) in [(directory, S_IFDIR), (binary, S_IFREG)] {
            var info = stat()
            guard lstat(url.path, &info) == 0 else {
                if errno == ENOENT { return false }
                throw invalidRuntime
            }
            guard info.st_mode & S_IFMT == expected else { throw invalidRuntime }
        }
        guard FileManager.default.isExecutableFile(atPath: binary.path) else { throw invalidRuntime }
        return true
    }

    static func checkInstallExit(_ code: Int32) throws {
        switch code {
        case 0: return
        case 20: throw LaunchFailure("Automatic setup requires Apple silicon. Open a compatible Ollama installation and choose Refresh.")
        case 21: throw LaunchFailure("The Ollama download location is blocked. Check the archive path in Local Models.")
        case 22: throw LaunchFailure("Downloads are paused for this connection. Retry when online and off a metered connection.")
        case 23: throw LaunchFailure("Download interrupted. Check your connection and retry to resume.")
        case 24: throw LaunchFailure("The download failed verification. Retry to download a fresh copy.")
        case 25: throw LaunchFailure("Couldn’t unpack Ollama. Check available disk space and retry.")
        case 26: throw LaunchFailure("Ollama signature verification failed. No engine was installed.")
        case 27: throw invalidRuntime
        case 130: throw LaunchFailure("Download paused. Choose Retry setup to resume.")
        default: throw LaunchFailure("Couldn’t install Ollama. Check free space and folder permissions, then retry.")
        }
    }
}
