import SafariServices
import SwiftUI
import UIKit
import WebKit

/// The app is brnrd.dev's board: one web view that lives as long as the session, so leaving the app and coming back
/// finds it where it was. The board draws everything a person reads and writes, the conversation included; the app
/// adds only what a web page cannot do (sign-in that stays, alerts, the share sheet). The phone's key rides as the
/// `brnrd_app` cookie on `/v1/loom/*` (routers/loom.py), so pictures, files and the event stream load as in a
/// browser. brnrd.dev is the app-bound domain (Info.plist), which lets the board's service worker keep its page on
/// the phone: it opens on the last board with no network.
@MainActor
final class BoardHost: NSObject {
    static let cookie = "brnrd_app"
    /// Pages that need the browser's own sign-in: they open in Safari, where he is signed in.
    static let webOnly = ["/account", "/login", "/connect", "/dashboard", "/logout", "/auth"]

    let web: WKWebView
    weak var model: AppModel?
    private var watch: [NSKeyValueObservation] = []
    /// What an alert or a share asked for before the board had loaded: done once it has.
    private var waiting: [(String, [String: Any])] = []

    /// The board's web view settings, shared with the CI probe below. `limitsNavigationsToAppBoundDomains` is what
    /// opens the restricted APIs on brnrd.dev (cookies, user scripts, message handlers, and service workers).
    static func configuration() -> WKWebViewConfiguration {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .default()
        configuration.limitsNavigationsToAppBoundDomains = true
        return configuration
    }

    init(token: String, model: AppModel) {
        self.model = model
        let configuration = Self.configuration()
        configuration.userContentController.addUserScript(
            WKUserScript(source: Self.script, injectionTime: .atDocumentStart, forMainFrameOnly: true)
        )
        web = WKWebView(frame: .zero, configuration: configuration)
        super.init()
        configuration.userContentController.add(Relay(self), name: "brnrd")
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = true
        web.isOpaque = false
        web.backgroundColor = .systemBackground
        web.underPageBackgroundColor = .systemBackground
        watch = [
            web.observe(\.url, options: [.new]) { [weak self] web, _ in
                let away = web.url.map { $0.path != "/" && $0.path != "" } ?? false
                Task { @MainActor in self?.model?.offBoard = away }
            },
        ]
        Task { await open(token: token, thing: nil) }
    }

    /// Sets the key cookie, then loads the board, at a thing when an alert named one.
    func open(token: String, thing: String?) async {
        if let host = API.host.host(), let cookie = HTTPCookie(properties: [
            .domain: host,
            .path: "/v1/loom",
            .name: Self.cookie,
            .value: token,
            .secure: "TRUE",
            .expires: Date().addingTimeInterval(400 * 86_400),
            .sameSitePolicy: HTTPCookieStringPolicy.sameSiteStrict.rawValue,
            HTTPCookiePropertyKey("HttpOnly"): "TRUE",
        ]) {
            await web.configuration.websiteDataStore.httpCookieStore.setCookie(cookie)
        }
        model?.boardFailed = false
        web.load(URLRequest(url: Thing.page(thing, on: API.host)))
    }

    /// A letter or wish an alert named, opened by the board itself: in the conversation or in its thread.
    func show(thing: String) {
        guard Thing.safe(thing) else { return }
        run("b.openThing(thing)", ["thing": thing])
    }

    func showAlert(kind: String, ref: String) {
        guard Thing.safe(ref) else { return }
        run("await b.openAlert(kind, ref)", ["kind": kind, "ref": ref])
    }

    /// Files shared to brnrd from another app go into the conversation's write box, where he adds words and sends.
    func hand(_ files: [(name: String, mime: String, data: Data)]) {
        guard !files.isEmpty else { return }
        let rows = files.map { ["name": $0.name, "mime": $0.mime, "data": $0.data.base64EncodedString()] }
        run(
            "await b.go('inbox'); b.attach(files.map((f) => new File("
                + "[Uint8Array.from(atob(f.data), (c) => c.charCodeAt(0))], f.name, { type: f.mime })))",
            ["files": rows]
        )
    }

