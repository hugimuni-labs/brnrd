import AuthenticationServices
import SwiftUI

/// The app's colours, light and dark. Light follows the board (white, ink #171717, quiet #777).
extension Color {
    private static func pair(_ light: UInt32, _ dark: UInt32) -> Color {
        func rgb(_ v: UInt32) -> UIColor {
            UIColor(
                red: CGFloat((v >> 16) & 0xff) / 255,
                green: CGFloat((v >> 8) & 0xff) / 255,
                blue: CGFloat(v & 0xff) / 255,
                alpha: 1
            )
        }
        return Color(UIColor { $0.userInterfaceStyle == .dark ? rgb(dark) : rgb(light) })
    }
    static let void = pair(0xffffff, 0x0c0906)
    static let parchment = pair(0x171717, 0xf3e8d8)
    static let quiet = pair(0x777777, 0xa8a29e)
    static let amber = pair(0x8f5410, 0xf4c27a)
    static let card = pair(0xf5f2ed, 0x14100c)
    static let line = pair(0xe2ddd5, 0x3a322a)
}

struct RootView: View {
    @Bindable var model: AppModel
    @State private var demo = false
    @State private var demoFailed = false
    @Environment(\.scenePhase) private var scene
    @Environment(\.webAuthenticationSession) private var webAuthenticationSession

