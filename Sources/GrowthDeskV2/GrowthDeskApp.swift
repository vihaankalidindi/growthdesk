import AppKit
import SwiftUI

@main
struct GrowthDeskApp: App {
    @StateObject private var backend = AppBackend()
    @NSApplicationDelegateAdaptor(DeskDelegate.self) private var delegate

    var body: some Scene {
        Window("GrowthDesk", id: "growthdesk") {
            TradingDashboard(backend: backend)
                .frame(minWidth: 720, minHeight: 540)
                .preferredColorScheme(.dark)
                .onAppear { backend.start() }
                .onReceive(NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)) { _ in
                    backend.stop()
                }
        }
        .defaultSize(width: 1180, height: 800)
    }
}

private final class DeskDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
