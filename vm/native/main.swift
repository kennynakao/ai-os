// An optional Apple silicon front end for the same Alpine guest used by QEMU.
import Cocoa
import Darwin
import Virtualization

func fail(_ message: String) -> Never {
    fputs("AI OS: \(message)\n", stderr)
    exit(1)
}

guard CommandLine.arguments.count == 3 else { fail("Use vm/native/start.sh.") }
let runtime = URL(fileURLWithPath: CommandLine.arguments[1]).standardizedFileURL
let action = CommandLine.arguments[2]
let sizeInMiB = UInt64(1024 * 1024)
guard let ram = UInt64(ProcessInfo.processInfo.environment["AIOS_RAM_MB"] ?? "3072") else {
    fail("AIOS_RAM_MB must be a whole number of MiB.")
}

func input(_ name: String) -> URL {
    let file = runtime.appendingPathComponent(name)
    guard FileManager.default.isReadableFile(atPath: file.path) else {
        fail("Missing \(file.lastPathComponent). Prepare the Alpine runtime first.")
    }
    return file
}

func kernelURL() throws -> URL {
    // VZLinuxBootLoader expects an unpacked arm64 Linux Image.
    let file = input("boot/vmlinuz-virt")
    let handle = try FileHandle(forReadingFrom: file)
    defer { try? handle.close() }
    let header = try handle.read(upToCount: 64)
    guard let header, header.count == 64, header[56..<60] == Data("ARMd".utf8) else {
        fail("Expected an unpacked ARM64 kernel. Rerun the VM setup to extract the Linux image.")
    }
    return file
}

func disk(_ path: String, _ identifier: String, readOnly: Bool) throws -> VZVirtioBlockDeviceConfiguration {
    let file = input(path)
    let size = try file.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
    guard size > 0, size % 512 == 0 else {
        fail("\(path) must be a non-empty raw file in 512-byte blocks.")
    }
    let disk = try VZDiskImageStorageDeviceAttachment(url: file, readOnly: readOnly)
    let device = VZVirtioBlockDeviceConfiguration(attachment: disk)
    device.blockDeviceIdentifier = identifier
    return device
}

func makeConfiguration() throws -> VZVirtualMachineConfiguration {
    let c = VZVirtualMachineConfiguration()
    c.platform = VZGenericPlatformConfiguration()
    let loader = VZLinuxBootLoader(kernelURL: try kernelURL())
    loader.commandLine = "console=tty0 console=hvc0 rdinit=/aios-init loglevel=4"
    loader.initialRamdiskURL = input("boot/ai-initramfs")
    c.bootLoader = loader
    c.cpuCount = min(4, VZVirtualMachineConfiguration.maximumAllowedCPUCount,
                     max(1, ProcessInfo.processInfo.activeProcessorCount / 2))
    guard ram >= 1024, ram <= VZVirtualMachineConfiguration.maximumAllowedMemorySize / sizeInMiB else {
        fail("Unsupported guest memory size. Try AIOS_RAM_MB=3072.")
    }
    c.memorySize = ram * sizeInMiB
    c.storageDevices = [
        try disk("workspace.raw", "AIOS-system", readOnly: false),
        try disk("boot/modloop-virt", "AIOS-modules", readOnly: true),
    ]

    let network = VZVirtioNetworkDeviceConfiguration()
    network.attachment = VZNATNetworkDeviceAttachment()
    c.networkDevices = [network]
    let display = VZVirtioGraphicsDeviceConfiguration()
    display.scanouts = [VZVirtioGraphicsScanoutConfiguration(widthInPixels: 1440, heightInPixels: 900)]
    c.graphicsDevices = [display]
    c.keyboards = [VZUSBKeyboardConfiguration()]
    c.pointingDevices = [VZUSBScreenCoordinatePointingDeviceConfiguration()]
    c.entropyDevices = [VZVirtioEntropyDeviceConfiguration()]

    let serial = VZVirtioConsoleDeviceSerialPortConfiguration()
    let log = runtime.appendingPathComponent("native.log")
    let fd = Darwin.open(log.path, O_WRONLY | O_APPEND | O_CREAT | O_NOFOLLOW, 0o600)
    guard fd >= 0 else { fail("Cannot open the native console log.") }
    Darwin.close(fd)
    serial.attachment = try VZFileSerialPortAttachment(url: log, append: true)
    c.serialPorts = [serial]
    try c.validate()
    return c
}