    var body: some View {
        ZStack {
            Color.void.ignoresSafeArea()
            #if DEBUG
            if let look = AppModel.look {
                switch look {
                case "settings": settingsSheet
                case "apple-first": pair
                case "apple-choice": AppleAccountChoice(model: model)
                case "apple-board": AppleComputerSetup(model: model)
                default: consent
                }
            } else {
                screens
            }
            #else
            screens
            #endif
        }
        .foregroundStyle(Color.parchment)
        .tint(Color.amber)
        .fullScreenCover(isPresented: $demo) {
            Group {
                if demoFailed {
                    VStack(spacing: 16) {
                        Text("Could not open the demo.")
                        Button("Try again") { demoFailed = false }
                        Button("Back to sign in") { demo = false }
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    DemoBoardWeb(exit: { demo = false }, fail: { demoFailed = true })
                }
            }
            .background(Color.void)
        }
        .onAppear { model.start() }
        .onChange(of: scene) { _, phase in
            guard phase == .active else { return }
            model.start()
            model.collectShares()
            Task {
                await model.checkKey()
                await model.prepareApple()
            }
        }
        .onOpenURL { _ in model.collectShares() }
        .onChange(of: model.pairing) { _, pairing in
            if pairing == nil { Task { await model.prepareApple() } }
        }
        .task(id: model.appleChallenge?.nonce) {
            guard model.appleChallenge != nil else { return }
            do { try await Task.sleep(for: .seconds(240)) } catch { return }
            await model.prepareApple()
        }
        .task(id: model.token) {
            if model.token == nil { await model.prepareApple() }
            else { await model.loadComputerStatus() }
        }
    }

    @ViewBuilder private var screens: some View {
        if model.token == nil {
            if model.appleChoice { AppleAccountChoice(model: model) } else { pair }
        } else if !model.agreed {
            consent
        } else {
            shell
        }
    }

    private var pair: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("brnrd").font(.title.weight(.semibold))
            Text(model.pairing ?? "The coding agent on your own computer, from your phone. Sign in with your brnrd.dev account.")
                .foregroundStyle(Color.quiet)
            if let code = model.pairCode {
                Text(code).font(.title3.monospaced()).foregroundStyle(Color.amber)
            }
            if let note = model.note {
                Text(note).foregroundStyle(Color.amber)
            }
            if model.pairing == nil {
                if AppleSignInControl.visible(for: model) {
                    AppleSignInControl(model: model)
                }
                Button(AppleSignInControl.visible(for: model) ? "Sign in with GitHub" : "Sign in") {
                    Task { await model.signIn(with: webAuthenticationSession) }
                }
                .buttonStyle(.borderedProminent)
                .foregroundStyle(Color.void)
                Button("See a demo") {
                    demoFailed = false
                    demo = true
                }
                .buttonStyle(.bordered)
            } else {
                Button("Cancel") { model.cancelPair() }
            }
            Spacer()
        }
        .padding(24)
    }

    /// Shown once, before the board and its write box exist.
    private var consent: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Where your messages go").font(.title2.weight(.semibold))
            Text("What you write or share here goes to brnrd.dev, then to your own computer.")
            Text("The agent on that computer sends it to the AI provider you set up there, such as Anthropic or OpenAI, under your own account with them.")
            Text("brnrd.dev itself calls no AI model. You can withdraw this later in Settings.")
                .foregroundStyle(Color.quiet)
            Link("Privacy policy", destination: API.host.appendingPathComponent("privacy"))
                .foregroundStyle(Color.amber)
            Button("I agree") { model.agree() }
                .buttonStyle(.borderedProminent)
                .foregroundStyle(Color.void)
            Button("Not now, sign out") { Task { await model.signOut() } }
            if model.appleLinked { AppleAccountDeletion(model: model) }
            Spacer()
        }
        .padding(24)
    }

    /// The board, whole: its places, its conversation and its write box are the web's. The app adds a way back only
    /// on a page opened from the board, which has none of its own.
    private var shell: some View {
        VStack(spacing: 0) {
            if model.offBoard, let board = model.board {
                HStack {
                    Button { board.web.goBack() } label: {
                        Label("Board", systemImage: "chevron.backward")
                    }
                    Spacer()
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
            }
            ZStack {
                if model.needsComputer {
                    AppleComputerSetup(model: model)
                } else if let board = model.board {
                    BoardWeb(host: board)
                    if model.boardFailed {
                        unreachable(board)
                    }
                }
            }
        }
        .sheet(isPresented: $model.settings) { settingsSheet }
        .sheet(item: $model.outside) { page in
            SafariSheet(url: page.url).ignoresSafeArea()
        }
    }

    private func unreachable(_ board: BoardHost) -> some View {
        VStack(spacing: 12) {
            Text("brnrd.dev did not answer, and this phone holds no board yet.")
                .foregroundStyle(Color.quiet)
                .multilineTextAlignment(.center)
            Button("Try again") { board.reload() }
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.void)
    }

    private var settingsSheet: some View {
        NavigationStack {
            Form {
                Section {
                    Toggle("Push alerts", isOn: Binding(
                        get: { model.alertsOn },
                        set: { enabled in Task { await model.setAlerts(enabled) } }
                    ))
                    .disabled(model.alertsChanging)
                } footer: {
                    Text("Apple delivers a generic alert when you have a question or work to review. brnrd sends Apple this device’s push token and the alert type and item ID. Apple Inc. is in the United States: no EU adequacy decision or standard contractual clauses cover this transfer, and by switching alerts on you agree to it.")
                }
                if model.alertsOn {
                    Section {
                        Toggle("Quiet hours", isOn: $model.quietOn)
                        Stepper("From \(model.quietStart):00", value: $model.quietStart, in: 0...23)
                        Stepper("Until \(model.quietEnd):00", value: $model.quietEnd, in: 0...23)
                    } footer: {
                        Text("While the app is open, no banner shows during quiet hours. A locked phone still shows them.")
                    }
                }
                if let push = model.pushNote {
                    Section { Text(push).font(.footnote) }
                }
                if !model.appleOnly {
                    Section {
                        Button("Account on brnrd.dev") {
                            model.settings = false
                            model.openOutside(API.host.appendingPathComponent("account"))
                        }
                    } footer: {
                        Text("Opens in Safari, where you are signed in.")
                    }
                }
                Section {
                    Button("Privacy policy") {
                        model.settings = false
                        model.openOutside(API.host.appendingPathComponent("privacy"))
                    }
                    Button("Withdraw AI consent") { Task { await model.withdraw() } }
                        .disabled(model.alertsChanging)
                    if model.appleLinked {
                        AppleAccountDeletion(model: model)
                    } else {
                        Button("Delete account", role: .destructive) {
                            model.settings = false
                            if let url = URL(string: "/account#delete-account", relativeTo: API.host) {
                                model.openOutside(url.absoluteURL)
                            }
                        }
                        .foregroundStyle(.red)
                    }
                }
                Section {
                    Button("Sign out", role: .destructive) {
                        model.settings = false
                        Task { await model.signOut() }
                    }
                    .foregroundStyle(.red)
                }
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") {
                        model.saveQuiet()
                        model.settings = false
                    }
                }
            }
        }
    }
}
