import AuthenticationServices
import Foundation
import Observation
import SwiftUI
import UIKit
import UserNotifications
import WebKit

@MainActor
@Observable
final class AppModel {
    static var shared: AppModel?

    var token: String?
    var note: String?
    var pushNote: String?
    var pairing: String?
    var pairCode: String?
    var quietOn = Quiet.on
    var quietStart = Quiet.start
    var quietEnd = Quiet.end
    /// The board asked for the app's settings (its first screen shows the button only inside the app).
    var settings = false
    /// The web view shows a page that is not the board (a Made page opened in place): the app shows a way back.
    var offBoard = false
    /// The board's first open found no network and nothing held.
    var boardFailed = false
    var outside: Outside?
    /// The person agreed that what they write goes on to an AI provider. Until then there is no board, so no write box.
    var agreed = UserDefaults.standard.bool(forKey: AppModel.agreedKey)
    static let agreedKey = "aiConsent"
    static let alertsOff = "Alerts could not be switched on. The board works without them."
    #if DEBUG
    /// CI's look at the screens behind sign-in (ios.yml, launch argument `-look consent` or `-look settings`).
    /// There is no key behind them, so nothing is read or sent.
    static let look = UserDefaults.standard.string(forKey: "look")
    #endif

    private(set) var board: BoardHost?
    private var poll: Task<Void, Never>?
    @ObservationIgnored private var deviceHex: String?

    init() {
        Self.shared = self
        token = Session.load()
        if token != nil { start() }
    }

    func start() {
        guard agreed else { return }
        if let token, board == nil { board = BoardHost(token: token, model: self) }
        if Alerts.on { askForNotifications() }
    }

    /// The key still opens the account. A revoked key (the account page, another device) signs the app out;
    /// no network leaves the held board as it is.
    func checkKey() async {
        guard let token else { return }
        do {
            try await API(token: token).check()
        } catch let failure as API.Failure where failure.unauthorized {
            signedOut()
        } catch {}
    }

    /// The Connect page in an in-app Safari sheet that shares his brnrd.dev sign-in. Approving the phone sends the
    /// sheet to `brnrd://paired`, which closes it; the poll then reads the key. Closing the sheet by hand asks once more.
    func signIn(with session: WebAuthenticationSession) async {
        poll?.cancel()
        note = nil
        do {
            let started = try await API(token: "").startPair(label: UIDevice.current.name)
            guard let url = URL(string: started.pairURL) else {
                throw API.Failure(unauthorized: false, text: "the server sent no sign-in page")
            }
            pairCode = started.pairCode
            pairing = "Approve this phone on brnrd.dev."
            let deadline = Clock.parse(started.expiresAt) ?? Date().addingTimeInterval(600)
            poll = Task { [weak self] in
                await self?.awaitKey(code: started.pairCode, secret: started.pollSecret, until: deadline)
            }
            do {
                _ = try await session.authenticate(
                    using: url, callbackURLScheme: "brnrd", preferredBrowserSession: .shared
                )
                await pollOnce(code: started.pairCode, secret: started.pollSecret)
            } catch {
                if await pollOnce(code: started.pairCode, secret: started.pollSecret) { return }
                if token == nil { cancelPair() }
            }
        } catch let failure as API.Failure {
            pairing = nil
            note = failure.text
        } catch {
            pairing = nil
            note = "Could not reach brnrd.dev."
        }
    }

    private func awaitKey(code: String, secret: String, until deadline: Date) async {
        while !Task.isCancelled, Date() < deadline, token == nil {
            if await pollOnce(code: code, secret: secret) { return }
            try? await Task.sleep(for: .seconds(2))
        }
        if !Task.isCancelled, token == nil {
            pairing = nil
            pairCode = nil
            note = "The sign-in page expired. Try again."
        }
    }

    @discardableResult
    private func pollOnce(code: String, secret: String) async -> Bool {
        if token != nil { return true }
        guard let answer = try? await API(token: "").poll(code: code, secret: secret),
              answer.status == "paired", let raw = answer.appToken
        else { return false }
        guard token == nil else { return true }
        Session.save(raw)
        token = raw
        pairing = nil
        pairCode = nil
        poll?.cancel()
        start()
        await registerIfKnown()
        return true
    }

    func cancelPair() {
        poll?.cancel()
        pairing = nil
        pairCode = nil
    }

