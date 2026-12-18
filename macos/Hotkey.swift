import AppKit
import ApplicationServices
import Carbon.HIToolbox

/// A single registered key combination. No event tap or general keyboard monitor.
@MainActor
final class SelectionShortcut: NSObject {
    private enum Choice: Int, CaseIterable {
        case off, controlOption, controlShift, controlOptionShift

        var title: String {
            switch self {
            case .off: return "Off"
            case .controlOption: return "Control–Option–A   ⌃⌥A"
            case .controlShift: return "Control–Shift–A   ⌃⇧A"
            case .controlOptionShift: return "Control–Option–Shift–A   ⌃⌥⇧A"
            }
        }

        var modifiers: UInt32 {
            switch self {
            case .off: return 0
            case .controlOption: return UInt32(controlKey | optionKey)
            case .controlShift: return UInt32(controlKey | shiftKey)
            case .controlOptionShift: return UInt32(controlKey | optionKey | shiftKey)
            }
        }
    }

    private static let preference = "AskSelectionShortcut"
    private nonisolated static let signature: OSType = 0x41494F53 // AIOS
    private var handler: EventHandlerRef?
    private var registration: EventHotKeyRef?
    private var active = Choice.off
    private var item = NSMenuItem()
    private var reading = false
    private let deliver: (String) -> Void

    init(deliver: @escaping (String) -> Void) {
        self.deliver = deliver
    }

