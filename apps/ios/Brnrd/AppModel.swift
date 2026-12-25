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
    var appleChallenge: API.AppleChallenge?
    private var appleSheetOpen = false
    private var applePreparing = false
    private var appleLinkProof: String?
    var appleChoice = false
    private var appleTermsVersion: String?
    var appleLink: API.LinkStatus?
    var appleBusy = false
    var appleOnly = false
    var appleLinked = false
    var needsComputer = false
    var computerCode = ""
    var computerNote: String?
    var accountNote: String?

    var alertsOn = Alerts.on
    private(set) var alertsChanging = false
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
    static let alertsOff = "Alerts could not be switched on."
    #if DEBUG
    /// CI's look at the screens behind sign-in (ios.yml, launch argument `-look consent` or `-look settings`).
    /// There is no key behind them, so nothing is read or sent.
    static let look = UserDefaults.standard.string(forKey: "look")
    /// CI's tap test (TapTest, launch argument `-held-session`): opens as a phone that is already signed in does,
    /// with a key that opens nothing.
    static let held = ProcessInfo.processInfo.arguments.contains("-held-session")
    #endif

    private(set) var board: BoardHost?
    private var poll: Task<Void, Never>?
    @ObservationIgnored private var registration: Task<Void, Error>?

    init() {
        Self.shared = self
        token = Session.load()
        #if DEBUG
        if Self.held {
            token = "held-session"
            agreed = true
        }
        #endif
    }

    /// Makes the board for a signed-in phone. Never from `init`: SwiftUI makes the model before UIKit has launched,
    /// and a web view made that early closes the app at the first tap (NSAssertion in UIGestureGraphEdge, TestFlight
    /// 2026-12-23). RootView calls it once it is on screen.
    func start() {
        guard agreed else { return }
        if let token, board == nil { board = BoardHost(token: token, model: self) }
        if Alerts.on, token != nil {
            Task {
                let authorization = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
                guard Alerts.on, agreed, token != nil else { return }
                if authorization == .authorized {
                    UIApplication.shared.registerForRemoteNotifications()
                } else {
                    await setAlerts(false)
                }
            }
        }
    }

    /// The key still opens the account. A revoked key (the account page, another device) signs the app out;
    /// no network leaves the held board as it is.
    func checkKey() async {
        guard let token else { return }
        #if DEBUG
        if Self.held { return }
        #endif
        do {
            try await API(token: token).check()
        } catch let failure as API.Failure where failure.unauthorized {
            signedOut()
        } catch {}
    }

    /// The Connect page in an in-app Safari sheet that shares his brnrd.dev sign-in. Approving the phone sends the
    /// sheet to `brnrd://paired`, which closes it; the poll then reads the key. Closing the sheet by hand asks once more.
    func signIn(with session: WebAuthenticationSession) async {
        guard !appleBusy else { return }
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

    func prepareApple() async {
        #if APPLE_SIGN_IN
        guard canRefreshApple, !applePreparing else { return }
        applePreparing = true
        defer { applePreparing = false }
        let api = API(token: "")
        let challenge = (try? await api.appleAvailable()) == true ? try? await api.appleBegin() : nil
        guard canRefreshApple else { return }
        appleChallenge = challenge
        #endif
    }

    private var canRefreshApple: Bool {
        token == nil && pairing == nil && !appleChoice && !appleBusy && !appleSheetOpen
    }

    func requestApple(_ request: ASAuthorizationAppleIDRequest) {
        appleSheetOpen = true
        request.nonce = appleChallenge?.nonce
    }

    func receiveApple(_ result: Result<ASAuthorization, Error>) async {
        appleSheetOpen = false
        guard let challenge = appleChallenge, !appleBusy else { return }
        appleBusy = true
        note = nil
        do {
            let authorization = try result.get()
            guard let credential = authorization.credential as? ASAuthorizationAppleIDCredential,
                  let tokenData = credential.identityToken,
                  let codeData = credential.authorizationCode,
                  let identityToken = String(data: tokenData, encoding: .utf8),
                  let code = String(data: codeData, encoding: .utf8) else {
                throw API.Failure(unauthorized: false, text: "Apple did not return a sign-in credential.")
            }
            let answer = try await API(token: "").appleVerify(secret: challenge.secret, identityToken: identityToken, code: code)
            if let raw = answer.appToken { await installAppleSession(raw) }
            else if let termsVersion = answer.termsVersion {
                appleTermsVersion = termsVersion
                appleChoice = true
            } else {
                note = "Apple sign-in could not finish. Try again."
            }
        } catch {
            if (error as? ASAuthorizationError)?.code != .canceled {
                note = (error as? API.Failure)?.text ?? "Apple sign-in could not finish. Try again."
            }
        }
        appleBusy = false
        if !appleChoice, token == nil { await prepareApple() }
    }

    func linkApple(with session: WebAuthenticationSession) async {
        guard let challenge = appleChallenge, !appleBusy else { return }
        appleBusy = true
        defer { appleBusy = false }
        let api = API(token: "")
        note = nil
        appleLink = nil
        appleLinkProof = nil
        do {
            let link = try await api.appleLink(secret: challenge.secret)
            guard let url = URL(string: link.url, relativeTo: API.host) else {
                throw API.Failure(unauthorized: false, text: "The server sent no GitHub sign-in page.")
            }
            let callback = try await session.authenticate(using: url.absoluteURL, callbackURLScheme: "brnrd",
                                                          preferredBrowserSession: .shared)
            guard callback.host == "apple-link", callback.path == "/ready",
                  let proof = URLComponents(url: callback, resolvingAgainstBaseURL: false)?
                      .queryItems?.first(where: { $0.name == "proof" })?.value else {
                note = "Sign in with the GitHub account you already use on brnrd."
                return
            }
            let status = try await api.appleLinkStatus(secret: challenge.secret, proof: proof)
            if status.ready, status.accountID != nil, status.githubLogin != nil {
                appleLink = status
                appleLinkProof = proof
            } else {
                note = "GitHub linking did not finish. Try again."
            }
        } catch {
            note = (error as? API.Failure)?.text ?? "GitHub linking did not finish."
        }
    }

    func cancelAppleChoice() {
        appleChoice = false
        appleLink = nil
        appleLinkProof = nil
        appleChallenge = nil
        appleTermsVersion = nil
        note = nil
        Task { await prepareApple() }
    }

    func finishApple(accountID: String?) async {
        guard let challenge = appleChallenge, let termsVersion = appleTermsVersion, !appleBusy else { return }
        appleBusy = true
        defer { appleBusy = false }
        do {
            let answer = try await API(token: "").appleFinish(secret: challenge.secret, accountID: accountID,
                                                              proof: appleLinkProof, termsVersion: termsVersion)
            if let raw = answer.appToken { await installAppleSession(raw) }
            else { note = "GitHub linking did not finish. Try again." }
        } catch {
            note = (error as? API.Failure)?.text ?? "Apple sign-in could not finish."
        }
    }

    private func installAppleSession(_ raw: String) async {
        Session.save(raw)
        token = raw
        appleChoice = false
        appleTermsVersion = nil
        appleChallenge = nil
        appleLink = nil
        appleLinkProof = nil
        note = nil
        await loadComputerStatus()
        start()

    }

    func loadComputerStatus() async {
        guard let token, let status = try? await API(token: token).computerStatus() else { return }
        appleOnly = status.appleOnly
        appleLinked = status.appleLinked
        needsComputer = status.appleOnly && !status.connected
    }

    func connectComputer() async {
        guard let token else { return }
        computerNote = nil
        do {
            try await API(token: token).connectComputer(code: computerCode)
            computerCode = ""
            needsComputer = false
            board?.reload()
        } catch {
            computerNote = (error as? API.Failure)?.text ?? "Could not connect the computer."
        }
    }

    func deleteAccount() async {
        guard let token else { return }
        accountNote = nil
        do {
            try await API(token: token).deleteAccount()
            signedOut()
        } catch {
            accountNote = (error as? API.Failure)?.text ?? "Could not delete the account."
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
        guard Alerts.on, agreed else { return }
        let info = response.notification.request.content.userInfo
        if let kind = info["kind"] as? String, let ref = info["ref"] as? String {
            start()
            board?.showAlert(kind: kind, ref: ref)
            return
        }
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
        start()
        board?.show(thing: thing)
    }

    /// Files shared from another app wait in the app group until the app is open, then go to the board's write box.
    func collectShares() {
        guard let board, let folder = FileManager.default.containerURL(
            forSecurityApplicationGroupIdentifier: "group.fr.hugimuni"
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
    func withdraw() async {
        await setAlerts(false)
        guard !alertsOn, !alertsChanging else { return }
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
        guard !alertsChanging else { return }
        alertsChanging = true
        defer { alertsChanging = false }
        if let token {
            do {
                try await API(token: token).signOut()
            } catch let failure as API.Failure where failure.unauthorized {
                // Already signed out on the server.
            } catch {
                settings = true
                pushNote = "Sign-out could not reach brnrd. Try again."
                return
            }
        }
        signedOut()
    }

    func registered(_ hex: String) async {
        guard Alerts.on, agreed, let token, registration == nil else { return }
        let upload = Task { try await API(token: token).registerDevice(hex: hex) }
        registration = upload
        defer { registration = nil }
        do { try await upload.value }
        catch { pushNote = Self.alertsOff }
    }

    private func requestAlertPermission() async -> Bool {
        #if DEBUG
        if Self.held && ProcessInfo.processInfo.arguments.contains("-deny-alert-permission") {
            return false
        }
        #endif
        return (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])) == true
    }

    func setAlerts(_ enabled: Bool) async {
        guard !alertsChanging, let token else { return }
        alertsChanging = true
        defer { alertsChanging = false }
        pushNote = nil
        if enabled {
            guard agreed,
                  await requestAlertPermission(),
                  self.token == token, agreed else {
                pushNote = Self.alertsOff
                return
            }
            Alerts.on = true
            alertsOn = true
            UIApplication.shared.registerForRemoteNotifications()
        } else {
            guard Alerts.on else { return }
            Alerts.on = false
            UIApplication.shared.unregisterForRemoteNotifications()
            _ = await registration?.result
            do {
                try await API(token: token).unregisterDevice()
                alertsOn = false
                UNUserNotificationCenter.current().removeAllDeliveredNotifications()
            } catch let failure as API.Failure where failure.unauthorized {
                signedOut()
            } catch {
                // Keep the switch on so the user can retry removing the remote registration.
                Alerts.on = true
                pushNote = "Alerts could not be switched off. Try again."
            }
        }
    }

    /// Everything the session held goes: the key, and the board's page, parts, cookie and worker.
    private func signedOut() {
        poll?.cancel()
        Session.clear()
        Alerts.on = false
        alertsOn = false
        UIApplication.shared.unregisterForRemoteNotifications()
        UNUserNotificationCenter.current().removeAllDeliveredNotifications()
        agreed = false
        UserDefaults.standard.removeObject(forKey: Self.agreedKey)
        token = nil
        appleOnly = false
        appleLinked = false
        needsComputer = false
        accountNote = nil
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