    /// `window.__board` is the board's own handle (Board.svelte): the app calls it, never the board's markup. What
    /// the call carries goes in as arguments, never into the script's text.
    private func run(_ body: String, _ arguments: [String: Any]) {
        guard web.url?.path == "/", !web.isLoading else {
            waiting.append((body, arguments))
            return
        }
        // The page can still be mounting the board after its load finished: wait for its handle, up to ten seconds.
        let script = "for (let i = 0; i < 100 && !window.__board; i++) await new Promise((r) => setTimeout(r, 100)); "
            + "const b = window.__board; if (!b) return false; \(body); return true;"
        web.callAsyncJavaScript(script, arguments: arguments, in: nil, in: .page) { [weak self] result in
            if case .success(let done) = result, done as? Bool == true { return }
            Task { @MainActor in self?.waiting.append((body, arguments)) }
        }
    }

    private func flush() {
        let held = waiting
        waiting = []
        for (body, arguments) in held { run(body, arguments) }
    }

    func reload() {
        model?.boardFailed = false
        if web.url == nil { web.load(URLRequest(url: Thing.page(nil, on: API.host))) } else { web.reload() }
    }

    static func isPricing(_ url: URL) -> Bool {
        url.host() == API.host.host() && (url.path == "/pricing" || url.path.hasPrefix("/pricing/"))
    }

    static func onBoard(_ url: URL) -> Bool {
        url.scheme == "https" && url.host() == API.host.host()
            && !isPricing(url)
            && !webOnly.contains { url.path == $0 || url.path.hasPrefix($0 + "/") }
    }

    /// A link the board's router would take in the page (account, sign-in) or one off brnrd.dev goes to the app.
    /// `brnrdApp` tells the board it runs inside the app, which shows the app's Settings on its first screen.
    static let script = """
    (function () {
      window.brnrdApp = {
        settings: function () { window.webkit.messageHandlers.brnrd.postMessage({ settings: true }); }
      };
      const pricing = /^\\/pricing(\\/|$)/;
      const webOnly = /^\\/(account|login|connect|dashboard|logout|auth)(\\/|$)/;
      addEventListener("click", function (e) {
        const a = e.target instanceof Element ? e.target.closest("a[href]") : null;
        if (!a) return;
        const url = new URL(a.getAttribute("href"), location.href);
        if (url.protocol !== "https:" && url.protocol !== "http:") return;
        const inApp = url.origin === location.origin;
        if (inApp && !pricing.test(url.pathname) && !webOnly.test(url.pathname)) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        if (!inApp || !pricing.test(url.pathname)) {
          window.webkit.messageHandlers.brnrd.postMessage({ open: url.href });
        }
      }, true);
    })();
    """
}

extension BoardHost: WKNavigationDelegate, WKUIDelegate {
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
        guard let url = action.request.url else { return .cancel }
        if ["about", "blob", "data"].contains(url.scheme ?? "") { return .allow }
        if Self.onBoard(url) { return .allow }
        if action.targetFrame?.isMainFrame == false { return .cancel }
        model?.openOutside(url)
        return .cancel
    }

    /// A link that asks for a new window: on the board it opens in place, and back returns.
    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for action: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        guard let url = action.request.url else { return nil }
        if Self.onBoard(url) { webView.load(action.request) } else { model?.openOutside(url) }
        return nil
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        flush()
    }

    /// No page and nothing held: the first open with no network. The service worker answers every later one.
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code == NSURLErrorCancelled { return }
        model?.boardFailed = true
    }
}

