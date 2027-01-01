import AuthenticationServices
import VisionKit
import SwiftUI

struct AppleSignInControl: View {
    @Bindable var model: AppModel
    @Environment(\.colorScheme) private var colorScheme

    static func visible(for model: AppModel) -> Bool {
        #if DEBUG
        if AppModel.look == "apple-first" { return true }
        #endif
        return model.appleChallenge != nil
    }

    var body: some View {
        SignInWithAppleButton(.signIn) { request in
            model.requestApple(request)
        } onCompletion: { result in
            Task { await model.receiveApple(result) }
        }
        .signInWithAppleButtonStyle(colorScheme == .dark ? .white : .black)
        .frame(height: 48)
        .disabled(model.appleBusy)
    }
}

struct AppleAccountChoice: View {
    @Bindable var model: AppModel
    @Environment(\.webAuthenticationSession) private var webAuthenticationSession

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Continue with Apple").font(.title2.weight(.semibold))
            Text("Starting new creates an empty account without your existing computers or work.")
                .foregroundStyle(Color.quiet)
            if let link = model.appleLink, let login = link.githubLogin, let accountID = link.accountID {
                Button("Link to @\(login)") { Task { await model.finishApple(accountID: accountID) } }
                    .buttonStyle(.borderedProminent)
                    .foregroundStyle(Color.void)
            } else {
                Button("Link my GitHub account") {
                    Task { await model.linkApple(with: webAuthenticationSession) }
                }
                .buttonStyle(.borderedProminent)
                .foregroundStyle(Color.void)
            }
            Button("Start new") { Task { await model.finishApple(accountID: nil) } }
            HStack(spacing: 0) {
                Text("By continuing, you agree to the ")
                Link("Terms of Service", destination: API.host.appendingPathComponent("terms"))
                Text(".")
            }
            .font(.footnote)
            .foregroundStyle(Color.quiet)
            if let note = model.note { Text(note).foregroundStyle(Color.amber) }
            Button("Back to sign in") { model.cancelAppleChoice() }
            Spacer()
        }
        .padding(24)
        .disabled(model.appleBusy)
    }
}

struct AppleComputerSetup: View {
    @Bindable var model: AppModel
    @State private var scanning = false
    @State private var connecting = false
    @State private var manual = false
    private let link = URL(string: "https://brnrd.dev/mac")!

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                HStack {
                    Text("brnrd").font(.title.weight(.semibold))
                    Spacer()
                    Button { model.settings = true } label: { Image(systemName: "gearshape") }
                        .accessibilityLabel("Settings")
                }
                Image(systemName: "laptopcomputer.and.iphone").font(.system(size: 46))
                    .foregroundStyle(Color.amber).padding(.top, 18)
                Text("Set up your Mac").font(.largeTitle.bold())
                Text("Waiting for your computer to connect.").font(.headline)
                Text("You’re signed in. Your Mac runs brnrd and sends replies. Share this link with your Mac, then open brnrd there.")
                    .foregroundStyle(Color.quiet)
                ShareLink(item: link) {
                    Label("Share brnrd.dev/mac", systemImage: "square.and.arrow.up")
                }.buttonStyle(.bordered)
                Divider()
                Text("Back on your iPhone").font(.headline)
                Text("Only connect a computer you control. Scan the square on your Mac, check the code, then confirm.")
                if DataScannerViewController.isSupported && DataScannerViewController.isAvailable {
                    Button { scanning = true } label: {
                        Label("Scan Mac code", systemImage: "qrcode.viewfinder")
                    }.buttonStyle(.borderedProminent).foregroundStyle(Color.void)
                }
                if manual || !model.computerCode.isEmpty {
                    TextField("BR-XXXXXXXX", text: $model.computerCode)
                        .textInputAutocapitalization(.characters)
                        .autocorrectionDisabled().textFieldStyle(.roundedBorder)
                    Button(connecting ? "Connecting…" : "Connect computer") {
                        connecting = true
                        Task { await model.connectComputer(); connecting = false }
                    }
                    .buttonStyle(.borderedProminent).foregroundStyle(Color.void)
                    .disabled(connecting || model.computerCode.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                } else {
                    Button("Enter a code from Mac or Linux") { manual = true }
                }
                if let note = model.computerNote { Text(note).foregroundStyle(Color.amber) }
                if !connecting {
                    Button("Check connection") {
                        Task {
                            await model.loadComputerStatus()
                            if !model.needsComputer { model.board?.reload() }
                            else { model.computerNote = "No connected computer found yet." }
                        }
                    }
                }
            }
            .frame(maxWidth: 480, alignment: .leading).padding(24)
        }
        .frame(maxWidth: .infinity).background(Color.void)
        .sheet(isPresented: $scanning) {
            NavigationStack {
                MacScanner { code in
                    model.computerNote = nil
                    model.computerCode = code
                    manual = true
                    scanning = false
                }
                .navigationTitle("Scan your Mac")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { Button("Type instead") { manual = true; scanning = false } }
            }
        }
    }
}

private struct MacScanner: UIViewControllerRepresentable {
    let found: (String) -> Void

    final class Coordinator: NSObject, DataScannerViewControllerDelegate {
        let found: (String) -> Void
        init(_ found: @escaping (String) -> Void) { self.found = found }
        func dataScanner(_ scanner: DataScannerViewController, didAdd items: [RecognizedItem],
                         allItems: [RecognizedItem]) {
            for case .barcode(let item) in items {
                guard let code = item.payloadStringValue, code.count == 11,
                      code.range(of: "^BR-[ABCDEFGHJKMNPQRSTUVWXYZ23456789]{8}$",
                                 options: .regularExpression) != nil else { continue }
                scanner.stopScanning()
                found(code)
                return
            }
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator(found) }
    func makeUIViewController(context: Context) -> DataScannerViewController {
        let scanner = DataScannerViewController(recognizedDataTypes: [.barcode(symbologies: [.qr])],
                                                isHighlightingEnabled: true)
        scanner.delegate = context.coordinator
        return scanner
    }
    func updateUIViewController(_ scanner: DataScannerViewController, context: Context) {
        if !scanner.isScanning { try? scanner.startScanning() }
    }
    static func dismantleUIViewController(_ scanner: DataScannerViewController, coordinator: Coordinator) {
        scanner.stopScanning()
    }
}


struct AppleAccountDeletion: View {
    @Bindable var model: AppModel
    @State private var asking = false
    @State private var confirmation = ""

    var body: some View {
        Button("Delete account", role: .destructive) {
            confirmation = ""
            asking = true
        }
        .foregroundStyle(.red)
        .alert("Delete your account?", isPresented: $asking) {
            TextField("Type DELETE", text: $confirmation)
                .textInputAutocapitalization(.characters)
                .autocorrectionDisabled()
            Button("Delete account", role: .destructive) { Task { await model.deleteAccount() } }
                .disabled(confirmation != "DELETE")
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("This permanently removes your brnrd account and disconnects its computers.")
        }
        if let note = model.accountNote { Text(note).foregroundStyle(Color.amber) }
    }
}
