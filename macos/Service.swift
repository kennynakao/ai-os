import Foundation
import Darwin
import Security

struct LaunchFailure: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

private final class DirectOnly: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

private struct Health: Decodable {
    let app, version, workspace: String
}

private struct Owner: Decodable {
    let port: Int
    let pid: Int32
}

@MainActor
final class Service {
    let example: Bool
    private let fm = FileManager.default
    private let resources = Bundle.main.resourceURL!
    private let client = URLSession(configuration: .ephemeral, delegate: DirectOnly(), delegateQueue: nil)
    private(set) var child: Process?
    private(set) var agentFolder: URL?
    private var data: URL?
    private(set) var stopped = false
    var modelProcess: Process?

    func modelDirectory() throws -> URL {
        guard !example, !stopped, let data else { throw LaunchFailure("Open your Mac workspace first.") }
        return try privateFolder(data.deletingLastPathComponent().appendingPathComponent("Local Models"))
    }
    private var workspace: String?
    private var environment = ProcessInfo.processInfo.environment

    init(example: Bool) {
        self.example = example
        let home = fm.homeDirectoryForCurrentUser.path
        let paths = ["/usr/bin", "/bin", "/usr/sbin", "/sbin", "/opt/homebrew/bin", "/usr/local/bin",
                     home + "/.local/bin", "/Applications/Codex.app/Contents/Resources",
                     "/Applications/Docker.app/Contents/Resources/bin", home + "/.docker/bin"]
        let inherited = (environment["PATH"] ?? "").split(separator: ":").filter { $0.hasPrefix("/") }
        environment["PATH"] = (paths + inherited.map(String.init)).joined(separator: ":")
    }

    private func override(_ key: String) throws -> URL? {
        guard let value = environment[key] else { return nil }
        guard value.hasPrefix("/"), value != "/", !value.split(separator: "/").contains("..") else {
            throw LaunchFailure("\(key) must point to a dedicated absolute directory.")
        }
        return URL(fileURLWithPath: value, isDirectory: true)
    }

