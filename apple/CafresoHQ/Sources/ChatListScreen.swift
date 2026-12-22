import CafresoKit
import SwiftUI

struct ChatListScreen: View {
    @Environment(OfficeStore.self) private var office
    @State private var path: [String] = []

    var body: some View {
        NavigationStack(path: $path) {
            ScrollView {
                LazyVStack(spacing: 10) {
                    if case .failed(let why) = office.link { Notice(text: why) }
                    ForEach(office.everyone, id: \.id) { who in
                        NavigationLink(value: who.id) { Row(who: who) }.buttonStyle(.plain)
                    }
                }
                .padding(16)
            }
            .page()
            .refreshable { await office.refresh() }
            .navigationTitle("Chat")
            .navigationDestination(for: String.self) { ChatScreen(id: $0) }
        }
        .onChange(of: office.visit) { path = [] }
    }

    private struct Row: View {
        let who: Coworker

        var body: some View {
            HStack(spacing: 12) {
                Portrait(who: who)
                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .firstTextBaseline) {
                        Text(who.name).font(.headline).foregroundStyle(Theme.ink)
                        Spacer()
                        Text(who.mood.word).font(.caption.weight(.semibold)).foregroundStyle(who.mood.tint)
                    }
                    if !who.role.isEmpty { Text(who.role).font(.caption).foregroundStyle(Theme.ink3) }
                    Text(who.line).font(.subheadline).foregroundStyle(Theme.ink2).lineLimit(2)
                }
            }
            .padding(12)
            .card(border: who.asks.isEmpty ? Theme.rule : Theme.alert)
            .contentShape(Rectangle())
            .accessibilityElement(children: .combine)
        }
    }
}

/// Something went wrong, said once, in place.
struct Notice: View {
    let text: String

    var body: some View {
        Label(text, systemImage: "exclamationmark.triangle.fill")
            .font(.footnote).foregroundStyle(Theme.alert)
            .padding(10).frame(maxWidth: .infinity, alignment: .leading).card(border: Theme.alert)
    }
}
