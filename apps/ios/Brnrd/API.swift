import Foundation

/// brnrd.dev as the iPhone session sees it. Alerts carry an id; the letter text is read here.
struct API {
    static let host = URL(string: "https://brnrd.dev")!
    /// Debug runs talk to the sandbox gateway. A Release build (TestFlight, the store) uses production.
    static var pushEnvironment: String {
        #if DEBUG
        "sandbox"
        #else
        "production"
        #endif
    }

    struct Failure: Error {
        var unauthorized: Bool
        var text: String
    }

    struct Pairing: Decodable {
        var pairCode: String
        var pairURL: String
        var pollSecret: String
        var expiresAt: String
        enum CodingKeys: String, CodingKey {
            case pairCode = "pair_code"
            case pairURL = "pair_url"
            case pollSecret = "poll_secret"
            case expiresAt = "expires_at"
        }
    }

    struct Poll: Decodable {
        var status: String
        var appToken: String?
        enum CodingKeys: String, CodingKey {
            case status
            case appToken = "app_token"
        }
    }

    struct Letter: Identifiable, Decodable, Equatable {
        var id: String
        var at: String
        var from: String
        var body: String?
        var person: Bool?
        var re: String?
        var blobs: [Blob]?
        var page: Page?
    }

    struct Page: Decodable, Equatable {
        var url: String
        var name: String
    }

    struct Blob: Decodable, Equatable {
        var sha: String
        var mime: String
        var size: Int
    }

    struct ThreadPart: Decodable {
        var letters: [Letter]
    }

    struct BoardIndex: Decodable {
        var threadIDs: [String]
        struct Row: Decodable { var id: String }
        enum CodingKeys: String, CodingKey { case threads }
        init(from decoder: Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            threadIDs = (try container.decodeIfPresent([Row].self, forKey: .threads) ?? []).map(\.id)
        }
    }

    struct Machine: Decodable {
        var online: Bool
        var lastSeenAt: String?
        enum CodingKeys: String, CodingKey {
            case online
            case lastSeenAt = "last_seen_at"
        }
    }

    struct Sent: Decodable {
        var id: String
        var machine: Machine?
    }

    /// One JSON value, so an action body can be posted back as the server sent it.
    enum JSONValue: Equatable {
        case string(String)
        case int(Int)
        case double(Double)
        case bool(Bool)
        case object([String: JSONValue])
        case array([JSONValue])
        case null

        var foundation: Any {
            switch self {
            case .string(let value): return value
            case .int(let value): return value
            case .double(let value): return value
            case .bool(let value): return value
            case .object(let value): return value.mapValues { $0.foundation }
            case .array(let value): return value.map { $0.foundation }
            case .null: return NSNull()
            }
        }

        var string: String? {
            if case .string(let value) = self { return value }
            return nil
        }
    }

    /// The view contract (views.py). Unknown fields are ignored. Order is the array order.
    struct LoomView: Decodable, Equatable {
        var view: String
        var v: Int
        var at: String
        var title: String
        var sections: [LoomSection]
    }

    struct LoomSection: Decodable, Equatable, Identifiable {
        var id: String
        var title: String
        var rows: [LoomRow]
    }

    struct LoomMark: Decodable, Equatable {
        var kind: String
        var state: String
    }

    struct LoomOpen: Decodable, Equatable {
        var view: String
        var id: String
    }

    struct LoomAction: Decodable, Equatable, Identifiable {
        var id: String
        var label: String
        var style: String?
        var post: String?
        var body: [String: JSONValue]?
        var hides: Bool?
        var compose: [String: JSONValue]?
    }

    struct LoomRow: Decodable, Equatable, Identifiable {
        var key: String
        var kind: String
        var mark: LoomMark
        var title: String
        var line: String?
        var at: String?
        var movedAt: String?
        var goal: String?
        var open: LoomOpen?
        var actions: [LoomAction]?

        var id: String { key }

        enum CodingKeys: String, CodingKey {
            case key, kind, mark, title, line, at, goal, open, actions
            case movedAt = "moved_at"
        }
    }

    let token: String

    func startPair(label: String) async throws -> Pairing {
        try await send(
            "POST", "/v1/accounts/pair",
            json: ["kind": "ios", "device_label": label],
            authorized: false
        )
    }

