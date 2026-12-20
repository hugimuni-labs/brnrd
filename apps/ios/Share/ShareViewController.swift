import UIKit
import UniformTypeIdentifiers

/// Drops a shared picture or file in the app group, where the app picks it up at its next open.
final class ShareViewController: UIViewController {
    private let group = "group.fr.hugimuni.brnrd"

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = UIColor(red: 12 / 255, green: 9 / 255, blue: 6 / 255, alpha: 1)
        Task { await take() }
    }

    private func take() async {
        guard let folder = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)?
            .appendingPathComponent("inbox", isDirectory: true)
        else {
            explain("brnrd could not take this here. Open brnrd and attach it with the + next to the write box.")
            return
        }
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let providers = (extensionContext?.inputItems as? [NSExtensionItem])?.flatMap { $0.attachments ?? [] } ?? []
        var wrote = 0
        for provider in providers.prefix(10) {
            guard let item = await load(provider) else { continue }
            let id = UUID().uuidString
            let file = folder.appendingPathComponent(id + ".bin")
            let manifest = folder.appendingPathComponent(id + ".json")
            do {
                try item.data.write(to: file, options: .atomic)
                let row = ["name": item.name, "mime": item.mime, "file": id + ".bin"]
                try JSONSerialization.data(withJSONObject: row).write(to: manifest, options: .atomic)
                wrote += 1
            } catch {
                try? FileManager.default.removeItem(at: file)
            }
        }
        guard wrote > 0 else {
            explain("Nothing in that share could be attached.")
            return
        }
        // iOS lets few kinds of extension open their app, and a share sheet is not one Apple lists: say where the
        // file went instead of closing with no word.
        guard let url = URL(string: "brnrd://share"), let context = extensionContext, await context.open(url) else {
            explain("Saved. Open brnrd to add your words and send it.")
            return
        }
        context.completeRequest(returningItems: nil)
    }

    private func load(_ provider: NSItemProvider) async -> (name: String, mime: String, data: Data)? {
        if provider.hasItemConformingToTypeIdentifier(UTType.image.identifier) {
            return await bytes(provider, UTType.image.identifier, name: provider.suggestedName ?? "image.jpg", mime: "image/jpeg")
        }
        if provider.hasItemConformingToTypeIdentifier(UTType.data.identifier) {
            return await bytes(provider, UTType.data.identifier, name: provider.suggestedName ?? "file", mime: "application/octet-stream")
        }
        return nil
    }

    private func bytes(_ provider: NSItemProvider, _ type: String, name: String, mime: String) async -> (name: String, mime: String, data: Data)? {
        await withCheckedContinuation { continuation in
            provider.loadDataRepresentation(forTypeIdentifier: type) { data, _ in
                if let data, !data.isEmpty {
                    continuation.resume(returning: (name, mime, data))
                } else {
                    continuation.resume(returning: nil)
                }
            }
        }
    }

    private func explain(_ text: String) {
        let label = UILabel()
        label.text = text
        label.textColor = UIColor(red: 243 / 255, green: 232 / 255, blue: 216 / 255, alpha: 1)
        label.numberOfLines = 0
        label.translatesAutoresizingMaskIntoConstraints = false
        let close = UIButton(type: .system)
        close.setTitle("Close", for: .normal)
        close.tintColor = UIColor(red: 244 / 255, green: 194 / 255, blue: 122 / 255, alpha: 1)
        close.addAction(UIAction { [weak self] _ in
            self?.extensionContext?.completeRequest(returningItems: nil)
        }, for: .touchUpInside)
        close.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(label)
        view.addSubview(close)
        NSLayoutConstraint.activate([
            label.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 24),
            label.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -24),
            label.centerYAnchor.constraint(equalTo: view.centerYAnchor),
            close.topAnchor.constraint(equalTo: label.bottomAnchor, constant: 20),
            close.centerXAnchor.constraint(equalTo: view.centerXAnchor),
        ])
    }
}
