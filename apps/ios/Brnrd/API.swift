import Foundation

/// brnrd.dev as the app's own code sees it: pairing, the alert device, answers from an alert. The board reads
/// everything else itself, in the web view.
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
        var termsVersion: String?
        enum CodingKeys: String, CodingKey {
            case status
            case appToken = "app_token"
            case termsVersion = "terms_version"
        }
    }

    struct Sent: Decodable {
        var id: String
    }

    let token: String

    struct AppleChallenge: Decodable {
        let nonce: String
        let secret: String
    }

    struct GitHubLink: Decodable {
        let url: String
    }

    struct LinkStatus: Decodable {
        let ready: Bool
        let accountID: String?
        let githubLogin: String?

        enum CodingKeys: String, CodingKey {
            case ready
            case accountID = "account_id"
            case githubLogin = "github_login"
        }
    }

    struct ComputerStatus: Decodable {
        let connected: Bool
        let appleOnly: Bool
        let appleLinked: Bool

        enum CodingKeys: String, CodingKey {
            case connected
            case appleOnly = "apple_only"
            case appleLinked = "apple_linked"
        }
    }

    func appleAvailable() async throws -> Bool {
        struct Availability: Decodable { let enabled: Bool }
        let status: Availability = try await send("GET", "/v1/ios/apple/availability", authorized: false)
        return status.enabled
    }

    func appleBegin() async throws -> AppleChallenge {
        try await send("POST", "/v1/ios/apple/begin", authorized: false)
    }

    func appleVerify(secret: String, identityToken: String, code: String) async throws -> Poll {
        try await send("POST", "/v1/ios/apple/verify",
                       json: ["secret": secret, "token": identityToken, "code": code], authorized: false)
    }

    func appleLink(secret: String) async throws -> GitHubLink {
        try await send("POST", "/v1/ios/apple/link", json: ["secret": secret], authorized: false)
    }

    func appleLinkStatus(secret: String, proof: String) async throws -> LinkStatus {
        try await send("POST", "/v1/ios/apple/link-status", json: ["secret": secret, "proof": proof], authorized: false)
    }

    func appleFinish(secret: String, accountID: String?, proof: String?, termsVersion: String) async throws -> Poll {
        var payload = ["secret": secret, "choice": accountID == nil ? "new" : "link", "terms_version": termsVersion]
        if let accountID { payload["github_account_id"] = accountID }
        if let proof { payload["proof"] = proof }
        return try await send("POST", "/v1/ios/apple/finish", json: payload, authorized: false)
    }

    func computerStatus() async throws -> ComputerStatus {
        try await send("GET", "/v1/ios/computer")
    }

    func connectComputer(code: String) async throws {
        let _: Empty = try await send("POST", "/v1/ios/computer", json: ["code": code])
    }

    func deleteAccount() async throws {
        let _: Empty = try await send("POST", "/v1/ios/account/delete", json: ["confirmation": "DELETE"])
    }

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

    func unregisterDevice() async throws {
        let _: Empty = try await send("DELETE", "/v1/loom/ios-device")
    }

    func signOut() async throws {
        let _: Empty = try await send("DELETE", "/v1/loom/ios-session")
    }

    /// A cheap read that answers 401 once the key is revoked.
    func check() async throws {
        let _: Empty = try await send("GET", "/v1/loom/index")
    }

    /// An answer from an alert, into the conversation.
    func sendLetter(text: String, re: String?) async throws -> Sent {
        var payload: [String: Any] = ["thread": "inbox", "body": text]
        if let re, !re.isEmpty { payload["re"] = re }
        return try await send("POST", "/v1/loom/letters", jsonObject: payload)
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
            let text = (parsed["error"] as? String) ?? (parsed["detail"] as? String) ?? (parsed["notice"] as? String) ?? "the server said \(http.statusCode)"
            throw Failure(unauthorized: http.statusCode == 401, text: text)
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
}
