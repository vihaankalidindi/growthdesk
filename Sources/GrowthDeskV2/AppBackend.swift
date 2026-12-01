import Foundation
import SwiftUI

final class AppBackend: ObservableObject {
    @Published var status: [String: Any] = [:]
    @Published var settings: [String: Any] = [:]
    @Published var gate: [String: Any] = [:]
    @Published var riskStatus: [String: Any] = [:]
    @Published var research: [String: Any] = [:]
    @Published var paper: [String: Any] = [:]
    @Published var paperDetail: [String: Any] = [:]
    @Published var fidelity: [String: Any] = [:]
    @Published var fidelitySignal: [String: Any] = [:]
    @Published var orders: [[String: Any]] = []
    @Published var brokerSnapshot: [String: Any] = [:]
    @Published var forwardSummary: [String: Any] = [:]
    @Published var forwardReport: [String: Any] = [:]
    @Published var message = "Starting local service…"
    @Published var orderNotice = ""
    @Published var orderNoticeIsError = false
    @Published var busy = false
    @Published var connected = false

    private let token = UUID().uuidString + UUID().uuidString
    private var process: Process?
    private let base = URL(string: "http://127.0.0.1:8765")!

    @MainActor
    func start() {
        guard process == nil else { return }
        let manager = FileManager.default
        let sourceBackend = bundledBackend()
        let support = manager.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("GrowthDesk", isDirectory: true)
        let reportDir = support.appendingPathComponent("reports", isDirectory: true)
        do {
            try manager.createDirectory(at: support, withIntermediateDirectories: true)
            if !manager.fileExists(atPath: reportDir.path) {
                try manager.copyItem(at: sourceBackend.appendingPathComponent("reports"), to: reportDir)
            }
            let child = Process()
            let bundledService = Bundle.main.resourceURL?
                .appendingPathComponent("Service/GrowthDeskService")
            let hasBundledService = bundledService.map { manager.isExecutableFile(atPath: $0.path) } ?? false
            if let bundledService, hasBundledService {
                child.executableURL = bundledService
                child.arguments = ["--data-dir", support.path, "--report-dir", reportDir.path]
            } else {
                guard let python = findPython() else {
                    throw BackendProblem("Python 3.11 or newer was not found. Install it and reopen GrowthDesk.")
                }
                child.executableURL = URL(fileURLWithPath: python)
                child.arguments = ["-m", "growthdesk.server", "--data-dir", support.path,
                                   "--report-dir", reportDir.path]
            }
            var environment = ProcessInfo.processInfo.environment
            if !hasBundledService {
                environment["PYTHONPATH"] = sourceBackend.path
            }
            environment["GROWTHDESK_LOCAL_TOKEN"] = token
            child.environment = environment
            try child.run()
            process = child
            Task { @MainActor in
                for _ in 0..<30 {
                    do {
                        try await refresh()
                        message = "Local service connected"
                        return
                    } catch {
                        try? await Task.sleep(nanoseconds: 250_000_000)
                    }
                }
                message = "Could not start the local trading service. Reopen GrowthDesk or review the build log."
            }
        } catch {
            message = "Could not start local service. \(error.localizedDescription)"
        }
    }

    private func bundledBackend() -> URL {
        let packaged = Bundle.main.resourceURL!.appendingPathComponent("backend")
        if FileManager.default.fileExists(atPath: packaged.appendingPathComponent("growthdesk/server.py").path) {
            return packaged
        }
        return URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("backend")
    }

    private func findPython() -> String? {
        let manager = FileManager.default
        let configured: String?
        if let resources = Bundle.main.resourceURL,
           let contents = try? String(contentsOf: resources.appendingPathComponent("python-path.txt"),
                                      encoding: .utf8) {
            configured = contents.trimmingCharacters(in: .whitespacesAndNewlines)
        } else {
            configured = nil
        }
        let pathCandidates = (ProcessInfo.processInfo.environment["PATH"] ?? "")
            .split(separator: ":").map { "\($0)/python3" }
        let candidates = [ProcessInfo.processInfo.environment["GROWTHDESK_PYTHON"], configured,
                          "/opt/homebrew/bin/python3", "/usr/local/bin/python3"]
            .compactMap { $0 } + pathCandidates
        for candidate in candidates where manager.isExecutableFile(atPath: candidate) {
            let probe = Process()
            probe.executableURL = URL(fileURLWithPath: candidate)
            probe.arguments = ["-c", "import sys; assert sys.version_info >= (3, 11)"]
            probe.standardOutput = Pipe()
            probe.standardError = Pipe()
            if (try? probe.run()) != nil {
                probe.waitUntilExit()
                if probe.terminationStatus == 0 { return candidate }
            }
        }
        return nil
    }

    @MainActor
    func refresh() async throws {
        status = try await request("/status")
        settings = try await request("/settings")
        gate = try await request("/gate")
        riskStatus = try await request("/risk/status")
        research = try await request("/research")
        paper = try await request("/paper")
        paperDetail = try await request("/paper/detail")
        orders = try await orderList()
        forwardSummary = try await request("/monitor/summary")
        connected = true
    }

    @MainActor
    func update(_ path: String, _ value: Any) async {
        await perform {
            let response = try await request("/settings", method: "POST",
                                             body: ["path": path, "value": value])
            settings = object(response, "settings")
            gate = object(response, "gate")
            message = text(response, "reason")
        }
    }

    @MainActor
    func runResearch() async {
        await perform {
            research = try await request("/research/refresh", method: "POST", body: [:])
            status = try await request("/status")
            message = "Research refreshed through \(text(status, "data_as_of"))"
        }
    }

