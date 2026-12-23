import CafresoKit
import SwiftUI

struct OfficeScreen: View {
    let openLibrary: () -> Void
    let openSettings: () -> Void
    @Environment(OfficeStore.self) private var office
    @Environment(\.colorScheme) private var scheme
    @State private var path: [String] = []
    @State private var busy = false
    @State private var trouble: String?

    var body: some View {
        let night = scheme == .dark
        NavigationStack(path: $path) {
            ScrollView {
                VStack(spacing: 0) {
                    StatusStrip(link: office.link, openSettings: openSettings).padding(.bottom, 14)
                    if office.floor.creatures.isEmpty, office.link != .live {
                        waitingForOffice
                    } else {
                        Building(floor: office.floor, practice: office.link == .practice, night: night, open: { path = [$0.id] }, openLibrary: openLibrary) { ask, yes in
                            act { await office.decide(ask, allow: yes) }
                        }
                        .disabled(busy)
                        if office.floor.staff.isEmpty {
                            Text("Nobody is hired yet. Hire your first coworker on your computer, or ask the office itself in Chat.")
                                .font(.subheadline).foregroundStyle(Theme.ink2).multilineTextAlignment(.center).padding(20)
                        }
                        if office.floor.working.count > 1 {
                            Button { act { await office.stopAll() } } label: { Label("Stop all jobs", systemImage: "stop.fill") }
                                .buttonStyle(PixelButton(fill: Art.alert, text: .white)).padding(.vertical, 20)
                        }
                    }
                }
                .frame(maxWidth: 560)
                .frame(maxWidth: .infinity)
                .background(alignment: .top) { Skyline(night: night).frame(height: 900).padding(.top, -500) }
            }
            .background(Theme.bg)
            // The gap above the roof is sky, all the way up under the clock.
            .background(alignment: .top) { Sky.colour(night).frame(height: 200).ignoresSafeArea() }
            .refreshable { await office.refresh() }
            .toolbar(.hidden, for: .navigationBar)
            .navigationDestination(for: String.self) { ChatScreen(id: $0) }
            .alert("That didn't get through", isPresented: .init(get: { trouble != nil }, set: { if !$0 { trouble = nil } })) {
                Button("OK", role: .cancel) {}
            } message: { Text(trouble ?? "") }
        }
        .onChange(of: office.visit) { path = [] }
        #if DEBUG
        // For screenshots: `-debugOpen Vera` opens that chat.
        .onChange(of: office.floor.creatures.isEmpty) { _, empty in
            if !empty, let name = UserDefaults.standard.string(forKey: "debugOpen"),
               let who = office.everyone.first(where: { $0.name == name }) { path = [who.id] }
        }
        #endif
    }

    @ViewBuilder private var waitingForOffice: some View {
        VStack(spacing: 14) {
            if case .failed(let why) = office.link {
                Blank(icon: "wifi.slash", title: "Your office isn't answering", text: why)
                Button("Check the connection", action: openSettings).buttonStyle(PixelButton()).padding(.bottom, 24)
            } else {
                ProgressView(office.link == .waking ? "Waking your office. This can take a minute or two." : "Finding your office")
                    .multilineTextAlignment(.center).padding(40)
            }
        }
        .frame(maxWidth: .infinity).card().padding(16)
    }

    private func act(_ work: @escaping () async -> String?) {
        busy = true
        Task { trouble = await work(); busy = false }
    }
}

/// Which office this is, in one line that is always true.
struct StatusStrip: View {
    let link: Link
    let openSettings: () -> Void

    var body: some View {
        HStack {
            Button(action: openSettings) {
                HStack(spacing: 8) {
                    Circle().fill(dot).frame(width: 9, height: 9)
                    Text(words).font(.footnote.weight(.semibold)).foregroundStyle(Theme.ink).multilineTextAlignment(.leading)
                }
                .padding(.horizontal, 12).padding(.vertical, 8).frame(minHeight: 36)
                .card()
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityHint("Opens settings")
            Spacer()
        }
        .padding(.horizontal, 14).padding(.top, 8)
    }

    private var dot: Color {
        switch link {
        case .practice, .connecting, .waking: return Theme.banana
        case .live: return Theme.leaf
        case .failed: return Theme.alert
        }
    }

    private var words: String {
        switch link {
        case .practice: return "Practice office. Tap to connect yours"
        case .connecting: return "Connecting"
        case .waking: return "Waking your office"
        case .live: return "Connected"
        case .failed(let why): return why
        }
    }
}
