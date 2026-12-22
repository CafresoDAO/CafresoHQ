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
