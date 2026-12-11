import Foundation
import Observation
import UIKit
import UserNotifications

enum Place: String, CaseIterable {
    case chat, yours, work, made
    var title: String {
        switch self {
        case .chat: "Chat"
        case .yours: "Yours"
        case .work: "Work"
        case .made: "Made"
        }
    }
}

struct Attachment: Identifiable, Equatable {
    var id = UUID()
    var name: String
    var mime: String
    var data: Data
}

@MainActor
@Observable
final class AppModel {
    static var shared: AppModel?

    var token: String?
    var place: Place = .chat
    var letters: [API.Letter] = []
    var pending: [API.Letter] = []
    var draft = ""
    var attachments: [Attachment] = []
    var sending = false
    var note: String?
    var stale: String?
    var machine: String?
    var focus: String?
    var boardWish: String?
    var pushNote: String?
    var pairing: String?
    var pairCode: String?
    var quietOn = Quiet.on
    var quietStart = Quiet.start
    var quietEnd = Quiet.end
    var reading = "inbox"
    var boards: [Place: API.LoomView] = [:]
    var boardFailed: Set<Place> = []
    var hidden: Set<String> = []
    var composeExtra: [String: API.JSONValue] = [:]

    private var events: Task<Void, Never>?
    private var poll: Task<Void, Never>?
    private var seenAt: Date?
    @ObservationIgnored private var deviceHex: String?

    init() {
        Self.shared = self
        token = Session.load()
        if token != nil { start() }
    }

    var shown: [API.Letter] {
        letters + pending.filter { held in
            !letters.contains { $0.id == held.id || $0.id.hasSuffix(":" + held.id) }
        }
    }

