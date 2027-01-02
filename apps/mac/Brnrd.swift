import SwiftUI
import CoreImage.CIFilterBuiltins
import WebKit

@main
struct Brnrd: App {
    @AppStorage("awakeOnPower") private var awakeOnPower = false
    @State private var awake = Awake()
    @State private var powerError = false

    var body: some Scene {
        Window("brnrd", id: "board") {
            Welcome(awakeOnPower: $awakeOnPower).frame(minWidth: 560, minHeight: 590)
                .onChange(of: awakeOnPower, initial: true) {
                    do { try awake.setEnabled(awakeOnPower) }
                    catch {
                        awakeOnPower = false
                        powerError = true
                    }
                }
                .alert("Couldn’t keep this Mac awake", isPresented: $powerError) {
                    Button("OK") {}
                }
        }
        .defaultSize(width: 760, height: 660)
        .windowStyle(.hiddenTitleBar)
        .commands {
            CommandMenu("Availability") {
                Toggle("Keep Awake While Plugged In", isOn: $awakeOnPower)
            }
        }
    }
}

enum Step: Equatable {
    case welcome, tools, working(String), pair(String), failed(String), board(URL)
}

@MainActor
final class Setup: ObservableObject {
    @Published var step = Step.welcome
    private var running = false
    private let home = FileManager.default.homeDirectoryForCurrentUser
    private var python: URL { home.appendingPathComponent(".brnrd/current/bin/python") }

    func reopen() async {
        guard !running, step == .welcome, FileManager.default.isExecutableFile(atPath: python.path) else { return }
        running = true
        defer { running = false }
        step = .working("Looking for your board…")
        _ = try? await run(python.path, ["-I", "-u", resource("setup.py"), "--reopen"], events: true)
        if case .working = step { step = .welcome }
    }

    private static let installSteps = [
        "packages": "Checking for other package installations",
        "checkout": "Checking for an existing brnrd installation",
        "git": "Starting Git from Apple’s developer tools",
        "source": "Checking the existing brnrd source folder",
        "download": "Downloading the uv installer from astral.sh",
        "bootstrap": "Installing uv for this Mac account",
        "clone": "Downloading brnrd from GitHub",
        "storage": "Creating a local installation folder",
        "python": "Preparing Python with uv",
        "dependencies": "Installing brnrd’s Python packages",
        "activate": "Activating the new installation"
    ]

    private static let packageBlocks = [
        "pipx-check": "This Mac couldn’t list pipx packages. Check pipx with “pipx list --short” in Terminal, then try again.",
        "npm-check": "This Mac couldn’t locate npm packages. Check npm with “npm root -g” in Terminal, then try again.",
        "pipx-conflict": "This Mac already has brnrd installed through pipx. Keep that copy for now. Choose Get help to move it safely.",
        "npm-conflict": "This Mac has an older npm copy of brnrd. Keep that copy for now. Choose Get help to move it safely."
    ]

    func begin() async {
        guard !running else { return }
        running = true
        defer { running = false }
        let files = FileManager.default
        do {
            if !files.isExecutableFile(atPath: python.path) {
                guard !files.fileExists(atPath: home.appendingPathComponent("Library/LaunchAgents/dev.brnrd.loom.plist").path) else {
                    step = .failed("This Mac already has a brnrd service. Its setup was left alone.")
                    return
                }
                guard try await run("/usr/bin/xcode-select", ["-p"]) else {
                    _ = try await run("/usr/bin/xcode-select", ["--install"])
                    step = .tools
                    return
                }
                step = .working("Installing brnrd on this Mac…")
                guard try await run("/bin/sh", [resource("install.sh")], installing: true) else {
                    if case .working(let stage) = step {
                        step = .failed(stage + " This step failed. Try again or share this message with support.")
                    }
                    return
                }
            }
            step = .working("Checking this Mac…")
            let ok = try await run(python.path, ["-I", "-u", resource("setup.py")], events: true)
            if case .failed = step { return }
            if case .board = step, ok { return }
            if case .pair = step {
                step = .failed("Pairing ended. Check your connection and try a fresh code.")
            } else if case .working(let message) = step {
                step = .failed(message + " This step couldn’t finish. Check your connection and try again.")
            } else {
                step = .failed("Couldn’t open the board. Please try again.")
            }
        } catch {
            step = .failed("Setup couldn’t start. Reopen brnrd from Applications and try again.")
        }
    }

