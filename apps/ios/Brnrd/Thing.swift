import Foundation

/// The id an alert names, as the server sent it: a letter (`<strand>/<stem>`, `loom/wait-…`) or a wish (`w-…`). The
/// app never parses it, and it reaches the board as a callAsyncJavaScript argument or a percent-encoded query value,
/// never as script text. So the rule is the server's own bound (routers/ios.py OutboundLetter, 128) and no control
/// characters. Foundation only: CI compiles this file with Checks/ThingCheck.swift and runs it on the Mac.
enum Thing {
    static func safe(_ raw: String) -> Bool {
        !raw.isEmpty && raw.count <= 128
            && !raw.unicodeScalars.contains { CharacterSet.controlCharacters.contains($0) }
    }

    /// Left as they are in the query; everything else is percent-encoded, `+` and `&` included, so the board's
    /// `searchParams.get('thing')` (Board.svelte) reads back exactly what the server sent.
    private static let plain = CharacterSet(
        charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~:/")

    /// The board's page on `host`, at `thing` when it is safe.
    static func page(_ thing: String?, on host: URL) -> URL {
        var parts = URLComponents(url: host, resolvingAgainstBaseURL: false)!
        parts.path = "/"
        if let thing, safe(thing), let value = thing.addingPercentEncoding(withAllowedCharacters: plain) {
            parts.percentEncodedQuery = "thing=" + value
        }
        return parts.url!
    }
}
