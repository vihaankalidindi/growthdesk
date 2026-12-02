import SwiftUI

@main
struct GrowthDeskApp: App {
    @StateObject private var backend = AppBackend()

    var body: some Scene {
        WindowGroup("GrowthDesk") {
            TradingDashboard(backend: backend)
                .frame(minWidth: 720, minHeight: 540)
                .preferredColorScheme(.dark)
                .onAppear { backend.start() }
        }
        .defaultSize(width: 1180, height: 800)
    }
}
