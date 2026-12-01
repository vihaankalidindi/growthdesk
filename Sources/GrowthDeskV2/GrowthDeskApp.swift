import SwiftUI

@main
struct GrowthDeskApp: App {
    @StateObject private var backend = AppBackend()

    var body: some Scene {
        WindowGroup("GrowthDesk") {
            TradingDashboard(backend: backend)
                .frame(minWidth: 1050, minHeight: 700)
                .preferredColorScheme(.dark)
                .onAppear { backend.start() }
        }
        .defaultSize(width: 1280, height: 850)
    }
}
