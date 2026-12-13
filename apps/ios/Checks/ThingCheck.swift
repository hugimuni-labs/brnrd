// CI's check that an alert's id reaches the board (ios.yml, "Alert ids reach the board"): compiled with
// Brnrd/Thing.swift alone and run on the Mac. On 2026-12-12 a rule of letters, digits and ":._-" refused every
// letter id, and a tapped alert opened nothing.
import Foundation

@main
struct ThingCheck {
    static func main() {
        let host = URL(string: "https://brnrd.dev")!
        var failed = 0
        func check(_ ok: Bool, _ what: String) {
            print(ok ? "ok    \(what)" : "FAIL  \(what)")
            if !ok { failed += 1 }
        }
        func carried(_ url: URL) -> String? {
            URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "thing" }?.value
        }
        // Real shapes: a letter to him (relay/out sends letter["id"], minted "<strand>/<stem>"), a loom notice, a wish
        // (a delivery's ref), a thread; then what no id has today but the rule lets through.
        for id in ["s-ae66-rqmpmv/afw0r", "loom/wait-9ae6f6402a", "w-n24egfztzryh", "thread:ios-app", "a+b&c=d#e f"] {
            check(Thing.safe(id), "safe: \(id)")
            let url = Thing.page(id, on: host)
            check(carried(url) == id, "the page carries \(id): \(url.absoluteString)")
            let query = URLComponents(url: url, resolvingAgainstBaseURL: false)?.percentEncodedQuery ?? ""
            check(!query.dropFirst("thing=".count).contains { "+&#= ".contains($0) }, "encoded: \(query)")
        }
        for (id, why) in [("", "empty"), (String(repeating: "a", count: 129), "over 128"),
                          ("s-ae66-x/a\nb", "a newline"), ("a\u{0}b", "a NUL")] {
            check(!Thing.safe(id), "refused: \(why)")
            check(Thing.page(id, on: host).query == nil, "the page drops it: \(why)")
        }
        check(Thing.page(nil, on: host).absoluteString == "https://brnrd.dev/", "no thing: the board's page")
        if failed > 0 {
            print("\(failed) failed")
            exit(1)
        }
    }
}
