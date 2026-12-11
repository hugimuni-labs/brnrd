import PhotosUI
import SwiftUI

extension Color {
    static let void = Color(red: 12 / 255, green: 9 / 255, blue: 6 / 255)
    static let parchment = Color(red: 243 / 255, green: 232 / 255, blue: 216 / 255)
    static let quiet = Color(red: 168 / 255, green: 162 / 255, blue: 158 / 255)
    static let amber = Color(red: 244 / 255, green: 194 / 255, blue: 122 / 255)
    static let card = Color(red: 20 / 255, green: 16 / 255, blue: 12 / 255)
    static let line = Color(red: 58 / 255, green: 50 / 255, blue: 42 / 255)
}

struct RootView: View {
    @Bindable var model: AppModel
    @Environment(\.scenePhase) private var scene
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
            Text(model.pairing ?? "Sign in through the page you already use. The phone keeps its own key.")
                .foregroundStyle(Color.quiet)
            if let code = model.pairCode {
                Text(code).font(.title3.monospaced()).foregroundStyle(Color.amber)
            }
            if let note = model.note {
                Text(note).foregroundStyle(Color.amber)
            }
            if model.pairing == nil {
                Button("Sign in") { model.beginPair() }
                    .buttonStyle(.borderedProminent)
                    .tint(Color.amber)
                    .foregroundStyle(Color.void)
            } else {
                Button("Cancel") { model.cancelPair() }
            }
            Spacer()
        }
        .padding(24)
    }

    private var shell: some View {
        VStack(spacing: 0) {
            header
            if let machine = model.machine {
                Text(machine).font(.footnote).foregroundStyle(Color.amber).padding(.horizontal, 16).padding(.top, 8)
            }
            Group {
                if model.place == .chat {
                    ChatView(model: model)
                } else if model.usesWeb(model.place), let token = model.token {
                    BoardWeb(token: token, place: model.place, wish: model.boardWish)
                } else {
                    NativeBoard(model: model)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            composer
        }
        .sheet(isPresented: $settings) { quietSheet }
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

    private var header: some View {
        VStack(spacing: 8) {
            HStack {
                Text("brnrd").font(.headline)
                Spacer()
                Button("Quiet") { settings = true }.font(.subheadline).foregroundStyle(Color.quiet)
            }
            HStack(spacing: 6) {
                ForEach(Place.allCases, id: \.self) { place in
                    Button(place.title) {
                        if place == .chat {
                            model.reading = "inbox"
                            Task { await model.refresh() }
                        }
                        model.place = place
                    }
                        .font(.subheadline.weight(model.place == place ? .semibold : .regular))
                        .padding(.vertical, 6)
                        .padding(.horizontal, 10)
                        .background(model.place == place ? Color.card : Color.clear, in: Capsule())
                        .overlay(Capsule().stroke(Color.line, lineWidth: 1))
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if model.place == .chat, model.reading != "inbox" {
                Text(model.reading)
                    .font(.caption.monospaced())
                    .foregroundStyle(Color.quiet)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .padding(.horizontal, 16)
        .padding(.top, 8)
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let note = model.note {
                Text(note).font(.footnote).foregroundStyle(Color.amber)
            }
            if let wish = model.composeWish {
                HStack(spacing: 8) {
                    Text(wish).font(.caption.monospaced()).foregroundStyle(Color.amber)
                    Button {
                        model.composeExtra = [:]
                    } label: {
                        Image(systemName: "xmark")
                    }
                    .font(.caption)
                    .accessibilityLabel("Dismiss")
                }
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
                Button { files = true } label: { Image(systemName: "paperclip") }
                TextField("Message", text: $model.draft, axis: .vertical)
                    .textFieldStyle(.plain)
                    .lineLimit(1...6)
                    .padding(10)
                    .background(Color.card, in: RoundedRectangle(cornerRadius: 12))
                Button("Send") { Task { await model.send() } }
                    .disabled(model.sending || (model.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && model.attachments.isEmpty))
                    .fontWeight(.semibold)
                    .foregroundStyle(Color.amber)
            }
        }
        .padding(12)
        .background(Color.void)
    }

    private var quietSheet: some View {
        NavigationStack {
            Form {
                Toggle("Quiet hours", isOn: $model.quietOn)
                Stepper("From \(model.quietStart):00", value: $model.quietStart, in: 0...23)
                Stepper("Until \(model.quietEnd):00", value: $model.quietEnd, in: 0...23)
                Text("While the app is open, banners wait until quiet hours end. A locked phone still shows them: that needs the Apple account.")
                    .font(.footnote)
                    .foregroundStyle(Color.quiet)
                if let push = model.pushNote {
                    Text(push).font(.footnote)
                }
                Button("Sign out", role: .destructive) {
                    settings = false
                    Task { await model.signOut() }
                }
            }
            .scrollContentBackground(.hidden)
            .background(Color.void)
            .navigationTitle("Quiet")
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
        .preferredColorScheme(.dark)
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
