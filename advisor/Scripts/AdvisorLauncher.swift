import AppKit
import Foundation

// A small native window keeps the app visible and handles Finder reopening it.
// The portfolio service remains local and runs only while this app is open.
final class AdvisorLauncher: NSObject, NSApplicationDelegate {
    private enum ServiceStatus: Equatable { case current, older, unavailable }
    private let buildId = "advisor-1.0.0-alpha.1-market3"
    private let dashboard = URL(string: "http://127.0.0.1:8766")!
    private var window: NSWindow!
    private var status: NSTextField!
    private var service: Process?
    private var timer: Timer?
    private var polls = 0

    func applicationDidFinishLaunching(_ notification: Notification) {
        makeWindow()
        showWindow()
        startOrOpen()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication,
                                       hasVisibleWindows flag: Bool) -> Bool {
        showWindow()
        startOrOpen()
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        timer?.invalidate()
        if service?.isRunning == true {
            service?.terminate()
        }
    }

    private func makeWindow() {
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 440, height: 225),
                          styleMask: [.titled, .closable, .miniaturizable],
                          backing: .buffered, defer: false)
        window.title = "GrowthDesk Advisor"
        window.center()
        window.isReleasedWhenClosed = false

        let stack = NSStackView()
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 14
        stack.translatesAutoresizingMaskIntoConstraints = false
        window.contentView?.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: window.contentView!.leadingAnchor, constant: 28),
            stack.trailingAnchor.constraint(equalTo: window.contentView!.trailingAnchor, constant: -28),
            stack.centerYAnchor.constraint(equalTo: window.contentView!.centerYAnchor)
        ])

        let title = NSTextField(labelWithString: "GrowthDesk Advisor")
        title.font = .systemFont(ofSize: 23, weight: .semibold)
        stack.addArrangedSubview(title)

        status = NSTextField(wrappingLabelWithString: "Starting your local dashboard…")
        status.font = .systemFont(ofSize: 13)
        status.textColor = .secondaryLabelColor
        stack.addArrangedSubview(status)

        let button = NSButton(title: "Open dashboard", target: self,
                              action: #selector(openClicked))
        button.bezelStyle = .rounded
        stack.addArrangedSubview(button)
    }

    private func showWindow() {
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func openClicked() {
        startOrOpen()
    }

    private func checkService(_ done: @escaping (ServiceStatus) -> Void) {
        var request = URLRequest(url: dashboard.appendingPathComponent("api/state"))
        request.timeoutInterval = 1
        URLSession.shared.dataTask(with: request) { data, _, _ in
            let value = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            let isAdvisor = value?["app_name"] as? String == "GrowthDesk" &&
                            value?["phase"] as? Int == 5
            let result: ServiceStatus
            if !isAdvisor { result = .unavailable }
            else if value?["build_id"] as? String == self.buildId { result = .current }
            else { result = .older }
            DispatchQueue.main.async { done(result) }
        }.resume()
    }

    private func startOrOpen() {
        status.stringValue = "Checking your local dashboard…"
        checkService { [weak self] result in
            guard let self = self else { return }
            if result == .current {
                self.timer?.invalidate()
                self.openDashboard()
            } else if result == .older {
                self.showOlderService()
            } else if self.service?.isRunning == true {
                self.beginPolling()
            } else {
                self.startService()
            }
        }
    }

    private func startService() {
        let executable = Bundle.main.bundleURL
            .appendingPathComponent("Contents/MacOS/GrowthDesk Advisor Service")
        guard FileManager.default.isExecutableFile(atPath: executable.path) else {
            status.stringValue = "The local service is missing. Reinstall GrowthDesk Advisor."
            return
        }
        let process = Process()
        process.executableURL = executable
        process.environment = ProcessInfo.processInfo.environment.merging(
            ["GROWTHDESK_ADVISOR_NO_OPEN": "1"], uniquingKeysWith: { _, new in new })
        do {
            try process.run()
            service = process
            beginPolling()
        } catch {
            status.stringValue = "Could not start the local service. Reinstall GrowthDesk Advisor."
        }
    }

    private func beginPolling() {
        timer?.invalidate()
        polls = 0
        status.stringValue = "Starting your local dashboard…"
        timer = Timer.scheduledTimer(withTimeInterval: 0.35, repeats: true) { [weak self] _ in
            self?.pollService()
        }
        pollService()
    }

    private func pollService() {
        polls += 1
        if polls > 40 || service?.isRunning == false {
            timer?.invalidate()
            status.stringValue = "Could not start. Another app may be using port 8766. Quit other GrowthDesk copies, then try again."
            return
        }
        checkService { [weak self] result in
            guard let self = self, self.timer?.isValid == true else { return }
            if result == .current {
                self.timer?.invalidate()
                self.openDashboard()
            } else if result == .older {
                self.showOlderService()
            }
        }
    }

    private func showOlderService() {
        timer?.invalidate()
        status.stringValue = "An older GrowthDesk service is still running. Quit it in Activity Monitor, then click Open dashboard here again."
    }

    private func openDashboard() {
        if NSWorkspace.shared.open(dashboard) {
            status.stringValue = "Dashboard opened in your browser. Keep this app running while you use it."
        } else {
            status.stringValue = "Browser could not open. Visit http://127.0.0.1:8766 manually."
        }
    }
}

let application = NSApplication.shared
let launcher = AdvisorLauncher()
application.delegate = launcher
application.setActivationPolicy(.regular)
application.run()