/// Holds the board weakly: a content controller keeps its handlers alive.
private final class Relay: NSObject, WKScriptMessageHandler {
    weak var host: BoardHost?
    init(_ host: BoardHost) { self.host = host }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any] else { return }
        if body["settings"] as? Bool == true {
            MainActor.assumeIsolated { host?.model?.settings = true }
        } else if let raw = body["open"] as? String, let url = URL(string: raw) {
            MainActor.assumeIsolated { host?.model?.openOutside(url) }
        }
    }
}

struct BoardWeb: UIViewRepresentable {
    let host: BoardHost
    func makeUIView(context: Context) -> WKWebView { host.web }
    func updateUIView(_ web: WKWebView, context: Context) {}
}

/// The public demo runs in an isolated WebView with no account cookie, shares or native bridge.
struct DemoBoardWeb: UIViewRepresentable {
    let exit: () -> Void
    let fail: () -> Void

    func makeCoordinator() -> Navigation { Navigation(exit: exit, fail: fail) }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = context.coordinator
        web.load(URLRequest(url: API.host.appendingPathComponent("demo")))
        return web
    }

    func updateUIView(_ web: WKWebView, context: Context) {}

    final class Navigation: NSObject, WKNavigationDelegate {
        let exit: () -> Void
        let fail: () -> Void

        init(exit: @escaping () -> Void, fail: @escaping () -> Void) {
            self.exit = exit
            self.fail = fail
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            if (error as NSError).code != NSURLErrorCancelled { fail() }
        }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
            guard let url = action.request.url, url.scheme == "https", url.host() == API.host.host() else {
                return .cancel
            }
            if url.path == "/login" { exit() }
            return url.path == "/demo" || url.path == "/demo/" ? .allow : .cancel
        }
    }
}

/// A page off brnrd.dev, in Safari's sheet: Done returns to the board.
struct SafariSheet: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context: Context) -> SFSafariViewController { SFSafariViewController(url: url) }
    func updateUIViewController(_ controller: SFSafariViewController, context: Context) {}
}

struct Outside: Identifiable {
    let url: URL
    var id: String { url.absoluteString }
}

#if DEBUG
/// CI's proof that the board's service worker can run in this app (ios.yml, launch argument `-probe-service-worker`):
/// the board's own web view settings open brnrd.dev, register `/service-worker.js` there and print what WebKit said
/// as one `BRNRD_PROBE` line on stdout. Outside app-bound domains WebKit refuses the job itself; on brnrd.dev before
/// the worker is deployed, the fetch of the script fails instead.
@MainActor
final class ServiceWorkerProbe: NSObject, WKNavigationDelegate {
    static var running: ServiceWorkerProbe?
    private let web = WKWebView(frame: .zero, configuration: BoardHost.configuration())

    static func startIfAsked() {
        guard ProcessInfo.processInfo.arguments.contains("-probe-service-worker") else { return }
        let probe = ServiceWorkerProbe()
        running = probe
        probe.web.navigationDelegate = probe
        probe.web.load(URLRequest(url: API.host))
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        Task {
            let script = """
            const out = { page: location.href, sw: "serviceWorker" in navigator };
            if (out.sw) {
              const wait = (ms) => new Promise((r) => setTimeout(() => r("timeout"), ms));
              try {
                const reg = await navigator.serviceWorker.register("/service-worker.js");
                out.register = "registered " + reg.scope;
                out.ready = await Promise.race([navigator.serviceWorker.ready.then(() => "active"), wait(15000)]);
              } catch (e) {
                out.register = "refused: " + e.message;
              }
            }
            return JSON.stringify(out);
            """
            let said: String
            do {
                said = (try await webView.callAsyncJavaScript(script, contentWorld: .page) as? String) ?? "no answer"
            } catch {
                said = "{\"error\": \"\(error.localizedDescription)\"}"
            }
            FileHandle.standardOutput.write(Data("BRNRD_PROBE \(said)\n".utf8))
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        FileHandle.standardOutput.write(Data("BRNRD_PROBE {\"load\": \"\(error.localizedDescription)\"}\n".utf8))
    }
}
#endif