    func poll(code: String, secret: String) async throws -> Poll {
        try await send(
            "POST", "/v1/accounts/pair/\(path(code))/poll",
            json: ["poll_secret": secret],
            authorized: false
        )
    }

    func registerDevice(hex: String) async throws {
        let _: Empty = try await send(
            "PUT", "/v1/loom/ios-device",
            json: ["device_token": hex, "environment": Self.pushEnvironment]
        )
    }

    func signOut() async throws {
        let _: Empty = try await send("DELETE", "/v1/loom/ios-session")
    }

    func thread(_ id: String) async throws -> ThreadPart {
        try await send("GET", "/v1/loom/thread/\(path(id))")
    }

    func index() async throws -> BoardIndex {
        try await send("GET", "/v1/loom/index")
    }

    /// The letter as the server ordered it inside a thread. No second ordering here.
    func letter(_ id: String) async throws -> Letter? {
        let inbox = try await thread("inbox")
        if let found = inbox.letters.first(where: { $0.id == id }) { return found }
        let names = try await index().threadIDs
        for name in names.prefix(12) where name != "inbox" {
            let part = try await thread(name)
            if let found = part.letters.first(where: { $0.id == id }) { return found }
        }
        return nil
    }

    /// One list screen, as the server computed it. The caller draws `sections` in order.
    func loomView(_ name: String) async throws -> LoomView {
        try await send("GET", "/v1/loom/view/\(path(name))")
    }

    func seen(_ name: String) async throws {
        let _: Empty = try await send("POST", "/v1/loom/seen", json: ["view": name])
    }

    /// POSTs an action body to its path. The path has to be on this host.
    func post(path: String, json: [String: JSONValue]) async throws {
        guard Self.onHost(path) else {
            throw Failure(unauthorized: false, text: "that action is not on this host")
        }
        var payload: [String: Any] = [:]
        for (key, value) in json { payload[key] = value.foundation }
        let _: Empty = try await send("POST", path, jsonObject: payload)
    }

    /// An action button is drawn only when it has exactly one of a host path or a composer.
    static func drawable(_ action: LoomAction) -> Bool {
        let post = action.post.map(onHost) ?? false
        let compose = action.compose != nil
        return post != compose
    }

    /// A path on this host: starts with `/`, and the next character is not `/` or `\`.
    static func onHost(_ path: String) -> Bool {
        guard path.hasPrefix("/") else { return false }
        guard path.count >= 2 else { return true }
        let second = path[path.index(path.startIndex, offsetBy: 1)]
        return second != "/" && second != "\\"
    }

    func upload(name: String, mime: String, data: Data) async throws -> String {
        var parts = URLComponents(url: Self.host, resolvingAgainstBaseURL: false)!
        parts.path = "/v1/loom/files"
        parts.queryItems = [URLQueryItem(name: "name", value: name)]
        var request = URLRequest(url: parts.url!)
        request.httpMethod = "POST"
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue(mime.isEmpty ? "application/octet-stream" : mime, forHTTPHeaderField: "Content-Type")
        request.httpBody = data
        let (body, response) = try await URLSession.shared.data(for: request)
        try Self.check(response, body)
        let parsed = try JSONDecoder().decode([String: String].self, from: body)
        guard let file = parsed["file"] else { throw Failure(unauthorized: false, text: "the server sent no file token") }
        return file
    }

    func sendLetter(text: String, re: String?, files: [String], extra: [String: JSONValue] = [:]) async throws -> Sent {
        var payload: [String: Any] = ["thread": "inbox", "body": text]
        if let re, !re.isEmpty { payload["re"] = re }
        if !files.isEmpty { payload["files"] = files }
        for (key, value) in extra where !["thread", "body", "files", "re"].contains(key) {
            payload[key] = value.foundation
        }
        return try await send("POST", "/v1/loom/letters", jsonObject: payload)
    }

    func fileData(sha: String) async -> Data? {
        guard sha.range(of: "^[0-9a-f]{64}$", options: .regularExpression) != nil else { return nil }
        var request = URLRequest(url: endpoint("/v1/loom/file/\(sha)"))
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        guard let (data, response) = try? await URLSession.shared.data(for: request),
              let http = response as? HTTPURLResponse, http.statusCode == 200
        else { return nil }
        return data
    }

