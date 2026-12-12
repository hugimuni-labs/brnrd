import SwiftUI

/// Yours, Work and Made, drawn from the view the server computed. Sections and rows stay in the order sent.
struct NativeBoard: View {
    @Bindable var model: AppModel
    @State private var posting: Set<String> = []

    var body: some View {
        Group {
            if let screen = model.boards[model.place] {
                list(screen)
            } else {
                Text("Loading")
                    .foregroundStyle(Color.quiet)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                    .padding(16)
            }
        }
        .task(id: model.place) { await model.loadBoard(model.place, markSeen: true) }
    }

    private func list(_ screen: API.LoomView) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 18) {
                ForEach(screen.sections) { section in
                    let rows = section.rows.filter { !model.hidden.contains($0.key) }
                    if !rows.isEmpty {
                        Text(section.title)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(Color.quiet)
                        ForEach(rows) { row in
                            rowView(row)
                        }
                    }
                }
            }
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func rowView(_ row: API.LoomRow) -> some View {
        let actions = (row.actions ?? []).filter { API.drawable($0) }
        return VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 10) {
                MarkGlyph(mark: row.mark)
                VStack(alignment: .leading, spacing: 4) {
                    Text(row.title).textSelection(.enabled)
                    if let line = row.line, !line.isEmpty {
                        Text(line)
                            .font(.subheadline)
                            .foregroundStyle(Color.quiet)
                            .textSelection(.enabled)
                    }
                    if let goal = row.goal, !goal.isEmpty {
                        Text(goal).font(.caption).foregroundStyle(Color.quiet)
                    }
                    if let at = row.at, !at.isEmpty {
                        if row.kind == "ask", let date = Clock.parse(at) {
                            (Text(date, style: .relative) + Text(" ago"))
                                .font(.caption.monospaced())
                                .foregroundStyle(Color.quiet)
                                .accessibilityLabel(Text("Asked ") + Text(date, style: .relative) + Text(" ago"))
                        } else {
                            Text(Clock.short(at))
                                .font(.caption.monospaced())
                                .foregroundStyle(Color.quiet)
                        }
                    }
                }
            }
            .contentShape(Rectangle())
            .onTapGesture {
                guard row.open?.view == "thread", let id = row.open?.id, !id.isEmpty else { return }
                Task { await model.openThread(id) }
            }
            if !actions.isEmpty {
                ScrollView(.horizontal) {
                    HStack(spacing: 8) {
                        ForEach(actions) { action in
                            let key = row.key + "/" + action.id
                            Button(action.label) {
                                Task { await run(action, on: row, key: key) }
                            }
                            .disabled(posting.contains(key))
                            .font(.subheadline.weight(action.style == "primary" ? .semibold : .regular))
                            .padding(.vertical, 6)
                            .padding(.horizontal, 10)
                            .background(action.style == "primary" ? Color.amber : Color.clear, in: Capsule())
                            .foregroundStyle(action.style == "primary" ? Color.void : Color.parchment)
                            .overlay(Capsule().stroke(Color.line, lineWidth: 1))
                        }
                    }
                }
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.card, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.line, lineWidth: 1))
    }

    private func run(_ action: API.LoomAction, on row: API.LoomRow, key: String) async {
        if let fields = action.compose {
            model.beginCompose(fields)
            return
        }
        posting.insert(key)
        defer { posting.remove(key) }
        await model.perform(action, on: row)
    }
}

/// A mark from the mark table, as a glyph. An unknown pair is a plain dot. The word is for VoiceOver only.
struct MarkGlyph: View {
    var mark: API.LoomMark

    var body: some View {
        Image(systemName: face.symbol)
            .font(.body)
            .foregroundStyle(face.tint)
            .frame(width: 22, height: 22)
            .accessibilityLabel(face.word.isEmpty ? "mark" : face.word)
    }

    private var face: (symbol: String, tint: Color, word: String) {
        switch "\(mark.kind)/\(mark.state)" {
        case "letter/draft": ("envelope", Color.quiet, "draft")
        case "letter/sent": ("envelope.fill", Color.parchment, "sent, not processed yet")
        case "letter/processed": ("envelope.fill", Color.parchment, "processed")
        case "letter/res": ("envelope.fill", Color.quiet, "mine")
        case "letter/loom": ("circle.fill", Color.quiet, "system notice")
        case "wish/open": ("circle", Color.quiet, "not started")
        case "wish/work": ("circle.lefthalf.filled", Color.parchment, "in work")
        case "wish/done": ("circle.fill", Color.quiet, "closed")
        case "ask/open": ("questionmark.circle", Color.amber, "waits for you")
        case "ask/done": ("questionmark.circle.fill", Color.quiet, "answered")
        case "delivery/open": ("shippingbox", Color.amber, "to judge")
        case "delivery/done": ("shippingbox.fill", Color.quiet, "judged")
        case "verdict/agree": ("checkmark", Color.quiet, "agreed")
        case "verdict/correct": ("arrow.counterclockwise", Color.quiet, "corrected")
        case "verdict/drop": ("xmark", Color.quiet, "dropped")
        case "goal/one": ("star.fill", Color.quiet, "goal")
        case "thread/one": ("line.3.horizontal", Color.quiet, "thread")
        case "move/open": ("triangle", Color.quiet, "not started")
        case "move/work": ("triangle.lefthalf.filled", Color.parchment, "in work")
        case "move/done": ("triangle.fill", Color.quiet, "closed")
        default: ("circle.fill", Color.quiet, "")
        }
    }
}