    private func resource(_ name: String) throws -> String {
        guard let url = Bundle.main.url(forResource: name, withExtension: nil) else {
            throw CocoaError(.fileNoSuchFile)
        }
        return url.path
    }

    private func run(_ path: String, _ args: [String], events: Bool = false, installing: Bool = false) async throws -> Bool {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: path)
        task.arguments = args
        task.currentDirectoryURL = home
        var env = ProcessInfo.processInfo.environment.filter {
            ["HOME", "USER", "LOGNAME", "TMPDIR", "SHELL", "LANG", "LC_CTYPE"].contains($0.key)
        }
        env["PATH"] = home.path + "/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        env["BRNRD_INSTALL_THEN"] = "setup"
        env["BRNRD_SHELL_CHECK"] = "skip"
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["BRNRD_CLI_ENTRY"] = home.appendingPathComponent(".brnrd/bin/brnrd").path
        if installing { env["BRNRD_MAC_INSTALL"] = "1" }
        task.environment = env
        task.standardInput = FileHandle.nullDevice
        let pipe = Pipe()
        task.standardOutput = pipe
        task.standardError = FileHandle.nullDevice
        try task.run()
        var ready: URL?
        for try await line in pipe.fileHandleForReading.bytes.lines {
            if installing, line.hasPrefix("MAC blocked "),
               let message = Self.packageBlocks[String(line.dropFirst("MAC blocked ".count))] {
                step = .failed(message)
            }
            if installing, line.hasPrefix("MAC install "),
               let label = Self.installSteps[String(line.dropFirst("MAC install ".count))] {
                step = .working(label + "…")
            }
            guard events else { continue }
            if line == "MAC ai" { step = .working("Preparing OpenCode…") }
            if line == "MAC pair" { step = .working("Requesting a code for your iPhone…") }
            // Existing installations may predate the machine-readable relay event.
            if line.hasPrefix("  Only approve a code you started yourself: the page shows "),
               let range = line.range(of: #"BR-[A-Z2-9]{8}(?= for )"#, options: .regularExpression) {
                step = .pair(String(line[range]))
            }
            if line == "MAC starting" { step = .working("Starting your board…") }
            if line == "MAC existing" {
                step = .failed("An existing setup needs attention. Open its local board or contact support. Your files are unchanged.")
            }
            if line.range(of: "^MAC code BR-[A-Z2-9]{8}$", options: .regularExpression) != nil {
                step = .pair(String(line.suffix(11)))
            }
            if line.hasPrefix("MAC ready "), let port = UInt16(line.dropFirst(10)), port > 0 {
                ready = URL(string: "http://127.0.0.1:\(port)/")
            }
        }
        await Task.detached { task.waitUntilExit() }.value
        if task.terminationStatus == 0, let ready { step = .board(ready) }
        return task.terminationStatus == 0
    }
}

struct Welcome: View {
    @Binding var awakeOnPower: Bool
    @StateObject private var setup = Setup()
    private let ink = Color(red: 0.13, green: 0.12, blue: 0.11)
    private let amber = Color(red: 1, green: 0.71, blue: 0.23)