    func start() {
        events?.cancel()
        let current = token
        events = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                guard let self, let current else { return }
                do {
                    try await API(token: current).events { [weak self] in
                        Task { await self?.refresh() }
                    }
                } catch let failure as API.Failure where failure.unauthorized {
                    self.signedOut()
                    return
                } catch {
                    if Task.isCancelled { return }
                    try? await Task.sleep(for: .seconds(3))
                }
            }
        }
        Task { await refresh() }
        askForNotifications()
    }

    func refresh() async {
        guard let token else { return }
        do {
            let part = try await API(token: token).thread(reading)
            letters = part.letters
            pending.removeAll { held in
                part.letters.contains { $0.id == held.id || $0.id.hasSuffix(":" + held.id) }
            }
            seenAt = Date()
            stale = nil
            if place != .chat { await loadBoard(place) }
        } catch let failure as API.Failure where failure.unauthorized {
            signedOut()
        } catch {
            if letters.isEmpty, pending.isEmpty {
                stale = "Could not load the chat."
            } else if let seenAt {
                stale = "Showing the last letters, from \(Clock.short(iso(seenAt))). Could not refresh."
            }
        }
    }

    func beginPair() {
        poll?.cancel()
        note = nil
        poll = Task { [weak self] in
            guard let self else { return }
            do {
                let started = try await API(token: "").startPair(label: UIDevice.current.name)
                pairCode = started.pairCode
                pairing = "Approve this phone on the page that opened, then come back."
                if let url = URL(string: started.pairURL) {
                    await UIApplication.shared.open(url)
                }
                let deadline = Clock.parse(started.expiresAt) ?? Date().addingTimeInterval(600)
                while !Task.isCancelled, Date() < deadline {
                    try await Task.sleep(for: .seconds(2.5))
                    let answer = try await API(token: "").poll(code: started.pairCode, secret: started.pollSecret)
                    if answer.status == "paired", let raw = answer.appToken {
                        Session.save(raw)
                        token = raw
                        pairing = nil
                        pairCode = nil
                        start()
                        await registerIfKnown()
                        return
                    }
                }
                pairing = nil
                note = "The sign-in page expired. Try again."
            } catch let failure as API.Failure {
                pairing = nil
                note = failure.text
            } catch {
                if Task.isCancelled { return }
                pairing = nil
                note = "Could not reach brnrd.dev."
            }
        }
    }

    /// The view for one tab. A failure with nothing already drawn leaves the website in place.
    func loadBoard(_ place: Place, markSeen: Bool = false) async {
        guard let token, place != .chat else { return }
        do {
            let screen = try await API(token: token).loomView(place.rawValue)
            guard screen.v == 1, screen.view == place.rawValue else {
                markFailed(place)
                return
            }
            let previous = boards[place]
            var next = boards
            next[place] = screen
            boards = next
            if previous != screen { hidden = [] }
            var failed = boardFailed
            failed.remove(place)
            boardFailed = failed
            if markSeen { try? await API(token: token).seen(place.rawValue) }
        } catch let failure as API.Failure where failure.unauthorized {
            signedOut()
        } catch is CancellationError {
            return
        } catch let url as URLError where url.code == .cancelled {
            return
        } catch {
            if boards[place] == nil { markFailed(place) }
        }
    }

    func openThread(_ id: String) async {
        reading = id
        place = .chat
        await refresh()
    }

    func beginCompose(_ fields: [String: API.JSONValue]) {
        var extra = fields
        if let text = extra.removeValue(forKey: "draft")?.string {
            draft = text
        }
        composeExtra = extra
    }

    var composeWish: String? { composeExtra["wish"]?.string }

    func perform(_ action: API.LoomAction, on row: API.LoomRow) async {
        guard let token, let path = action.post else { return }
        do {
            try await API(token: token).post(path: path, json: action.body ?? [:])
            if action.hides == true {
                var next = hidden
                next.insert(row.key)
                hidden = next
            }
            note = nil
        } catch let failure as API.Failure where failure.unauthorized {
            signedOut()
        } catch let failure as API.Failure {
            note = failure.text
        } catch {
            note = "Could not send."
        }
    }

    func usesWeb(_ place: Place) -> Bool {
        place != .chat && boardFailed.contains(place)
    }

    private func markFailed(_ place: Place) {
        var next = boardFailed
        next.insert(place)
        boardFailed = next
    }

    func cancelPair() {
        poll?.cancel()
        pairing = nil
        pairCode = nil
    }

    func send() async {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let token, !sending, !text.isEmpty || !attachments.isEmpty else { return }
        if attachments.count > 10 {
            note = "A letter carries at most 10 files."
            return
        }
        if let huge = attachments.first(where: { $0.data.count > 10 * 1024 * 1024 }) {
            note = "\(huge.name) is over 10 MB."
            return
        }
        sending = true
        defer { sending = false }
        do {
            let api = API(token: token)
            var files: [String] = []
            for item in attachments {
                files.append(try await api.upload(name: item.name, mime: item.mime, data: item.data))
            }
            let sent = try await api.sendLetter(text: text, re: nil, files: files, extra: composeExtra)
            draft = ""
            attachments = []
            composeExtra = [:]
            note = nil
            pending.append(API.Letter(
                id: sent.id, at: iso(Date()), from: "person", body: text.isEmpty ? nil : text,
                person: true, re: nil, blobs: nil, page: nil
            ))
            machine = stuck(sent.machine)
            await refresh()
        } catch let failure as API.Failure where failure.unauthorized {
            signedOut()
        } catch let failure as API.Failure {
            note = failure.text
        } catch {
            note = "Could not send."
        }
    }

    func reply(_ text: String, to letter: String?) async {
        let body = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let token, !body.isEmpty else { return }
        do {
            _ = try await API(token: token).sendLetter(text: body, re: letter, files: [])
            await refresh()
        } catch let failure as API.Failure where failure.unauthorized {
            signedOut()
        } catch {
            note = "Could not send the reply."
        }
    }

    func act(on response: UNNotificationResponse) async {
        let info = response.notification.request.content.userInfo
        let letter = info["letter_id"] as? String
        let ref = info["ref"] as? String
        if response.actionIdentifier == "reply" {
            await reply((response as? UNTextInputNotificationResponse)?.userText ?? "", to: letter)
        } else if response.actionIdentifier == "yes" || response.actionIdentifier == "no" {
            await reply(response.actionIdentifier, to: letter)
        }
        let alert = response.notification.request.content.body
        let category = response.notification.request.content.categoryIdentifier
        if category == "brnrd.open", alert == "Work is ready", let ref {
            place = .work
            boardWish = ref
        } else {
            place = .chat
            focus = letter
            if let token, let letter, let found = try? await API(token: token).letter(letter) {
                if !letters.contains(where: { $0.id == found.id }) {
                    letters.append(found)
                }
                focus = found.id
            }
        }
    }

    func attach(name: String, mime: String, data: Data) {
        guard !data.isEmpty else { return }
        var copy = attachments
        copy.append(Attachment(name: name, mime: sniffed(data, fallback: mime), data: data))
        attachments = copy
    }

    func collectShares() {
        guard let folder = FileManager.default.containerURL(
            forSecurityApplicationGroupIdentifier: "group.dev.brnrd.ios"
        )?.appendingPathComponent("inbox", isDirectory: true) else { return }
        let files = (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
        for manifest in files where manifest.pathExtension == "json" {
            guard let raw = try? Data(contentsOf: manifest),
                  let row = try? JSONSerialization.jsonObject(with: raw) as? [String: String],
                  let name = row["name"], let file = row["file"],
                  let data = try? Data(contentsOf: folder.appendingPathComponent(file))
            else { continue }
            attach(name: name, mime: row["mime"] ?? "", data: data)
            try? FileManager.default.removeItem(at: manifest)
            try? FileManager.default.removeItem(at: folder.appendingPathComponent(file))
        }
        if !attachments.isEmpty { place = .chat }
    }

    func saveQuiet() {
        Quiet.on = quietOn
        Quiet.start = quietStart
        Quiet.end = quietEnd
    }

    func signOut() async {
        if let token { try? await API(token: token).signOut() }
        signedOut()
    }

    func registered(_ hex: String) async {
        deviceHex = hex
        await registerIfKnown()
    }

    private func registerIfKnown() async {
        guard let token, let deviceHex else { return }
        do { try await API(token: token).registerDevice(hex: deviceHex) }
        catch { pushNote = "Notifications are not signed on this build yet." }
    }

    private func askForNotifications() {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { ok, _ in
            guard ok else { return }
            DispatchQueue.main.async { UIApplication.shared.registerForRemoteNotifications() }
        }
    }

    private func signedOut() {
        events?.cancel()
        poll?.cancel()
        Session.clear()
        token = nil
        letters = []
        pending = []
        draft = ""
        attachments = []
        stale = nil
        machine = nil
        pairing = nil
        reading = "inbox"
        boards = [:]
        boardFailed = []
        hidden = []
        composeExtra = [:]
    }

    private func stuck(_ machine: API.Machine?) -> String? {
        guard let machine, !machine.online else { return nil }
        if let raw = machine.lastSeenAt, let seen = Clock.parse(raw), Date().timeIntervalSince(seen) < 60 {
            return "Your computer is not taking messages right now."
        }
        return "Your computer looks stuck. This message is waiting."
    }

    private func iso(_ date: Date) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.string(from: date)
    }

    private func sniffed(_ data: Data, fallback: String) -> String {
        if data.starts(with: [0x89, 0x50, 0x4e, 0x47]) { return "image/png" }
        if data.starts(with: [0xff, 0xd8]) { return "image/jpeg" }
        if data.starts(with: [0x47, 0x49, 0x46]) { return "image/gif" }
        return fallback.isEmpty ? "application/octet-stream" : fallback
    }
}