final class Desktop: NSObject, NSApplicationDelegate, NSWindowDelegate, VZVirtualMachineDelegate {
    private let vm: VZVirtualMachine
    private var window: NSWindow!
    private var shuttingDown = false
    private var stopped = false

    init(_ config: VZVirtualMachineConfiguration) {
        vm = VZVirtualMachine(configuration: config)
        super.init()
        vm.delegate = self
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let menu = NSMenu()
        let item = menu.addItem(withTitle: "AI OS", action: nil, keyEquivalent: "")
        let app = NSMenu()
        app.addItem(withTitle: "Shut down AI OS…", action: #selector(NSApplication.terminate(_:)),
                    keyEquivalent: "q")
        menu.setSubmenu(app, for: item)
        NSApp.mainMenu = menu

        let frame = NSRect(x: 0, y: 0, width: 1152, height: 720)
        window = NSWindow(contentRect: frame, styleMask: [.titled, .resizable, .miniaturizable, .closable],
                          backing: .buffered, defer: false)
        window.title = "AI OS • Starting Linux…"
        window.contentMinSize = NSSize(width: 720, height: 450)
        window.contentAspectRatio = NSSize(width: 16, height: 10)
        window.isReleasedWhenClosed = false
        window.delegate = self
        let display = VZVirtualMachineView(frame: frame)
        display.virtualMachine = vm
        window.contentView = display
        window.center()
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(display)
        NSApp.activate(ignoringOtherApps: true)
        vm.start { [weak self] result in
            switch result {
            case .success: self?.window.title = "AI OS • Linux"
            case .failure(let error): self?.reportFailure(error)
            }
        }
    }

    private func reportFailure(_ error: Error) {
        stopped = true
        let alert = NSAlert(error: error)
        alert.informativeText = "Check .runtime/alpine/native.log and the terminal for details."
        alert.runModal()
        fail(error.localizedDescription)
    }

    // Never hard-stop the guest or detach a writable disk on ordinary window close.
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        NSApp.terminate(nil)
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if stopped { return .terminateNow }
        if shuttingDown { return .terminateCancel }
        let alert = NSAlert()
        alert.messageText = "Shut down AI OS?"
        alert.informativeText = "Save documents in Linux first. You can also shut down from the Linux desktop."
        alert.addButton(withTitle: "Keep running")
        alert.addButton(withTitle: "Shut down")
        if alert.runModal() == .alertSecondButtonReturn {
            do {
                try vm.requestStop()
                shuttingDown = true
                window.title = "AI OS • Waiting for Linux to shut down"
            } catch {
                NSAlert(error: error).runModal()
            }
        }
        return .terminateCancel
    }

    func guestDidStop(_ virtualMachine: VZVirtualMachine) {
        stopped = true
        NSApp.terminate(nil)
    }

    func virtualMachine(_ virtualMachine: VZVirtualMachine, didStopWithError error: Error) {
        reportFailure(error)
    }
}

guard VZVirtualMachine.isSupported else {
    fail("Apple virtualization is unavailable in this environment. Use the QEMU launcher.")
}
if action == "--check" {
    print("Apple virtualization is supported. No VM was started.")
    exit(0)
}
guard action == "run" || action == "--validate" else { fail("Use vm/native/start.sh.") }
let workspace = input("workspace.raw")
let lock = Darwin.open(runtime.appendingPathComponent("machine.lock").path,
                       O_CREAT | O_RDWR | O_EXLOCK | O_NONBLOCK | O_NOFOLLOW, 0o600)
guard lock >= 0 else { fail("The runtime is busy or unavailable. Shut down the other VM first.") }
let usage = Process()
usage.executableURL = URL(fileURLWithPath: "/usr/sbin/lsof")
usage.arguments = ["-t", "--", workspace.path]
usage.standardOutput = FileHandle.nullDevice
do {
    try usage.run()
    usage.waitUntilExit()
    guard usage.terminationStatus == 1 else { fail("The workspace disk is already in use.") }
    let config = try makeConfiguration()
    if action == "--validate" {
        print("Native VM configuration validated. No VM was started.")
        exit(0)
    }
    let app = NSApplication.shared
    let desktop = Desktop(config)
    app.setActivationPolicy(.regular)
    app.delegate = desktop
    withExtendedLifetime(desktop) {
        app.run()
    }
} catch {
    fail(error.localizedDescription)
}