    var body: some View {
        if case .board(let url) = setup.step {
            Board(url: url).padding(.top, 24)
        } else {
            VStack(spacing: 22) {
                HStack(spacing: 8) {
                    Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 40, height: 40)
                    Text("brnrd").font(.title2.bold())
                    Spacer()
                    Text("Mac  /  iPhone").font(.system(.caption, design: .monospaced))
                }
                Spacer()
                switch setup.step {
                case .welcome:
                    Image(systemName: "laptopcomputer.and.iphone").font(.system(size: 60))
                    title("Ask from your iPhone.\nWork on your Mac.")
                    Text("You’ll approve this Mac on your iPhone.")
                    VStack(spacing: 5) {
                        Toggle("Keep awake while plugged in", isOn: $awakeOnPower)
                        Text("Leave brnrd running and the lid open. The display can sleep.")
                            .font(.callout)
                    }
                    action("Set up this Mac")
                    Text("Setup installs brnrd and OpenCode. brnrd starts at login and can work with your files. Requests go through brnrd.dev to your Mac, which uses a free model from OpenCode.")
                        .font(.callout).foregroundStyle(ink.opacity(0.75))
                case .tools:
                    title("Install Apple’s developer tools")
                    Text("Choose Install in the macOS prompt. These tools include Git, which brnrd uses to keep your work. Come back when the installation finishes.")
                    action("Continue")
                case .working(let message):
                    ProgressView()
                    title(message)
                    Text("Keep this window open. The first setup can take a few minutes.")
                case .pair(let code):
                    title("Scan with brnrd on iPhone")
                    if let image = qr(code) {
                        Image(nsImage: image).interpolation(.none).resizable()
                            .frame(width: 172, height: 172).padding(28).background(.white, in: RoundedRectangle(cornerRadius: 16))
                    }
                    Text(code).font(.system(size: 24, weight: .semibold, design: .monospaced)).textSelection(.enabled)
                    Text("Check that the codes match, then tap Connect computer. You can also enter the code by hand. Keep it private.")
                case .failed(let reason):
                    title("Setup paused")
                    Text(reason)
                    action("Try again")
                    Link("Get help", destination: URL(string: "https://brnrd.dev/support")!)
                case .board: EmptyView()
                }
                Spacer()
            }
            .font(.body).multilineTextAlignment(.center).frame(maxWidth: 455)
            .padding(32).frame(maxWidth: .infinity, maxHeight: .infinity)
            .task { await setup.reopen() }
            .foregroundStyle(ink).background(Color(red: 0.985, green: 0.976, blue: 0.95)).preferredColorScheme(.light)
        }
    }

    func title(_ text: String) -> some View {
        Text(text).font(.system(size: 32, weight: .bold, design: .rounded)).fixedSize(horizontal: false, vertical: true)
    }

    func action(_ text: String) -> some View {
        Button { Task { await setup.begin() } } label: {
            Text(text).font(.headline).padding(.horizontal, 24).padding(.vertical, 13)
                .background(amber, in: Capsule())
        }.buttonStyle(.plain)
    }

    func qr(_ code: String) -> NSImage? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(code.utf8)
        guard let image = filter.outputImage else { return nil }
        let scaled = image.transformed(by: CGAffineTransform(scaleX: 10, y: 10))
        guard let cg = CIContext().createCGImage(scaled, from: scaled.extent) else { return nil }
        return NSImage(cgImage: cg, size: .zero)
    }
}

struct Board: NSViewRepresentable {
    let url: URL
    func makeCoordinator() -> Navigation { Navigation(url) }
    func makeNSView(context: Context) -> WKWebView {
        let view = WKWebView()
        view.navigationDelegate = context.coordinator
        view.load(URLRequest(url: url))
        return view
    }
    func updateNSView(_ view: WKWebView, context: Context) {}

    final class Navigation: NSObject, WKNavigationDelegate {
        let origin: URL
        init(_ url: URL) { origin = url }
        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = action.request.url else { return decisionHandler(.cancel) }
            if url.scheme == origin.scheme && url.host == origin.host && url.port == origin.port {
                decisionHandler(.allow)
            } else {
                if action.navigationType == .linkActivated && url.scheme == "https" { NSWorkspace.shared.open(url) }
                decisionHandler(.cancel)
            }
        }
    }
}
