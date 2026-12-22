import SwiftUI

@main
struct CafresoWatchApp: App {
    @StateObject private var office = Office()
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(office)
                .onChange(of: phase, initial: true) { _, now in
                    // Only talk to the office while the app is on screen.
                    if now == .active { office.start() } else { office.stop() }
                }
        }
    }
}