    /// Reads until the server closes the 240s stream. Calls `onIndex` for each index event.
    func events(onIndex: @escaping @MainActor () -> Void) async throws {
        var request = URLRequest(url: endpoint("/v1/loom/events"))
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        request.timeoutInterval = 260
        let (bytes, response) = try await URLSession.shared.bytes(for: request)
        try Self.check(response, Data())
        var event = "message"
        for try await line in bytes.lines {
            if Task.isCancelled { return }
            if line.isEmpty {
                if event == "index" { await onIndex() }
                event = "message"
                continue
            }
            if line.hasPrefix(":") { continue }
            if line.hasPrefix("event:") {
                event = line.dropFirst(6).trimmingCharacters(in: .whitespaces)
            }
        }
    }

    private struct Empty: Decodable {}

    private func send<T: Decodable>(_ method: String, _ path: String, json: [String: String]? = nil, jsonObject: [String: Any]? = nil, authorized: Bool = true) async throws -> T {
        var request = URLRequest(url: endpoint(path))
        request.httpMethod = method
        if authorized { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        let payload = jsonObject ?? json.map { $0 as [String: Any] }
        if let payload {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONSerialization.data(withJSONObject: payload)
        }
        let (body, response) = try await URLSession.shared.data(for: request)
        try Self.check(response, body)
        if T.self == Empty.self, body.isEmpty { return Empty() as! T }
        do { return try JSONDecoder().decode(T.self, from: body) }
        catch { throw Failure(unauthorized: false, text: "the server sent a shape this app does not know") }
    }

    private func endpoint(_ path: String) -> URL {
        var parts = URLComponents(url: Self.host, resolvingAgainstBaseURL: false)!
        let split = path.split(separator: "?", maxSplits: 1).map(String.init)
        parts.path = split[0]
        if split.count == 2 { parts.percentEncodedQuery = split[1] }
        return parts.url!
    }

    private func path(_ id: String) -> String {
        id.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? id
    }

    private static func check(_ response: URLResponse, _ body: Data) throws {
        guard let http = response as? HTTPURLResponse else {
            throw Failure(unauthorized: false, text: "no response")
        }
        guard (200..<300).contains(http.statusCode) else {
            let parsed = (try? JSONSerialization.jsonObject(with: body) as? [String: Any]) ?? [:]
            let text = (parsed["error"] as? String) ?? (parsed["detail"] as? String) ?? "the server said \(http.statusCode)"
            throw Failure(unauthorized: http.statusCode == 401, text: text)
        }
    }
}

extension API.JSONValue: Decodable {
    private struct Key: CodingKey {
        var stringValue: String
        var intValue: Int?
        init?(stringValue: String) { self.stringValue = stringValue }
        init?(intValue: Int) { return nil }
    }

    init(from decoder: Decoder) throws {
        if let keyed = try? decoder.container(keyedBy: Key.self) {
            var object: [String: API.JSONValue] = [:]
            for key in keyed.allKeys {
                object[key.stringValue] = try keyed.decode(API.JSONValue.self, forKey: key)
            }
            self = .object(object)
            return
        }
        if var unkeyed = try? decoder.unkeyedContainer() {
            var values: [API.JSONValue] = []
            while !unkeyed.isAtEnd {
                values.append(try unkeyed.decode(API.JSONValue.self))
            }
            self = .array(values)
            return
        }
        let box = try decoder.singleValueContainer()
        if box.decodeNil() {
            self = .null
        } else if let value = try? box.decode(Bool.self) {
            self = .bool(value)
        } else if let value = try? box.decode(Int.self) {
            self = .int(value)
        } else if let value = try? box.decode(Double.self) {
            self = .double(value)
        } else if let value = try? box.decode(String.self) {
            self = .string(value)
        } else {
            throw DecodingError.dataCorruptedError(in: box, debugDescription: "unknown json")
        }
    }
}

enum Clock {
    static func parse(_ raw: String) -> Date? {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = formatter.date(from: raw) { return date }
        formatter.formatOptions = [.withInternetDateTime]
        if let date = formatter.date(from: raw) { return date }
        return formatter.date(from: raw.replacingOccurrences(of: "+00:00", with: "Z"))
    }

    /// The clock the server wrote, shown as UTC. Not a sort key.
    static func short(_ raw: String) -> String {
        guard let t = raw.range(of: "T") else { return raw }
        return String(raw[t.upperBound...].prefix(5)) + "Z"
    }
}