    /// A link off the board. A web page on another host opens in Safari's sheet; a brnrd.dev page that needs his
    /// browser sign-in opens in Safari. Of the other schemes only mail and phone go to the system: letters carry
    /// links other people wrote, and a link must not open an arbitrary app.
    func openOutside(_ url: URL) {
        guard !BoardHost.isPricing(url) else { return }
        switch url.scheme?.lowercased() {
        case "https", "http":
            if url.host() == API.host.host() { UIApplication.shared.open(url) } else { outside = Outside(url: url) }
        case "mailto", "tel":
            UIApplication.shared.open(url)
        default:
            return
        }
    }

    /// An answer typed into the alert itself (Reply, Yes, No): it goes without opening the app.
    func reply(_ text: String, to letter: String?) async {
        let body = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let token, !body.isEmpty else { return }
        guard agreed else {
            pushNote = "The reply was not sent. Open brnrd and agree to where messages go first."
            return
        }
        do {
            _ = try await API(token: token).sendLetter(text: body, re: letter)
        } catch let failure as API.Failure where failure.unauthorized {
            signedOut()
        } catch {
            pushNote = "Could not send the reply from the alert."
        }
    }

    /// A tapped alert opens what it is about on the board: the work it delivered, or its letter.
    func act(on response: UNNotificationResponse) async {
        let info = response.notification.request.content.userInfo
        let letter = info["letter_id"] as? String
        let ref = info["ref"] as? String
        if response.actionIdentifier == "reply" {
            await reply((response as? UNTextInputNotificationResponse)?.userText ?? "", to: letter)
            return
        }
        if response.actionIdentifier == "yes" || response.actionIdentifier == "no" {
            await reply(response.actionIdentifier, to: letter)
            return
        }
        let delivered = response.notification.request.content.categoryIdentifier == "brnrd.open"
        guard let thing = (delivered ? ref : nil) ?? letter else { return }
        board?.show(thing: thing)
    }

    /// Files shared from another app wait in the app group until the app is open, then go to the board's write box.
    func collectShares() {
        guard let board, let folder = FileManager.default.containerURL(
            forSecurityApplicationGroupIdentifier: "group.fr.hugimuni.brnrd"
        )?.appendingPathComponent("inbox", isDirectory: true) else { return }
        let files = (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
        var taken: [(name: String, mime: String, data: Data)] = []
        for manifest in files where manifest.pathExtension == "json" {
            guard let raw = try? Data(contentsOf: manifest),
                  let row = try? JSONSerialization.jsonObject(with: raw) as? [String: String],
                  let name = row["name"], let file = row["file"],
                  let data = try? Data(contentsOf: folder.appendingPathComponent(file))
            else { continue }
            if !data.isEmpty { taken.append((name, sniffed(data, fallback: row["mime"] ?? ""), data)) }
            try? FileManager.default.removeItem(at: manifest)
            try? FileManager.default.removeItem(at: folder.appendingPathComponent(file))
        }
        board.hand(taken)
    }

    func agree() {
        agreed = true
        UserDefaults.standard.set(true, forKey: Self.agreedKey)
        start()
    }

    /// The board closes with the consent: nothing more is sent from this phone until it is given again.
    func withdraw() {
        agreed = false
        UserDefaults.standard.removeObject(forKey: Self.agreedKey)
        board = nil
        offBoard = false
        boardFailed = false
        settings = false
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
        guard Alerts.on else { return }
        deviceHex = hex
        await registerIfKnown()
    }

    private func registerIfKnown() async {
        guard let token, let deviceHex else { return }
        do { try await API(token: token).registerDevice(hex: deviceHex) }
        catch { pushNote = Self.alertsOff }
    }

    private func askForNotifications() {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { ok, _ in
            guard ok else { return }
            DispatchQueue.main.async { UIApplication.shared.registerForRemoteNotifications() }
        }
    }

    /// Everything the session held goes: the key, and the board's page, parts, cookie and worker.
    private func signedOut() {
        poll?.cancel()
        Session.clear()
        agreed = false
        UserDefaults.standard.removeObject(forKey: Self.agreedKey)
        token = nil
        pairing = nil
        board = nil
        offBoard = false
        boardFailed = false
        settings = false
        let store = WKWebsiteDataStore.default()
        store.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast) {}
    }

    private func sniffed(_ data: Data, fallback: String) -> String {
        if data.starts(with: [0x89, 0x50, 0x4e, 0x47]) { return "image/png" }
        if data.starts(with: [0xff, 0xd8]) { return "image/jpeg" }
        if data.starts(with: [0x47, 0x49, 0x46]) { return "image/gif" }
        return fallback.isEmpty ? "application/octet-stream" : fallback
    }
}
