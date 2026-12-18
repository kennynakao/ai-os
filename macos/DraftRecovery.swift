import AppKit
import WebKit

/// Personal workspace only. Keep text in memory across a service restart, without
/// sending it to the replacement page or retaining the old page and its network activity.
@MainActor
final class DraftRecovery: NSObject {
    static let title = "Review Recovered Drafts…"
    private var item: NSMenuItem?
    private weak var reviewButton: NSButton?
    private var generation = 0
    private var pending: WKWebView?
    private(set) var texts = [String]()

    func install(in file: NSMenu) {
        item = file.addItem(withTitle: Self.title, action: #selector(review), keyEquivalent: "")
        item?.target = self
        item?.isHidden = true
    }

    func button() -> NSButton {
        let button = NSButton(title: Self.title, target: self, action: #selector(review))
        reviewButton = button
        return button
    }

    func discard() {
        generation += 1 // A pending callback must not undo a discard or quit.
        pending = nil
        texts.removeAll()
        item?.isHidden = true
        reviewButton?.isHidden = true
    }

    func capture(_ view: WKWebView, verifiedOrigin origin: URL, onChange: @escaping @MainActor () -> Void) {
        guard origin.scheme == "http", origin.host == "127.0.0.1", let port = origin.port,
              let page = view.url, page.scheme == origin.scheme, page.host == origin.host,
              page.port == port, ["", "/"].contains(page.path), page.user == nil, page.password == nil else { return }
        generation += 1
        let ticket = generation
        pending = view
        // Retrying must stay possible even if the old WebKit process hangs.
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
            if self?.generation == ticket { self?.pending = nil }
        }
        // Do not scrape dialogs, attachment contents or selected text. Check the
        // document again in case it navigated while the request was queued.
        view.callAsyncJavaScript("""
                if (location.origin !== expected || location.pathname !== '/') return [];
                const drafts = [];
                function keep(text) {
                    if (typeof text === 'string' && text.length <= 12000 && [...text].length <= 6000 && text.trim()) drafts.push(text);
                }
                keep(document.getElementById('prompt')?.value);
                if (typeof draftCache !== 'undefined') {
                    for (const [key, draft] of draftCache) if (key !== chat) keep(draft.text);
                }
                if (typeof orphanQueue !== 'undefined') for (const draft of orphanQueue) keep(draft.text);
                return drafts;
                """, arguments: ["expected": "http://127.0.0.1:\(port)"], in: nil, in: .page) { [weak self] result in
            guard let self, self.generation == ticket, self.pending != nil else { return }
            self.pending = nil
            guard case .success(let raw) = result, let drafts = raw as? [String], !drafts.isEmpty else { return }
            var seen = Set(self.texts)
            self.texts.append(contentsOf: drafts.filter { seen.insert($0).inserted })
            self.item?.isHidden = false
            onChange()
        }
    }

    @objc func review() {
        guard !texts.isEmpty else { return }
        let alert = NSAlert()
        alert.window.isRestorable = false
        alert.messageText = "Recovered Mac drafts"
        alert.informativeText = "Select text and press ⌘C to copy it. Attachments aren’t included. Check Activity before sending again. You can return here from the File menu until you quit AI OS."
        let scroll = NSScrollView(frame: NSRect(x: 0, y: 0, width: 430, height: 220))
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        let text = NSTextView(frame: scroll.contentView.bounds)
        text.isEditable = false
        text.isSelectable = true
        text.isRichText = false
        text.font = .systemFont(ofSize: 14)
        text.autoresizingMask = [.width]
        text.textContainer?.widthTracksTextView = true
        text.string = texts.joined(separator: "\n\n————————\n\n")
        scroll.documentView = text
        alert.accessoryView = scroll
        alert.addButton(withTitle: "Keep Until Quit")
        alert.addButton(withTitle: "Discard All").hasDestructiveAction = true
        if alert.runModal() == .alertSecondButtonReturn { discard() }
    }
}
