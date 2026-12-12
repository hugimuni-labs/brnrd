import SafariServices
import SwiftUI
import UIKit
import WebKit

/// Yours, Work and Made: brnrd.dev's board in one web view that lives as long as the session, so a tab switch keeps
/// its place. The phone's key rides as the `brnrd_app` cookie on `/v1/loom/*` (routers/loom.py), so pictures, files
/// and the event stream load as in a browser. brnrd.dev is the app-bound domain (Info.plist), which lets the board's
/// service worker keep its page on the phone: it opens on the last board with no network.
@MainActor
final class BoardHost: NSObject {
    static let cookie = "brnrd_app"
    /// Pages that need the browser's own sign-in: they open in Safari, where he is signed in.
    static let webOnly = ["/account", "/login", "/connect", "/dashboard", "/logout", "/auth"]

    let web: WKWebView
    weak var model: AppModel?
    private var place: Place = .yours
    private var watch: NSKeyValueObservation?

    init(token: String, model: AppModel) {
        self.model = model
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .default()
        configuration.limitsNavigationsToAppBoundDomains = true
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
        watch = web.observe(\.canGoBack, options: [.new]) { [weak self] web, _ in
            Task { @MainActor in self?.model?.boardBack = web.canGoBack }
        }
        Task { await open(token: token, wish: nil) }
    }

    /// Sets the key cookie, then loads the board, at a wish when an alert named one.
    func open(token: String, wish: String?) async {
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
        web.load(URLRequest(url: Self.page(wish: wish)))
    }

    func show(_ place: Place) {
        guard place != .chat else { return }
        self.place = place
        web.evaluateJavaScript("window.brnrdPlace && window.brnrdPlace('\(place.rawValue)')")
    }

    func reload() {
        model?.boardFailed = false
        if web.url == nil { web.load(URLRequest(url: Self.page(wish: nil))) } else { web.reload() }
    }

    static func page(wish: String?) -> URL {
        var parts = URLComponents(url: API.host, resolvingAgainstBaseURL: false)!
        parts.path = "/"
        if let wish, wish.range(of: "^w-[A-Za-z0-9]{1,32}$", options: .regularExpression) != nil {
            parts.queryItems = [URLQueryItem(name: "wish", value: wish)]
        }
        return parts.url!
    }

    static func onBoard(_ url: URL) -> Bool {
        url.scheme == "https" && url.host() == API.host.host()
            && !webOnly.contains { url.path == $0 || url.path.hasPrefix($0 + "/") }
    }

    /// The board draws its own places; the app's bar replaces their row and picks one. A link the board's router
    /// would take in the page (account, sign-in) or one off brnrd.dev goes to the app instead.
    static let script = """
    (function () {
      const style = document.createElement("style");
      style.textContent = "nav.phone-places{display:none !important}";
      document.documentElement.appendChild(style);
      let want = null;
      const apply = () => {
        if (!want) return;
        const button = document.querySelector('[data-phone-place="' + want + '"]');
        if (!button) return;
        if (button.getAttribute("aria-pressed") === "true") want = null;
        else button.click();
      };
      window.brnrdPlace = function (name) { want = name; apply(); };
      new MutationObserver(apply).observe(document, { childList: true, subtree: true });
      const webOnly = /^\\/(account|login|connect|dashboard|logout|auth)(\\/|$)/;
      addEventListener("click", function (e) {
        const a = e.target instanceof Element ? e.target.closest("a[href]") : null;
        if (!a) return;
        const url = new URL(a.getAttribute("href"), location.href);
        if (url.protocol !== "https:" && url.protocol !== "http:") return;
        if (url.origin === location.origin && !webOnly.test(url.pathname)) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        window.webkit.messageHandlers.brnrd.postMessage({ open: url.href });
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
        show(place)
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
        guard let body = message.body as? [String: Any], let raw = body["open"] as? String,
              let url = URL(string: raw) else { return }
        MainActor.assumeIsolated { host?.model?.openOutside(url) }
    }
}

struct BoardWeb: UIViewRepresentable {
    let host: BoardHost
    func makeUIView(context: Context) -> WKWebView { host.web }
    func updateUIView(_ web: WKWebView, context: Context) {}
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