    func install(in file: NSMenu) {
        let menu = NSMenu(title: "Selection Shortcut")
        for choice in Choice.allCases {
            let button = menu.addItem(withTitle: choice.title, action: #selector(choose(_:)), keyEquivalent: "")
            button.tag = choice.rawValue
            button.target = self
        }
        item = file.addItem(withTitle: menu.title, action: nil, keyEquivalent: "")
        item.submenu = menu
        let saved = UserDefaults.standard.object(forKey: Self.preference) as? Int
        let preferred = saved.flatMap(Choice.init(rawValue:)) ?? .controlOption
        if !apply(preferred) {
            // Never interrupt startup or silently switch to another key.
            item.title = "Selection Shortcut (Unavailable)"
        }
    }

    @objc private func choose(_ sender: NSMenuItem) {
        guard let choice = Choice(rawValue: sender.tag) else { return }
        guard apply(choice) else {
            let alert = NSAlert()
            alert.messageText = "This shortcut isn’t available"
            alert.informativeText = "Another app may be using it. Choose a different combination in File → Selection Shortcut, or release the shortcut in the other app and try again. Your previous setting is unchanged."
            alert.runModal()
            return
        }
        UserDefaults.standard.set(choice.rawValue, forKey: Self.preference)
    }

    private func apply(_ choice: Choice) -> Bool {
        defer {
            for button in item.submenu?.items ?? [] {
                button.state = button.tag == active.rawValue ? .on : .off
            }
        }
        if choice == .off {
            stop()
        } else if choice != active {
            guard installHandler() else { return false }
            var next: EventHotKeyRef?
            let id = EventHotKeyID(signature: Self.signature, id: UInt32(choice.rawValue))
            let status = RegisterEventHotKey(UInt32(kVK_ANSI_A), choice.modifiers, id,
                                             GetApplicationEventTarget(), OptionBits(kEventHotKeyExclusive), &next)
            guard status == noErr, let next else { return false }
            if let registration { UnregisterEventHotKey(registration) }
            registration = next
            active = choice
        }
        item.title = "Selection Shortcut"
        return true
    }

    private func installHandler() -> Bool {
        if handler != nil { return true }
        // A release is delivered once per gesture, regardless of keyboard repeat.
        var kind = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyReleased))
        let context = Unmanaged.passUnretained(self).toOpaque()
        return InstallEventHandler(GetApplicationEventTarget(), { _, event, context in
            guard let event, let context else { return OSStatus(eventNotHandledErr) }
            var key = EventHotKeyID()
            guard GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID),
                                    nil, MemoryLayout<EventHotKeyID>.size, nil, &key) == noErr,
                  key.signature == SelectionShortcut.signature else { return OSStatus(eventNotHandledErr) }
            // Carbon dispatches application events on the main thread.
            let owner = Unmanaged<SelectionShortcut>.fromOpaque(context).takeUnretainedValue()
            let id = key.id
            MainActor.assumeIsolated { owner.invoke(id: id) }
            return noErr
        }, 1, &kind, context, &handler) == noErr
    }

    func stop() {
        if let registration { UnregisterEventHotKey(registration) }
        if let handler { RemoveEventHandler(handler) }
        registration = nil
        handler = nil
        active = .off
    }

    private func invoke(id: UInt32) {
        guard active != .off, id == active.rawValue, !reading else { return }
        reading = true
        // Capture the source before showing any AI OS UI. Never read the next app.
        let pid = NSWorkspace.shared.frontmostApplication?.processIdentifier
        Task {
            defer { reading = false }
            guard let pid, !IsSecureEventInputEnabled() else { unavailable(); return }
            guard AXIsProcessTrusted() else { unavailable(permission: true); return }
            let text = await Task.detached { Self.selection(in: pid) }.value
            guard active.rawValue == id, NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
                  !IsSecureEventInputEnabled() else { return }
            guard let text, !text.isEmpty else { unavailable(); return }
            deliver(text)
        }
    }

    private nonisolated static func selection(in pid: pid_t) -> String? {
        func attribute(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
            var result: CFTypeRef?
            guard AXUIElementCopyAttributeValue(element, key as CFString, &result) == .success else { return nil }
            return result
        }
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.7)
        guard let value = attribute(app, kAXFocusedUIElementAttribute),
              CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
        let element = value as! AXUIElement
        AXUIElementSetMessagingTimeout(element, 0.7)
        guard attribute(element, kAXSubroleAttribute) as? String != kAXSecureTextFieldSubrole else { return nil }
        return attribute(element, kAXSelectedTextAttribute) as? String
    }

    private func unavailable(permission: Bool = false) {
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.messageText = permission ? "Allow the selection shortcut?" : "No selected text available"
        alert.informativeText = (permission
            ? "This shortcut needs Accessibility access to read selected text. That permission grants broader control of your Mac. Enable it only if you trust AI OS, then reselect the text and press the shortcut again."
            : "Select plain text in a supported app. Some apps and secure fields don’t share their selections.") +
            "\n\nWithout Accessibility, use the source app’s Services → Ask AI OS About Selection, or copy text and choose File → Ask AI OS About Copied Text."
        alert.addButton(withTitle: "OK")
        if permission { alert.addButton(withTitle: "Open Accessibility Settings") }
        if alert.runModal() == .alertSecondButtonReturn,
           let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
            NSWorkspace.shared.open(url)
        }
    }

    static func accepts(_ text: String) -> Bool {
        text.unicodeScalars.prefix(6001).count <= 6000 && !text.contains("\0") &&
            !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    // NSServices supplies a selection-specific pasteboard. Never inspect the general clipboard here.
    @objc(askSelection:userData:error:)
    func askSelection(_ board: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>) {
        guard board.name != .general, let text = board.string(forType: .string), Self.accepts(text) else {
            error.pointee = "Select up to 6,000 characters of plain text."
            return
        }
        deliver(text)
    }

    /// Smoke-only. Exercises the actual service selector without registering a global key,
    /// querying Accessibility, reading a real selection or changing keyboard preferences.
    func checkService(sample: String) throws {
        let board = NSPasteboard.withUniqueName()
        defer { board.releaseGlobally() }
        let selector = NSSelectorFromString("askSelection:userData:error:")
        guard responds(to: selector), Self.accepts(String(repeating: "🍎", count: 6000)),
              !Self.accepts(String(repeating: "x", count: 6001)), !Self.accepts("a\0b"),
              !Self.accepts("  "), active == .off, registration == nil else {
            throw LaunchFailure("Selection shortcut validation failed.")
        }
        var failure: NSString?
        askSelection(board, userData: nil, error: &failure)
        guard failure != nil, board.setString(sample, forType: .string) else {
            throw LaunchFailure("Empty selection was accepted or the test selection could not be created.")
        }
        failure = nil
        askSelection(board, userData: nil, error: &failure)
        guard failure == nil else { throw LaunchFailure("Could not deliver the test selection.") }
    }
}
