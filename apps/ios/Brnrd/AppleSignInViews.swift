import AuthenticationServices
import AVFoundation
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
    @State private var setupOpen = false
    @State private var scanning = false
    @State private var connecting = false
    @State private var manual = false
    private let link = API.host.appendingPathComponent("mac")

    private func scan() async {
        if await AVCaptureDevice.requestAccess(for: .video), DataScannerViewController.isAvailable {
            scanning = true
        } else {
            manual = true
            model.computerNote = "Camera unavailable. Enter the pairing code instead."
        }
    }

    private var canScan: Bool {
        DataScannerViewController.isSupported
            && AVCaptureDevice.authorizationStatus(for: .video) != .denied
            && AVCaptureDevice.authorizationStatus(for: .video) != .restricted
    }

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
                Text("Connect your first computer").font(.largeTitle.bold())
                Text("Your computer runs brnrd. Its board and replies appear here once it’s connected.")
                    .foregroundStyle(Color.quiet)
                if setupOpen {
                    pairingOptions
                    Divider()
                    Text("Need to install brnrd?").font(.headline)
                    Text("Open the setup link on your Mac or Linux computer and follow the steps.")
                        .foregroundStyle(Color.quiet)
                    ShareLink(item: link) {
                        Label("Share setup link", systemImage: "square.and.arrow.up")
                    }.buttonStyle(.bordered)
                } else {
                    Button("Connect a computer") { setupOpen = true }
                        .buttonStyle(.borderedProminent).foregroundStyle(Color.void)
                }
                if let note = model.computerNote { Text(note).foregroundStyle(Color.amber) }
                if !connecting {
                    Button("Check connection") {
                        Task {
                            if await model.loadComputerStatus() {
                                if !model.needsComputer { model.board?.reload() }
                                else { model.computerNote = "No connected computer found yet." }
                            } else {
                                model.computerNote = "Could not check the connection. Try again when online."
                            }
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
                .navigationTitle("Scan computer code")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel") { scanning = false }
                    }
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Type instead") { manual = true; scanning = false }
                    }
                }
            }
        }
    }

    @ViewBuilder private var pairingOptions: some View {
        Text("Only connect a computer you control. Check that the pairing codes match.")
        if canScan {
            Button { Task { await scan() } } label: {
                Label("Scan code", systemImage: "qrcode.viewfinder")
            }.buttonStyle(.bordered)
        }
        if manual || !canScan || !model.computerCode.isEmpty {
            TextField("BR-XXXXXXXX", text: $model.computerCode)
                .accessibilityLabel("Computer pairing code")
                .textInputAutocapitalization(.characters)
                .autocorrectionDisabled().textFieldStyle(.roundedBorder)
            Button(connecting ? "Connecting…" : "Approve computer") {
                connecting = true
                Task { await model.connectComputer(); connecting = false }
            }
            .buttonStyle(.borderedProminent).foregroundStyle(Color.void)
            .disabled(connecting || model.computerCode.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        } else {
            Button("Enter a code") { manual = true }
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
