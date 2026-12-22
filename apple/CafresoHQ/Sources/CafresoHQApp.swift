import CafresoKit
import SwiftUI

// The watch and the phone share Art.swift, which names this type without a module.
typealias Mood = CafresoKit.Mood

@main
struct CafresoHQApp: App {
    @State private var office = OfficeStore()
    @Environment(\.scenePhase) private var phase

    init() {
        let ink = [NSAttributedString.Key.foregroundColor: UIColor(Theme.ink)]
        UINavigationBar.appearance().largeTitleTextAttributes = ink
        UINavigationBar.appearance().titleTextAttributes = ink
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(office)
                .onChange(of: phase, initial: true) { _, now in
                    // Only talk to the office while the app is on screen.
                    if now == .active { office.start() } else if now == .background { office.stop() }
                }
        }
    }
}

enum Tab: String { case office, chat, library, settings }

struct RootView: View {
    @Environment(OfficeStore.self) private var office
    @AppStorage("appearance") private var appearance = Appearance.system
    @State private var tab = Tab(rawValue: UserDefaults.standard.string(forKey: "debugTab") ?? "") ?? .office
    @State private var invite: PairingLink?
    @State private var trouble: String?

    private var name: String { (invite?.name).flatMap { $0.isEmpty ? nil : $0 } ?? "this office" }

    var body: some View {
        TabView(selection: $tab) {
            OfficeScreen(openLibrary: { tab = .library }, openSettings: { tab = .settings })
                .tabItem { Label("Office", systemImage: "building.2.fill") }
                .badge(office.waiting)
                .tag(Tab.office)
            ChatListScreen()
                .tabItem { Label("Chat", systemImage: "bubble.left.and.bubble.right.fill") }
                .tag(Tab.chat)
            LibraryScreen()
                .tabItem { Label("Library", systemImage: "books.vertical.fill") }
                .tag(Tab.library)
            SettingsScreen()
                .tabItem { Label("Settings", systemImage: "gearshape.fill") }
                .tag(Tab.settings)
        }
        .tint(Theme.accent)
        #if DEBUG
        // For tests: `-debugPair <link>` pairs without the question below.
        .task {
            guard let text = UserDefaults.standard.string(forKey: "debugPair"), let url = URL(string: text) else { return }
            do { try await office.pair(PairingLink(url)) } catch { trouble = OfficeError.words(error) }
        }
        #endif
        // Any web page can open one of these links, so nothing happens without a yes.
        .onOpenURL { url in
            do { invite = try PairingLink(url) } catch { trouble = OfficeError.words(error) }
        }
        .alert("Connect to \(name)?", isPresented: .init(get: { invite != nil }, set: { if !$0 { invite = nil } }), presenting: invite) { link in
            Button("Connect") { Task { do { try await office.pair(link) } catch { trouble = OfficeError.words(error) } } }
            Button("Cancel", role: .cancel) {}
        } message: { _ in
            Text(office.address.isEmpty ? "Only say yes if you are showing this code on your own computer."
                 : "This replaces the office you are connected to now. Only say yes if you are showing this code on your own computer.")
        }
        .alert("Not connected", isPresented: .init(get: { trouble != nil }, set: { if !$0 { trouble = nil } })) {
            Button("OK", role: .cancel) {}
        } message: { Text(trouble ?? "") }
        .preferredColorScheme(appearance.scheme)
        .sensoryFeedback(.warning, trigger: office.waiting) { before, now in now > before }
    }
}

enum Appearance: String, CaseIterable, Identifiable {
    case system, day, night
    var id: String { rawValue }
    var word: String { self == .system ? "Same as phone" : rawValue.capitalized }
    var scheme: ColorScheme? { self == .day ? .light : self == .night ? .dark : nil }
}
