// Real WebKit with HTML in memory. No app bundle, network, or clipboard access.
import AppKit
import WebKit

@main @MainActor
struct RecoveryTest {
    static let origin = URL(string: "http://127.0.0.1:51345")!

    static func page() async throws -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        let web = WKWebView(frame: .zero, configuration: config)
        web.loadHTMLString("""
            <!doctype html><meta http-equiv="Content-Security-Policy" content="connect-src 'none'">
            <textarea id="prompt">Visible draft 日本語</textarea>
            <textarea id="unrelated">private notes</textarea>
            <script>
              let unexpected = 0;
              window.fetch = () => ++unexpected;
              Object.defineProperty(navigator, 'clipboard', {value: {
                writeText: () => ++unexpected, readText: () => ++unexpected
              }});
              const chat = 'current';
              const draftCache = new Map([
                ['current', {text:'outdated'}],
                ['other', {text:'cached draft', files:['file-identifier'], image:{data:'binary'}}],
                ['blank', {text:'  '}],
                ['emoji', {text:'🍎'.repeat(3500)}],
                ['too-many', {text:'x'.repeat(6001)}],
                ['very-long', {text:'🍎'.repeat(6001)}]
              ]);
              const orphanQueue = [{text:'recovered draft'}];
            </script>
            """, baseURL: origin)
        for _ in 0..<100 {
            if !web.isLoading, web.url != nil,
               (try? await web.evaluateJavaScript("typeof draftCache !== 'undefined'")) as? Bool == true {
                return web
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        throw NSError(domain: "Test page did not load", code: 1)
    }

    static func exercise() async throws {
        let recovery = DraftRecovery()
        let menu = NSMenu()
        recovery.install(in: menu)
        let view = try await page()
        let wrong = URL(string: "http://127.0.0.1:51234")!
        recovery.capture(view, verifiedOrigin: wrong) { fatalError("Accepted a different workspace port") }
        try await Task.sleep(for: .milliseconds(150))
        precondition(menu.items[0].isHidden && recovery.texts.isEmpty)
        recovery.capture(view, verifiedOrigin: origin) { fatalError("Late callback undid discard") }
        recovery.discard()
        try await Task.sleep(for: .milliseconds(150))
        precondition(recovery.texts.isEmpty)

        recovery.capture(view, verifiedOrigin: origin) {}
        for _ in 0..<100 {
            if !recovery.texts.isEmpty { break }
            try await Task.sleep(for: .milliseconds(50))
        }
        let unchanged = try await view.evaluateJavaScript("""
            unexpected === 0 && localStorage.length === 0 && sessionStorage.length === 0 &&
                document.getElementById("prompt").value === "Visible draft 日本語"
            """)
        precondition(unchanged as? Bool == true)
        recovery.discard()

        var detached: WKWebView? = try await page()
        let released = { [weak old = detached] in old == nil }
        recovery.capture(detached!, verifiedOrigin: origin) {}
        detached = nil
        for _ in 0..<100 {
            if !recovery.texts.isEmpty && released() { break }
            try await Task.sleep(for: .milliseconds(50))
        }
        precondition(released(), "Stale web view retained")
        precondition(recovery.texts == ["Visible draft 日本語", "cached draft", String(repeating: "🍎", count: 3500), "recovered draft"])
        precondition(!menu.items[0].isHidden)
        let button = recovery.button()
        recovery.discard()
        precondition(recovery.texts.isEmpty && menu.items[0].isHidden && button.isHidden)
        print("Native draft recovery, origin isolation, old page release and discard passed")
    }

    static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        Task {
            do { try await exercise(); exit(0) }
            catch { print(error); exit(1) }
        }
        app.run()
    }
}
