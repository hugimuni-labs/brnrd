import SwiftUI
import WebKit

/// The website, for a tab whose native view did not load. The app does not sort or label it.
struct BoardWeb: UIViewRepresentable {
    var token: String
    var place: Place
    var wish: String?

    func makeCoordinator() -> Coordinator { Coordinator(place: place, wish: wish) }

    func makeUIView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        let script = WKUserScript(
            source: Self.source(token: token), injectionTime: .atDocumentStart, forMainFrameOnly: true
        )
        configuration.userContentController.addUserScript(script)
        let web = WKWebView(frame: .zero, configuration: configuration)
        web.navigationDelegate = context.coordinator
        web.isOpaque = false
        web.backgroundColor = UIColor(red: 12 / 255, green: 9 / 255, blue: 6 / 255, alpha: 1)
        web.scrollView.backgroundColor = web.backgroundColor
        web.load(URLRequest(url: Self.page(wish: wish)))
        return web
    }

    func updateUIView(_ web: WKWebView, context: Context) {
        let placeChanged = context.coordinator.place != place
        context.coordinator.place = place
        if context.coordinator.wish != wish {
            context.coordinator.wish = wish
            web.load(URLRequest(url: Self.page(wish: wish)))
        } else if placeChanged {
            context.coordinator.apply(web)
        }
    }

    static func page(wish: String?) -> URL {
        var parts = URLComponents(url: API.host, resolvingAgainstBaseURL: false)!
        parts.path = "/"
        if let wish, wish.range(of: "^w-[A-Za-z0-9]{1,32}$", options: .regularExpression) != nil {
            parts.queryItems = [URLQueryItem(name: "wish", value: wish)]
        }
        return parts.url!
    }

    /// Hands the bearer to the page's own fetches. It is attached only to this host.
    static func source(token: String) -> String {
        let literal = (try? String(data: JSONEncoder().encode(token), encoding: .utf8)) ?? "\"\""
        return """
        (function () {
          const token = \(literal);
          const auth = "Bearer " + token;
          const nativeFetch = window.fetch.bind(window);
          function same(input) {
            try {
              const raw = typeof input === "string" ? input : input.url;
              return new URL(raw, location.href).host === location.host;
            } catch (e) { return false; }
          }
          window.fetch = function (input, init) {
            if (!same(input)) return nativeFetch(input, init);
            const next = Object.assign({}, init);
            const headers = new Headers(next.headers || (input instanceof Request ? input.headers : undefined));
            if (!headers.has("Authorization")) headers.set("Authorization", auth);
            next.headers = headers;
            return nativeFetch(input, next);
          };
          class AuthedEventSource {
            constructor(url) {
              this.url = String(url);
              this.readyState = 0;
              this.onerror = null;
              this.listeners = {};
              this.closed = false;
              this.connect();
            }
            addEventListener(type, fn) { (this.listeners[type] || (this.listeners[type] = [])).push(fn); }
            close() { this.closed = true; this.readyState = 2; if (this.ctrl) this.ctrl.abort(); }
            connect() {
              const ctrl = new AbortController();
              this.ctrl = ctrl;
              nativeFetch(this.url, { headers: { Authorization: auth, Accept: "text/event-stream" }, signal: ctrl.signal, cache: "no-store" })
                .then(async (response) => {
                  if (!response.ok || !response.body) throw new Error(String(response.status));
                  this.readyState = 1;
                  const reader = response.body.getReader();
                  const decoder = new TextDecoder();
                  let buf = "";
                  while (!this.closed) {
                    const step = await reader.read();
                    if (step.done) break;
                    buf += decoder.decode(step.value, { stream: true });
                    let cut;
                    while ((cut = buf.indexOf("\\n\\n")) >= 0) {
                      this.dispatch(buf.slice(0, cut));
                      buf = buf.slice(cut + 2);
                    }
                  }
                })
                .catch(() => { if (!this.closed && this.onerror) this.onerror(new Event("error")); });
            }
            dispatch(block) {
              if (!block || block.charAt(0) === ":") return;
              let event = "message";
              let data = "";
              block.split("\\n").forEach((line) => {
                if (line.indexOf("event:") === 0) event = line.slice(6).trim();
                else if (line.indexOf("data:") === 0) data += line.slice(5).trim();
              });
              const ev = new MessageEvent(event, { data: data });
              (this.listeners[event] || []).forEach((fn) => fn(ev));
            }
          }
          window.EventSource = AuthedEventSource;
          window.brnrdPlace = function (name) {
            const button = document.querySelector('[data-phone-place="' + name + '"]');
            if (button && button.getAttribute("aria-pressed") !== "true") button.click();
          };
          const style = document.createElement("style");
          style.textContent = "nav.phone-places,.write-area{display:none !important}";
          document.documentElement.appendChild(style);
        })();
        """
    }

    final class Coordinator: NSObject, WKNavigationDelegate {
        var place: Place
        var wish: String?
        init(place: Place, wish: String?) {
            self.place = place
            self.wish = wish
        }
        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { apply(webView) }
        func apply(_ web: WKWebView) {
            let name = place.rawValue
            guard name != "chat" else { return }
            let js = "window.brnrdPlace && window.brnrdPlace('\(name)')"
            web.evaluateJavaScript(js)
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak web] in
                web?.evaluateJavaScript(js)
            }
        }
    }
}
