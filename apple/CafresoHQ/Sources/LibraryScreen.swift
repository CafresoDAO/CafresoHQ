import CafresoKit
import SwiftUI

struct LibraryScreen: View {
    @Environment(OfficeStore.self) private var office
    @State private var path: [NoteEntry] = []
    @State private var notes: [NoteEntry]?
    @State private var hits: [NoteEntry]?
    @State private var query = ""
    @State private var trouble: String?

    private var words: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        NavigationStack(path: $path) {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 8) {
                    if let trouble { Notice(text: trouble) }
                    if !words.isEmpty {
                        results
                    } else if let notes {
                        if notes.isEmpty {
                            Blank(icon: "books.vertical", title: "Nothing filed yet",
                                  text: "When a coworker files a note, it shows up here.")
                        }
                        ForEach(folders(notes), id: \.name) { folder in
                            Text(folder.name.isEmpty ? "Top shelf" : folder.name).font(.footnote.weight(.semibold))
                                .foregroundStyle(Theme.ink2).padding(.top, 10).accessibilityAddTraits(.isHeader)
                            ForEach(folder.notes) { row($0) }
                        }
                    } else if trouble == nil {
                        ProgressView().frame(maxWidth: .infinity).padding(40)
                    }
                }
                .padding(16)
            }
            .page()
            .navigationTitle("Library")
            .searchable(text: $query, prompt: "Search every note")
            .refreshable { await load() }
            .navigationDestination(for: NoteEntry.self) { note in
                NoteScreen(entry: note) { name in follow(name) }
            }
            .task(id: office.visit) { notes = nil; path = []; await load() }
            .task(id: words) { await search() }
        }
    }

    @ViewBuilder private var results: some View {
        if let hits {
            if hits.isEmpty { Blank(icon: "magnifyingglass", title: "No notes match", text: "Try fewer words.") }
            ForEach(hits) { row($0) }
        } else if trouble == nil {
            ProgressView().frame(maxWidth: .infinity).padding(40)
        }
    }

    private func row(_ note: NoteEntry) -> some View {
        NavigationLink(value: note) {
            HStack(spacing: 12) {
                Image(systemName: note.isBinary ? "doc.fill" : "doc.text").foregroundStyle(Theme.accent).frame(width: 24)
                VStack(alignment: .leading, spacing: 3) {
                    Text(note.title).font(.body.weight(.medium)).foregroundStyle(Theme.ink).lineLimit(2)
                    if !note.snippet.isEmpty {
                        Text(note.snippet).font(.footnote).foregroundStyle(Theme.ink2).lineLimit(3)
                    } else if let when = note.modified {
                        Text(when, format: .relative(presentation: .named)).font(.caption).foregroundStyle(Theme.ink3)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(12).frame(minHeight: 52).card().contentShape(Rectangle())
            .accessibilityElement(children: .combine)
        }
        .buttonStyle(.plain)
    }

    /// Folders by their newest note; the office already lists newest first.
    private func folders(_ notes: [NoteEntry]) -> [(name: String, notes: [NoteEntry])] {
        var order: [String] = []
        let groups = Dictionary(grouping: notes) { note in
            if !order.contains(note.folder) { order.append(note.folder) }
            return note.folder
        }
        return order.map { ($0, groups[$0] ?? []) }
    }

    private func load() async {
        do { notes = try await office.api.notes(); trouble = nil } catch { note(error) }
    }

    private func search() async {
        hits = nil
        guard !words.isEmpty else { return }
        try? await Task.sleep(for: .milliseconds(300))   // wait for a pause in the typing
        guard !Task.isCancelled else { return }
        do {
            let found = try await office.api.searchNotes(words)
            if !Task.isCancelled { hits = found; trouble = nil }
        } catch { note(error) }
    }

    /// Open the note a [[link]] names, by path or by title, as the desktop does.
    private func follow(_ name: String) -> Bool {
        let want = name.lowercased()
        guard let hit = notes?.first(where: { $0.path.lowercased() == want || $0.path.lowercased() == want + ".md" || $0.title.lowercased() == want })
        else { return false }
        path.append(hit)
        return true
    }

    private func note(_ error: Error) {
        if !OfficeStore.wasCancelled(error) { trouble = OfficeError.words(error) }
    }
}

private struct NoteScreen: View {
    let entry: NoteEntry
    let follow: (String) -> Bool
    @Environment(OfficeStore.self) private var office
    @State private var text: String?
    @State private var trouble: String?
    @State private var missing: String?

    var body: some View {
        ScrollView {
            Group {
                if entry.isBinary {
                    Blank(icon: "doc.fill", title: entry.title, text: "This file can't be shown on the phone. Open it from the Library on your computer.")
                } else if let text {
                    if text.isEmpty { Blank(icon: "doc", title: "Empty note", text: "Nothing is written here yet.") } else { MarkdownText(source: text).padding(16).card() }
                } else if let trouble {
                    Notice(text: trouble)
                } else {
                    ProgressView().frame(maxWidth: .infinity).padding(40)
                }
            }
            .padding(16)
        }
        .page()
        .navigationTitle(entry.title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { if let text, !text.isEmpty { ShareLink(item: text, subject: Text(entry.title)) } }
        .task {
            guard !entry.isBinary, text == nil else { return }
            do { text = try await office.api.note(entry.path) } catch {
                if !OfficeStore.wasCancelled(error) { trouble = OfficeError.words(error) }
            }
        }
        .environment(\.openURL, OpenURLAction { url in
            guard url.scheme == MarkdownText.noteScheme else { return .systemAction }
            let name = url.absoluteString.dropFirst(MarkdownText.noteScheme.count + 1).removingPercentEncoding ?? ""
            if !follow(name) { missing = name }
            return .handled
        })
        .alert("No note called \(missing ?? "")", isPresented: .init(get: { missing != nil }, set: { if !$0 { missing = nil } })) {
            Button("OK", role: .cancel) {}
        }
    }
}
