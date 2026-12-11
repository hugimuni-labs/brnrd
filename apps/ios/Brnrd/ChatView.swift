import SwiftUI
import UIKit

struct ChatView: View {
    @Bindable var model: AppModel

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    if let stale = model.stale {
                        Text(stale).font(.footnote).foregroundStyle(Color.quiet).frame(maxWidth: .infinity, alignment: .leading)
                    }
                    if model.shown.isEmpty && model.stale == nil {
                        Text("No letters yet.").foregroundStyle(Color.quiet)
                    }
                    ForEach(model.shown) { letter in
                        bubble(letter).id(letter.id)
                    }
                }
                .padding(16)
            }
            .onChange(of: model.focus) { _, id in
                guard let id else { return }
                withAnimation { proxy.scrollTo(id, anchor: .center) }
            }
            .onChange(of: model.shown.count) { _, _ in
                if let last = model.shown.last {
                    proxy.scrollTo(last.id, anchor: .bottom)
                }
            }
        }
    }

    @ViewBuilder private func bubble(_ letter: API.Letter) -> some View {
        let mine = letter.person == true
        HStack {
            if mine { Spacer(minLength: 48) }
            VStack(alignment: .leading, spacing: 6) {
                if let body = letter.body, !body.isEmpty {
                    Text(body).textSelection(.enabled)
                }
                ForEach(letter.blobs ?? [], id: \.sha) { blob in
                    BlobView(token: model.token, blob: blob)
                }
                if let page = letter.page, let url = URL(string: page.url), url.scheme == "https" {
                    Link(page.name, destination: url)
                }
                Text(Clock.short(letter.at))
                    .font(.caption.monospaced())
                    .foregroundStyle(Color.quiet)
            }
            .padding(12)
            .background(Color.card, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.line, lineWidth: 1))
            if !mine { Spacer(minLength: 48) }
        }
    }
}

private struct BlobView: View {
    var token: String?
    var blob: API.Blob
    @State private var image: Image?

    var body: some View {
        Group {
            if let image {
                image.resizable().scaledToFit().frame(maxHeight: 220)
            } else {
                Text(label).font(.footnote).foregroundStyle(Color.quiet)
            }
        }
        .task(id: blob.sha) { await load() }
    }

    private var label: String {
        let what = blob.mime.hasPrefix("image/") ? "picture" : blob.mime.hasPrefix("video/") ? "video" : "file"
        guard blob.size > 0 else { return what }
        let kb = Double(blob.size) / 1024
        let size = kb < 1024 ? "\(max(1, Int(kb.rounded()))) KB" : String(format: "%.1f MB", kb / 1024)
        return "\(what) · \(size)"
    }

    private func load() async {
        guard blob.mime.hasPrefix("image/"), let token else { return }
        guard let data = await API(token: token).fileData(sha: blob.sha), let ui = UIImage(data: data) else { return }
        image = Image(uiImage: ui)
    }
}
