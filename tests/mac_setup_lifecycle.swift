// Compile with macos/{Service,ModelSetup}.swift. The UI paths are never exercised,
// so this test needs no app bundle, Accessibility access or running model server.
import WebKit

@MainActor final class App {
    static let smoke = true
    let quitting = false
}

@MainActor final class Workspace {
    let example = false, failed = false, app = App()
    let service = Service(example: false)
    var origin: URL?
    var browser: WKWebView?
    var window: NSWindow { fatalError("No UI should be displayed") }
    func allowed(_ url: URL?) -> Bool { false }
}

@main @MainActor
struct SetupLifecycle {
    static func shell(_ source: String) -> Process {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/sh")
        process.arguments = ["-c", source]
        process.environment = ["PATH": "/usr/bin:/bin"]
        return process
    }

    // Reproduce a downloader that needs time after TERM to release its output.
    static func delayedStop(_ attempt: SetupAttempt) throws -> Process {
        let marker = Pipe()
        let process = shell("trap 'sleep 0.25; exit 0' TERM; echo ready; while :; do sleep 0.05; done")
        process.standardOutput = marker
        try attempt.run(process)
        precondition(!marker.fileHandleForReading.availableData.isEmpty)
        return process
    }

    static func checkRuntimeLayout() throws {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: folder, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: folder) }
        let parent = folder.appendingPathComponent("ollama")
        let bin = parent.appendingPathComponent("ollama")
        func reject() throws {
            do {
                _ = try SetupAttempt.runtimeInstalled(in: folder)
                fatalError("Accepted a malformed Ollama installation")
            } catch is LaunchFailure {}
        }
        let absent = try SetupAttempt.runtimeInstalled(in: folder)
        precondition(!absent)
        try Data().write(to: parent)
        try reject()
        try fm.removeItem(at: parent)
        try fm.createSymbolicLink(at: parent, withDestinationURL: folder)
        try reject()
        try fm.removeItem(at: parent)
        try fm.createDirectory(at: bin, withIntermediateDirectories: true)
        try reject()
        try fm.removeItem(at: bin)
        try fm.createSymbolicLink(at: bin, withDestinationURL: URL(fileURLWithPath: "/bin/sh"))
        try reject()
        try fm.removeItem(at: bin)
        try Data().write(to: bin)
        try reject()
        try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: bin.path)
        let valid = try SetupAttempt.runtimeInstalled(in: folder)
        precondition(valid)
    }

    static func main() async throws {
        try checkRuntimeLayout()
        let gap = SetupAttempt()
        let installer = shell("exit 0")
        try gap.run(installer)
        installer.waitUntilExit()
        precondition(gap.pause())
        do {
            try gap.run(shell("exit 1"))
            fatalError("Pause after installation still launched the engine")
        } catch let error as LaunchFailure {
            precondition(error.message.contains("paused"))
        }

        let active = SetupAttempt()
        let old = try delayedStop(active)
        precondition(active.pause())
        await active.cleanUp()
        precondition(!old.isRunning && old.terminationStatus == 0)

        let service = Service(example: false)
        let next = try delayedStop(SetupAttempt())
        service.modelProcess = next
        await service.stop()
        precondition(!next.isRunning && next.terminationStatus == 0)
        precondition(service.stopped && service.modelProcess == nil)

        try SetupAttempt.checkInstallExit(0)
        for (status, phrase) in [(22, "metered"), (23, "resume"), (24, "verification"),
                                 (25, "unpack"), (26, "signature"), (130, "paused")] {
            do {
                try SetupAttempt.checkInstallExit(Int32(status))
                fatalError("Setup failure was treated as success")
            } catch let failure as LaunchFailure {
                precondition(failure.message.contains(phrase))
            }
        }
        print("Native pause, retry, shutdown, and status checks passed")
    }
}