    @discardableResult private func privateFolder(_ url: URL) throws -> URL {
        try fm.createDirectory(at: url, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let attrs = try fm.attributesOfItem(atPath: url.path)
        guard attrs[.type] as? FileAttributeType == .typeDirectory,
              (attrs[.ownerAccountID] as? NSNumber)?.uint32Value == geteuid(),
              let mode = attrs[.posixPermissions] as? Int, mode & 0o077 == 0,
              fm.isWritableFile(atPath: url.path) else {
            throw LaunchFailure("Choose a private, writable directory owned by this account for \(url.lastPathComponent) (permissions 700).")
        }
        return url
    }

    private nonisolated static func desktopCLI() -> String? {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let bundle = support.appendingPathComponent("Claude/claude-code-fixed/a/claude.app")
        let tool = bundle.appendingPathComponent("Contents/MacOS/claude")
        let policy = #"identifier "com.anthropic.claude-code" and anchor apple generic and certificate leaf[subject.OU] = "Q6L2SF6YDW""#
        var code: SecStaticCode?
        var requirement: SecRequirement?
        guard FileManager.default.isExecutableFile(atPath: tool.path),
              SecStaticCodeCreateWithPath(bundle as CFURL, [], &code) == errSecSuccess, let code,
              SecRequirementCreateWithString(policy as CFString, [], &requirement) == errSecSuccess, let requirement,
              SecStaticCodeCheckValidity(code, [], requirement) == errSecSuccess else { return nil }
        return tool.path
    }

    private func prepareNative() throws -> URL {
        let support = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let root = try privateFolder(override("AIOS_MAC_DATA_ROOT") ?? support.appendingPathComponent("AI OS"))
        let home = try privateFolder(root.appendingPathComponent("data"))
        data = home
        environment["AIOS_HOME"] = home.path
        environment["AIOS_KEY_DIR"] = try privateFolder(root.appendingPathComponent("keys")).path
        if let explicit = try override("AIOS_AGENT_ROOT") {
            agentFolder = try privateFolder(explicit)
        } else {
            let documents = fm.urls(for: .documentDirectory, in: .userDomainMask)[0]
            let preferred = documents.appendingPathComponent("AI OS Agent")
            let fallback = fm.homeDirectoryForCurrentUser.appendingPathComponent("AI OS Agent")
            if fm.fileExists(atPath: fallback.path) {
                agentFolder = try privateFolder(fallback)
            } else {
                agentFolder = try (try? privateFolder(preferred)) ?? privateFolder(fallback)
            }
        }
        environment["AIOS_AGENT_ROOT"] = agentFolder?.path
        environment["AIOS_HELPER_AUTO"] = "0"
        environment["AIOS_GUEST"] = nil
        let crypto = resources.appendingPathComponent("libcrypto.dylib")
        if fm.fileExists(atPath: crypto.path) { environment["AIOS_LIBCRYPTO"] = crypto.path }
        return home
    }

    private enum Lease {
        case available, pending, held(Owner)
    }

    // The server locks before publishing service.json. A missing or stale
    // record during a handoff must never be mistaken for a free workspace.
    private func lease() -> Lease {
        guard let data else { return .pending }
        let fd = open(data.appendingPathComponent("service.lock").path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        guard fd >= 0 else { return errno == ENOENT ? .available : .pending }
        defer { close(fd) }
        if flock(fd, LOCK_EX | LOCK_NB) == 0 { return .available }
        guard errno == EWOULDBLOCK,
              let raw = try? Data(contentsOf: data.appendingPathComponent("service.json")),
              let owner = try? JSONDecoder().decode(Owner.self, from: raw),
              (1024...65535).contains(owner.port), owner.pid > 1,
              kill(owner.pid, 0) == 0 else { return .pending }
        return .held(owner)
    }

    func healthy(_ url: URL) async -> Bool {
        do {
            let target = url.appendingPathComponent("api/health")
            let (raw, reply) = try await client.data(for: URLRequest(url: target, timeoutInterval: 2))
            let info = try JSONDecoder().decode(Health.self, from: raw)
            guard (reply as? HTTPURLResponse)?.statusCode == 200, reply.url == target,
                  info.app == "ai-os", info.version == Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String,
                  info.workspace.range(of: "^[0-9a-f]{32}$", options: .regularExpression) != nil,
                  workspace == nil || workspace == info.workspace else { return false }
            if let data {
                let id = try String(contentsOf: data.appendingPathComponent("workspace.id"), encoding: .ascii)
                guard case let .held(owner) = lease(), owner.port == url.port,
                      child == nil || (child?.isRunning == true && child?.processIdentifier == owner.pid),
                      info.workspace == id.trimmingCharacters(in: .newlines) else { return false }
            }
            workspace = info.workspace
            return true
        } catch { return false }
    }

    private func run(_ executable: String, _ args: [String], stdout: FileHandle, stderr: FileHandle) throws -> Process {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: executable)
        process.currentDirectoryURL = resources.appendingPathComponent("AIOS")
        process.environment = environment
        process.arguments = args
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = stdout
        process.standardError = stderr
        try process.run()
        child = process
        return process
    }

    // Continuously drain both pipes. Bound retained diagnostics even on long Docker builds.
    private func tail(_ pipe: Pipe) -> Task<String, Never> {
        pipe.fileHandleForWriting.closeFile()
        return Task.detached {
            var buffer = Data()
            while let part = try? pipe.fileHandleForReading.read(upToCount: 4096), !part.isEmpty {
                buffer.append(part)
                buffer = buffer.suffix(4096)
            }
            return String(decoding: buffer, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        }
    }

    func stopExample() async throws {
        guard example else { return }
        let err = Pipe()
        let proc = try run("/bin/bash", ["macos/container/launch.sh", "stop"], stdout: .nullDevice, stderr: err.fileHandleForWriting)
        let diagnostic = tail(err)
        let deadline = ContinuousClock.now + .seconds(90)
        while proc.isRunning {
            if ContinuousClock.now > deadline {
                await stop()
                throw LaunchFailure("Check the example in Docker Desktop.")
            }
            try await Task.sleep(for: .milliseconds(200))
        }
        guard proc.terminationStatus == 0 else {
            let last = await diagnostic.value.split(whereSeparator: \.isNewline).last.map(String.init)
            throw LaunchFailure(last ?? "Couldn’t stop the example. Check Docker Desktop.")
        }
        child = nil
    }

    private func container() async throws -> URL {
        let out = Pipe(), err = Pipe()
        let proc = try run("/bin/bash", ["macos/container/launch.sh"], stdout: out.fileHandleForWriting, stderr: err.fileHandleForWriting)
        let output = tail(out), diagnostic = tail(err)
        let deadline = ContinuousClock.now + .seconds(900)
        while proc.isRunning {
            if ContinuousClock.now > deadline {
                await stop()
                throw LaunchFailure("Docker took too long. Check Docker Desktop and retry.")
            }
            try await Task.sleep(for: .milliseconds(200))
        }
        guard proc.terminationStatus == 0 else {
            let last = await diagnostic.value.split(whereSeparator: \.isNewline).last.map(String.init)
            throw LaunchFailure(last ?? "Check Docker Desktop and retry.")
        }
        guard let line = await output.value.split(whereSeparator: \.isNewline).last,
              let url = URL(string: String(line)), let port = url.port, (1024...65535).contains(port),
              line == "http://127.0.0.1:\(port)" else { throw LaunchFailure("Docker returned an invalid local address.") }
        child = nil
        return url
    }

    private func launchNative(port: Int) throws -> Task<String, Never> {
        let candidates = [resources.appendingPathComponent("Runtime/bin/python3").path,
                          "/opt/homebrew/bin/python3.14", "/usr/bin/python3"]
        guard let python = candidates.first(where: fm.isExecutableFile(atPath:)) else {
            throw LaunchFailure("Reinstall AI OS to restore its Python runtime.")
        }
        if python == candidates[0] {
            // Relocated interpreters may still contain the build host’s OpenSSL paths.
            environment["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"
            environment["OPENSSL_CONF"] = "/dev/null"
        }
        let err = Pipe()
        _ = try run(python, ["-B", "-E", "-s", "-m", "system", "--port", String(port)],
                    stdout: .nullDevice, stderr: err.fileHandleForWriting)
        return tail(err)
    }

    func start() async throws -> URL {
        let exampleURL = example ? try await container() : nil
        if !example { _ = try prepareNative() }
        var needsCLI = environment["AIOS_CLAUDE_CLI"] == nil
        var launchedPort: Int?
        var errors: Task<String, Never>?
        let deadline = ContinuousClock.now + .seconds(120)
        while ContinuousClock.now < deadline {
            try Task.checkCancellation()
            guard !stopped else { throw CancellationError() }
            if let exampleURL {
                if await healthy(exampleURL) { return exampleURL }
            } else {
                // Re-read on every probe. The previous app may have been
                // shutting down, or another launch may have won the lock.
                let current = lease()
                if let process = child, !process.isRunning {
                    if case .available = current {
                        let last = await errors?.value.split(whereSeparator: \.isNewline).last.map(String.init)
                        throw LaunchFailure(last ?? "The workspace service stopped during launch.")
                    }
                    child = nil
                }
                switch current {
                case .available where child == nil:
                    if needsCLI {
                        environment["AIOS_CLAUDE_CLI"] = await Task.detached { Self.desktopCLI() }.value
                        needsCLI = false
                        continue // Recheck cancellation and ownership after the asynchronous lookup.
                    }
                    let port = Int.random(in: 49152...65535)
                    errors = try launchNative(port: port)
                    launchedPort = port
                case .held(let owner) where child == nil ||
                    (child?.processIdentifier == owner.pid && launchedPort == owner.port):
                    let url = URL(string: "http://127.0.0.1:\(owner.port)")!
                    if await healthy(url) { return url }
                default:
                    break // Wait for the lock holder to publish its own service record.
                }
            }
            try await Task.sleep(for: .milliseconds(200))
        }
        throw LaunchFailure("Couldn’t verify this workspace. Quit any other version of AI OS and try again.")
    }

    func stop() async {
        stopped = true
        let owned = [child, modelProcess].compactMap { $0 }
        modelProcess = nil
        client.invalidateAndCancel()
        await Self.terminate(owned)
    }

    // A retry must not start a second writer or server while an owned process
    // is still releasing the archive or port. Wait for both under one deadline.
    static func terminate(_ owned: [Process]) async {
        let running = owned.filter(\.isRunning)
        guard !running.isEmpty else { return }
        for process in running { process.terminate() }
        await Task.detached {
            let limit = ContinuousClock.now + .seconds(22)
            while running.contains(where: \.isRunning) && ContinuousClock.now < limit {
                try? await Task.sleep(for: .milliseconds(100))
            }
            for process in running where process.isRunning {
                kill(process.processIdentifier, SIGKILL)
                process.waitUntilExit()
            }
        }.value
    }
}

extension Service {
    static func ollamaReady(_ url: URL) async -> Bool {
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        let session = URLSession(configuration: config, delegate: DirectOnly(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        guard let (data, response) = try? await session.data(for: URLRequest(url: url, timeoutInterval: 1)),
              (response as? HTTPURLResponse)?.statusCode == 200, response.url == url,
              let info = try? JSONDecoder().decode([String:String].self, from: data) else { return false }
        return info["version"]?.isEmpty == false
    }
}