    @MainActor
    func runPaper(confirmReset: Bool) async {
        await perform {
            paper = try await request("/paper/replay", method: "POST",
                                      body: ["confirm_reset": confirmReset])
            paperDetail = try await request("/paper/detail")
            message = "Historical paper replay completed"
        }
    }

    @MainActor
    func syncPaper() async {
        await perform {
            let result = try await request("/paper/sync", method: "POST", body: [:])
            gate = object(result, "forward_gate")
            riskStatus = object(result, "risk")
            forwardSummary = try await request("/monitor/summary")
            forwardReport = [:]
            message = text(result, "mark_message") + " · \(text(result, "paper_date"))"
        }
    }

    @MainActor
    func viewForwardReport() async {
        await perform {
            forwardReport = try await request("/paper/forward-report/view", method: "POST", body: [:])
            gate = object(forwardReport, "metrics")
            message = "Full forward paper report opened"
        }
    }

    @MainActor
    func syncLive() async {
        await perform {
            let result = try await request("/live/sync", method: "POST", body: [:])
            gate = object(result, "forward_gate")
            riskStatus = object(result, "risk")
            orders = try await orderList()
            message = "Live account status refreshed"
        }
    }

    @MainActor
    func resumeAfterReview() async {
        await perform {
            riskStatus = try await request("/risk/review-resume", method: "POST",
                                           body: ["acknowledged": true])
            message = "Entries re-enabled after review"
        }
    }

    @MainActor
    func proposeOrder() async {
        busy = true
        orderNoticeIsError = false
        orderNotice = "Checking the trading window, market data, broker account, and risk limits…"
        defer { busy = false }
        do {
            let result = try await request("/orders/propose", method: "POST", body: [:])
            orders = try await orderList()
            orderNotice = text(result, "status", fallback: "Order proposal prepared")
            message = orderNotice
        } catch {
            orderNoticeIsError = true
            orderNotice = error.localizedDescription
            message = orderNotice
        }
    }

    @MainActor
    func approveOrder(_ id: String) async {
        busy = true
        orderNoticeIsError = false
        orderNotice = "Checking the proposal again before sending it to Alpaca…"
        defer { busy = false }
        do {
            let result = try await request("/orders/approve", method: "POST", body: ["id": id])
            orders = try await orderList()
            orderNotice = text(result, "status", fallback: "Broker order submitted")
            message = orderNotice
        } catch {
            orderNoticeIsError = true
            orderNotice = error.localizedDescription
            message = orderNotice
        }
    }

    @MainActor
    func loadFidelitySignal() async {
        await perform {
            fidelitySignal = try await request("/fidelity/signal")
            message = text(fidelitySignal, "status")
        }
    }

    @MainActor
    func loadBrokerSnapshot() async {
        await perform {
            brokerSnapshot = try await request("/broker/snapshot", method: "POST", body: [:])
            message = "Broker account snapshot loaded"
        }
    }

    @MainActor
    private func orderList() async throws -> [[String: Any]] {
        let result = try await request("/orders")
        return result["orders"] as? [[String: Any]] ?? []
    }

    @MainActor
    func connectFidelity() async -> URL? {
        do {
            let response = try await request("/fidelity/connect", method: "POST", body: [:])
            return URL(string: text(response, "url"))
        } catch {
            message = error.localizedDescription
            return nil
        }
    }

    @MainActor
    func loadFidelity() async {
        await perform {
            fidelity = try await request("/fidelity/account")
            message = "Fidelity account information loaded through SnapTrade"
        }
    }

    @MainActor
    private func perform(_ action: () async throws -> Void) async {
        busy = true
        defer { busy = false }
        do { try await action() }
        catch { message = error.localizedDescription }
    }

    @MainActor
    private func request(_ path: String, method: String = "GET", body: [String: Any]? = nil) async throws -> [String: Any] {
        var request = URLRequest(url: base.appendingPathComponent(String(path.dropFirst())))
        request.httpMethod = method
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        if let body {
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse,
              let payload = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw BackendProblem("Local service sent an unreadable response")
        }
        guard (200..<300).contains(http.statusCode) else {
            throw BackendProblem(text(payload, "error", fallback: "Local service rejected the request"))
        }
        return payload
    }

    @MainActor
    func exportCSV(_ path: String) async throws -> String {
        var request = URLRequest(url: base.appendingPathComponent(String(path.dropFirst())))
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              let text = String(data: data, encoding: .utf8) else {
            throw BackendProblem("Could not export the local audit")
        }
        return text
    }

    deinit { process?.terminate() }
}

struct BackendProblem: LocalizedError {
    let description: String
    init(_ description: String) { self.description = description }
    var errorDescription: String? { description }
}

func object(_ value: [String: Any], _ key: String) -> [String: Any] { value[key] as? [String: Any] ?? [:] }
func text(_ value: [String: Any], _ key: String, fallback: String = "—") -> String {
    value[key] as? String ?? fallback
}
func number(_ value: [String: Any], _ key: String) -> Double? { (value[key] as? NSNumber)?.doubleValue }
func flag(_ value: [String: Any], _ key: String) -> Bool { (value[key] as? Bool) ?? false }
func dollars(_ value: Double?) -> String {
    value?.formatted(.currency(code: "USD").precision(.fractionLength(0))) ?? "—"
}
func percent(_ value: Double?) -> String { value?.formatted(.percent.precision(.fractionLength(1))) ?? "—" }
