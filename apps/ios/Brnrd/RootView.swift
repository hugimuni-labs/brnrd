import AuthenticationServices
import PhotosUI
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
    @Environment(\.scenePhase) private var scene
    @Environment(\.webAuthenticationSession) private var webAuthenticationSession
    @State private var photos = false
    @State private var files = false
    @State private var settings = false
    @State private var picked: [PhotosPickerItem] = []

    var body: some View {
        ZStack {
            Color.void.ignoresSafeArea()
            if model.token == nil {
                pair
            } else {
                shell
            }
        }
        .foregroundStyle(Color.parchment)
        .tint(Color.amber)
        .onChange(of: scene) { _, phase in
            guard phase == .active else { return }
            model.collectShares()
            Task { await model.refresh() }
        }
        .onOpenURL { _ in model.collectShares() }
    }

    private var pair: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("brnrd").font(.title.weight(.semibold))
            Text(model.pairing ?? "Sign in with the brnrd.dev account you already use. The phone keeps its own key.")
                .foregroundStyle(Color.quiet)
            if let code = model.pairCode {
                Text(code).font(.title3.monospaced()).foregroundStyle(Color.amber)
            }
            if let note = model.note {
                Text(note).foregroundStyle(Color.amber)
            }
            if model.pairing == nil {
                Button("Sign in") {
                    Task { await model.signIn(with: webAuthenticationSession) }
                }
                .buttonStyle(.borderedProminent)
                .foregroundStyle(Color.void)
            } else {
                Button("Cancel") { model.cancelPair() }
            }
            Spacer()
        }
        .padding(24)
    }

    /// The board stays mounted under Chat, so switching back finds it where it was.
    private var shell: some View {
        VStack(spacing: 0) {
            bar
            ZStack {
                if let board = model.board {
                    BoardWeb(host: board)
                        .opacity(model.place == .chat ? 0 : 1)
                        .allowsHitTesting(model.place != .chat)
                        .accessibilityHidden(model.place == .chat)
                    if model.boardFailed, model.place != .chat {
                        unreachable(board)
                    }
                }
                if model.place == .chat {
                    chat
                }
            }
        }
        .onChange(of: model.place) { _, place in
            model.board?.show(place)
            if place == .chat { Task { await model.refresh() } }
        }
        .sheet(isPresented: $settings) { settingsSheet }
        .sheet(item: $model.outside) { page in
            SafariSheet(url: page.url).ignoresSafeArea()
        }
        .photosPicker(isPresented: $photos, selection: $picked, matching: .images)
        .onChange(of: picked) { _, items in
            guard !items.isEmpty else { return }
            picked = []
            Task { await attach(items) }
        }
        .fileImporter(isPresented: $files, allowedContentTypes: [.item], allowsMultipleSelection: true) { result in
            guard case .success(let urls) = result else { return }
            for url in urls {
                let scoped = url.startAccessingSecurityScopedResource()
                defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                guard let data = try? Data(contentsOf: url) else { continue }
                model.attach(name: url.lastPathComponent, mime: "", data: data)
            }
        }
    }

    private var bar: some View {
        HStack(spacing: 12) {
            if model.place != .chat, model.boardBack {
                Button { model.board?.web.goBack() } label: {
                    Image(systemName: "chevron.backward")
                }
                .accessibilityLabel("Back")
            }
            Picker("Place", selection: $model.place) {
                ForEach(Place.allCases, id: \.self) { place in
                    Text(place.title).tag(place)
                }
            }
            .pickerStyle(.segmented)
            Button { settings = true } label: {
                Image(systemName: "gearshape")
            }
            .accessibilityLabel("Settings")
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
    }

    private var chat: some View {
        VStack(spacing: 0) {
            if let machine = model.machine {
                Text(machine)
                    .font(.footnote)
                    .foregroundStyle(Color.amber)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 16)
                    .padding(.top, 8)
            }
            ChatView(model: model)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            composer
        }
        .background(Color.void)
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

    private var composer: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let note = model.note {
                Text(note).font(.footnote).foregroundStyle(Color.amber)
            }
            if !model.attachments.isEmpty {
                ScrollView(.horizontal) {
                    HStack {
                        ForEach(model.attachments) { item in
                            HStack(spacing: 4) {
                                Text(item.name).font(.caption).lineLimit(1)
                                Button {
                                    model.attachments.removeAll { $0.id == item.id }
                                } label: {
                                    Image(systemName: "xmark")
                                }
                                .font(.caption)
                                .accessibilityLabel("Remove \(item.name)")
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(Color.card, in: Capsule())
                        }
                    }
                }
            }
            HStack(alignment: .bottom, spacing: 8) {
                Button { photos = true } label: { Image(systemName: "photo") }
                    .accessibilityLabel("Attach a picture")
                Button { files = true } label: { Image(systemName: "paperclip") }
                    .accessibilityLabel("Attach a file")
                TextField("Message", text: $model.draft, axis: .vertical)
                    .textFieldStyle(.plain)
                    .lineLimit(1...6)
                    .padding(10)
                    .background(Color.card, in: RoundedRectangle(cornerRadius: 12))
                Button("Send") { Task { await model.send() } }
                    .disabled(model.sending || (model.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && model.attachments.isEmpty))
                    .fontWeight(.semibold)
            }
        }
        .padding(12)
        .background(Color.void)
    }

    private var settingsSheet: some View {
        NavigationStack {
            Form {
                Section {
                    Toggle("Quiet hours", isOn: $model.quietOn)
                    Stepper("From \(model.quietStart):00", value: $model.quietStart, in: 0...23)
                    Stepper("Until \(model.quietEnd):00", value: $model.quietEnd, in: 0...23)
                } footer: {
                    Text("While the app is open, banners wait until quiet hours end. A locked phone still shows them: that needs the Apple account.")
                }
                if let push = model.pushNote {
                    Section { Text(push).font(.footnote) }
                }
                Section {
                    Button("Account on brnrd.dev") {
                        settings = false
                        model.openOutside(API.host.appendingPathComponent("account"))
                    }
                } footer: {
                    Text("Opens in Safari, where you are signed in.")
                }
                Section {
                    Button("Sign out", role: .destructive) {
                        settings = false
                        Task { await model.signOut() }
                    }
                }
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") {
                        model.saveQuiet()
                        settings = false
                    }
                }
            }
        }
    }

    private func attach(_ items: [PhotosPickerItem]) async {
        for item in items {
            guard let data = try? await item.loadTransferable(type: Data.self) else { continue }
            let stamp = isoStamp()
            model.attach(name: "screenshot-\(stamp).jpg", mime: "image/jpeg", data: data)
        }
    }

    private func isoStamp() -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.string(from: Date()).replacingOccurrences(of: ":", with: "-")
    }
}
