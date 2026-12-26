import AuthenticationServices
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

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("brnrd").font(.title.weight(.semibold))
                Spacer()
                Button { model.settings = true } label: { Image(systemName: "gearshape") }
                    .accessibilityLabel("Settings")
            }
            Text("Connect a computer").font(.title2.weight(.semibold))
            Text("Run brnrd account connect in your project on the computer, then enter the code it shows.")
                .foregroundStyle(Color.quiet)
            TextField("BR-XXXXXXXX", text: $model.computerCode)
                .textInputAutocapitalization(.characters)
                .autocorrectionDisabled()
                .textFieldStyle(.roundedBorder)
            Button("Connect computer") { Task { await model.connectComputer() } }
                .buttonStyle(.borderedProminent)
                .foregroundStyle(Color.void)
                .disabled(model.computerCode.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            if let note = model.computerNote { Text(note).foregroundStyle(Color.amber) }
            Spacer()
        }
        .padding(24)
        .background(Color.void)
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
