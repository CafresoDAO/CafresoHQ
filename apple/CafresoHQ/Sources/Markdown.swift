import SwiftUI

/// Markdown as coworkers write it: headings, lists, quotes, code, tables, and
/// [[links]] between Library notes. Anything else reads as a paragraph.
enum Block: Equatable {
    case heading(Int, String)
    case item(depth: Int, mark: String, String)
    case quote(String)
    case code(String)
    case table([[String]])
    case line
    case text(String)

    static func parse(_ source: String) -> [Block] {
        var out: [Block] = []
        var para: [String] = [], code: [String]?, rows: [[String]] = []
        func flush() {
            if !para.isEmpty { out.append(.text(para.joined(separator: "\n"))); para = [] }
            if !rows.isEmpty { out.append(.table(rows)); rows = [] }
        }
        var lines = source.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n")
        // The settings block some notes open with is for the office, not the reader.
        if lines.first == "---", let end = lines.dropFirst().firstIndex(of: "---") { lines.removeSubrange(0...end) }

        for line in lines {
            let bare = line.trimmingCharacters(in: .whitespaces)
            if bare.hasPrefix("```") {
                if let done = code { out.append(.code(done.joined(separator: "\n"))); code = nil } else { flush(); code = [] }
                continue
            }
            if code != nil { code?.append(line); continue }
            if bare.hasPrefix("|"), bare.hasSuffix("|"), bare.count > 1 {
                if rows.isEmpty { flush() }
                let cells = bare.dropFirst().dropLast().components(separatedBy: "|").map { $0.trimmingCharacters(in: .whitespaces) }
                if !cells.allSatisfy({ !$0.isEmpty && $0.allSatisfy { "-: ".contains($0) } }) { rows.append(cells) }
                continue
            }
            if !rows.isEmpty { flush() }
            if bare.isEmpty { flush(); continue }
            if ["---", "***", "___"].contains(bare) { flush(); out.append(.line); continue }
            let hashes = bare.prefix { $0 == "#" }.count
            if (1...6).contains(hashes), bare.dropFirst(hashes).first == " " {
                flush(); out.append(.heading(hashes, String(bare.dropFirst(hashes + 1)))); continue
            }
            if bare.hasPrefix(">") {
                flush(); out.append(.quote(bare.dropFirst().trimmingCharacters(in: .whitespaces))); continue
            }
            let depth = line.prefix { $0 == " " || $0 == "\t" }.reduce(0) { $0 + ($1 == "\t" ? 2 : 1) } / 2
            if let mark = ["- [ ] ", "- [x] ", "- [X] ", "- ", "* ", "+ "].first(where: bare.hasPrefix) {
                flush()
                let sign = mark == "- [ ] " ? "☐" : mark.count > 2 ? "☑" : "•"
                out.append(.item(depth: depth, mark: sign, String(bare.dropFirst(mark.count))))
                continue
            }
            let digits = bare.prefix { $0.isNumber }
            if !digits.isEmpty, digits.count < 4, bare.dropFirst(digits.count).hasPrefix(". ") {
                flush(); out.append(.item(depth: depth, mark: "\(digits).", String(bare.dropFirst(digits.count + 2)))); continue
            }
            para.append(bare)
        }
        if let left = code { out.append(.code(left.joined(separator: "\n"))) }
        flush()
        return out
    }
}

struct MarkdownText: View {
    private let blocks: [Block]

    init(source: String) { blocks = Block.parse(source) }

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in draw(block) }
        }
        .foregroundStyle(Theme.ink)
        .tint(Theme.accent)
        .textSelection(.enabled)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private func draw(_ block: Block) -> some View {
        switch block {
        case .heading(let level, let text):
            Text(Self.inline(text)).font(level == 1 ? .title2.bold() : level == 2 ? .title3.bold() : .headline)
                .padding(.top, 4).accessibilityAddTraits(.isHeader)
        case .item(let depth, let mark, let text):
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(mark).foregroundStyle(Theme.ink3)
                Text(Self.inline(text))
            }
            .padding(.leading, CGFloat(min(depth, 5)) * 16)
        case .quote(let text):
            Text(Self.inline(text)).foregroundStyle(Theme.ink2).padding(.leading, 12)
                .overlay(alignment: .leading) { Rectangle().fill(Theme.banana).frame(width: 3) }
        case .code(let text):
            ScrollView(.horizontal) { Text(text).font(.footnote.monospaced()).padding(10) }.card(fill: Theme.paper2)
        case .table(let rows):
            ScrollView(.horizontal) {
                Grid(alignment: .leading, horizontalSpacing: 18, verticalSpacing: 8) {
                    ForEach(Array(rows.enumerated()), id: \.offset) { n, row in
                        GridRow {
                            ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                                Text(Self.inline(cell)).font(n == 0 ? .subheadline.bold() : .subheadline)
                            }
                        }
                        if n == 0 { Divider() }
                    }
                }
                .padding(10)
            }
            .card(fill: Theme.paper2)
        case .line: Rectangle().fill(Theme.rule).frame(height: 1)
        case .text(let text): Text(Self.inline(text))
        }
    }

    static let noteScheme = "cafresohq-note"

    static func inline(_ text: String) -> AttributedString {
        let linked = linkNotes(text)
        return (try? AttributedString(markdown: linked, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)))
            ?? AttributedString(text)
    }

    /// `[[Note|words]]` becomes a link the Library screen can follow.
    private static func linkNotes(_ text: String) -> String {
        guard text.contains("[["), let re = try? NSRegularExpression(pattern: "\\[\\[([^\\]|#]+)(?:#[^\\]|]*)?(?:\\|([^\\]]+))?\\]\\]") else { return text }
        var out = text
        for hit in re.matches(in: text, range: NSRange(text.startIndex..., in: text)).reversed() {
            guard let all = Range(hit.range, in: text), let name = Range(hit.range(at: 1), in: text) else { continue }
            let words = Range(hit.range(at: 2), in: text).map { String(text[$0]) } ?? String(text[name])
            let target = String(text[name]).addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? ""
            out.replaceSubrange(all, with: "[\(words)](\(noteScheme):\(target))")
        }
        return out
    }
}
