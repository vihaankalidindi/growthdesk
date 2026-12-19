import AppKit
import Foundation
import SwiftUI
import UserNotifications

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
    @Published var orderCheck: [String: Any] = [:]
    @Published var brokerSnapshot: [String: Any] = [:]
    @Published var brokerKeyStatus: [String: Any] = [:]
    @Published var paperConnection: [String: Any] = [:]
    @Published var brokerNotice = ""
    @Published var forwardSummary: [String: Any] = [:]
    @Published var forwardReport: [String: Any] = [:]
    @Published var ollamaStatus: [String: Any] = [:]
    @Published var ollamaResult: [String: Any] = [:]
    @Published var modelNotes: [[String: Any]] = []
    @Published var modelNoteNotice = ""
    @Published var feedStatus: [String: Any] = [:]
    @Published var scenario: [String: Any] = [:]
    @Published var stockResearch: [String: Any] = [:]
    @Published var marketResearch: [String: Any] = [:]
    @Published var marketResearchNotice = ""
    @Published var marketResearchBusy = false
    @Published var quickView: [String: Any] = [:]
    @Published var quickNotice = ""
    @Published var quickBusy = false
    @Published var localAINotice = ""
    @Published var scenarioNotice = ""
    @Published var scenarioIsError = false
    @Published var stockNotice = ""
    @Published var stockBusy = false
    @Published var manualHoldings: [[String: Any]] = []
    @Published var manualHoldingsRisk: [String: Any] = [:]
    @Published var manualHoldingsNotice = ""
    @Published var manualHoldingsBusy = false
    @Published var ollamaNotice = ""
    @Published var ollamaBusy = false
    @Published var pendingAIQuestion = ""
    @Published var pendingAISections: [String] = []
    @Published var message = "Starting local service…"
    @Published var orderNotice = ""
    @Published var orderNoticeIsError = false
    @Published var busy = false
    @Published var connected = false

    @Published private(set) var startupFailed = false
    @Published private(set) var advisorURL: URL?
    @Published var monitoring: [String: Any] = [:]

    let localToken = UUID().uuidString + UUID().uuidString
    private var process: Process?
    private var base: URL?
    private var monitorTask: Task<Void, Never>?
    private var startupDirectory: URL?
    private var supportDirectory: URL?
    private let smokePath = ProcessInfo.processInfo.environment["GROWTHDESK_MAC_SMOKE_DIR"]
    var isSmokeTest: Bool { smokePath != nil }
    private lazy var session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.connectionProxyDictionary = [:]
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        return URLSession(configuration: configuration, delegate: LocalSessionDelegate(), delegateQueue: nil)
    }()

    @MainActor
    func start() {
        guard process == nil else { return }
        startupFailed = false
        connected = false
        base = nil
        advisorURL = nil
        message = "Starting local service…"
        let manager = FileManager.default
        let sourceBackend = bundledBackend()
        let userSupport = manager.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let baseDirectory = smokePath.map { URL(fileURLWithPath: $0, isDirectory: true) } ?? userSupport
        let support = baseDirectory.appendingPathComponent("GrowthDesk", isDirectory: true)
        let advisor = baseDirectory.appendingPathComponent("GrowthDeskAdvisor", isDirectory: true)
        let reportDir = support.appendingPathComponent("reports", isDirectory: true)
        do {
            try manager.createDirectory(at: support, withIntermediateDirectories: true,
                                        attributes: [.posixPermissions: 0o700])
            supportDirectory = support
            if !manager.fileExists(atPath: reportDir.path) {
                try manager.copyItem(at: sourceBackend.appendingPathComponent("reports"), to: reportDir)
            }
            let launchDir = manager.temporaryDirectory.appendingPathComponent("GrowthDesk-" + UUID().uuidString)
            try manager.createDirectory(at: launchDir, withIntermediateDirectories: false,
                                        attributes: [.posixPermissions: 0o700])
            startupDirectory = launchDir
            let ready = launchDir.appendingPathComponent("ready.json")
            let errors = launchDir.appendingPathComponent("service.log")
            guard manager.createFile(atPath: errors.path, contents: nil, attributes: [.posixPermissions: 0o600]) else {
                throw BackendProblem("Could not create the local startup log")
            }
            let output = try FileHandle(forWritingTo: errors)
            let child = Process()
            let bundledService = Bundle.main.resourceURL?.appendingPathComponent("Service/GrowthDeskService")
            let appVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1.0.0"
            let bundled = bundledService.map { manager.isExecutableFile(atPath: $0.path) } ?? false
            var args = ["--port", "0", "--data-dir", support.path, "--report-dir", reportDir.path,
                        "--advisor-data-dir", advisor.path, "--ready-file", ready.path,
                        "--parent-pid", String(ProcessInfo.processInfo.processIdentifier)]
            var environment = ProcessInfo.processInfo.environment
            if let bundledService, bundled {
                child.executableURL = bundledService
            } else {
                guard let python = findPython() else {
                    throw BackendProblem("The service is missing. Install GrowthDesk from the Mac package, or set up the source environment in the README.")
                }
                child.executableURL = URL(fileURLWithPath: python)
                args.insert(contentsOf: ["-m", "growthdesk.server"], at: 0)
                let advisorSource = sourceBackend.deletingLastPathComponent().appendingPathComponent("advisor")
                environment["PYTHONPATH"] = sourceBackend.path + ":" + advisorSource.path
            }
            child.arguments = args
            environment["GROWTHDESK_LOCAL_TOKEN"] = localToken
            child.environment = environment
            child.standardOutput = output
            child.standardError = output
            try child.run()
            try? output.close()
            process = child
            child.terminationHandler = { [weak self, weak child] _ in
                Task { @MainActor in
                    guard let self, self.process === child else { return }
                    self.process = nil
                    self.connected = false
                    self.startupFailed = true
                    self.monitorTask?.cancel()
                    self.message = self.launchProblem(errors)
                }
            }
            Task { @MainActor in
                for _ in 0..<120 {
                    if process !== child || !child.isRunning { return }
                    if let data = try? Data(contentsOf: ready),
                       let hello = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
                       let port = hello["port"] as? Int, let advisorPort = hello["advisor_port"] as? Int {
                        guard text(hello, "version") == appVersion else {
                            stop()
                            startupFailed = true
                            message = "The app and bundled service have different versions. Reinstall GrowthDesk."
                            return
                        }
                        base = URL(string: "http://127.0.0.1:\(port)")
                        advisorURL = URL(string: "http://127.0.0.1:\(advisorPort)/")
                        do {
                            try await refresh()
                            if !isSmokeTest {
                                do { try await syncKeychainSecrets() }
                                catch { brokerNotice = error.localizedDescription }
                            }
                            message = text(hello, "upgrade", fallback: "").isEmpty
                                ? "GrowthDesk \(appVersion) · ready" : text(hello, "upgrade")
                            if isSmokeTest {
                                try data.write(to: baseDirectory.appendingPathComponent("ready.json"), options: .atomic)
                            } else {
                                startMonitoringUI()
                            }
                            return
                        } catch {
                            message = "Opening the dashboard. \(error.localizedDescription)"
                        }
                    }
                    try? await Task.sleep(for: .milliseconds(250))
                }
                stop()
                startupFailed = true
                message = "The local service did not become ready. Click Retry to start it again."
            }
        } catch {
            startupFailed = true
            message = "Could not start GrowthDesk. \(error.localizedDescription)"
        }
    }

    private func launchProblem(_ log: URL) -> String {
        let contents = (try? String(contentsOf: log, encoding: .utf8)) ?? ""
        for prefix in ["An older GrowthDesk service", "Another GrowthDesk window", "Portfolio Advisor service"] {
            if let line = contents.split(separator: "\n").first(where: { $0.hasPrefix(prefix) }) {
                return String(line)
            }
        }
        return "GrowthDesk's local service stopped. Click Retry. If it repeats, reopen GrowthDesk from Applications."
    }

    @MainActor
    func stop() {
        monitorTask?.cancel()
        let child = process
        process = nil
        if child?.isRunning == true { child?.terminate() }
        if let startupDirectory {
            try? FileManager.default.removeItem(at: startupDirectory)
            self.startupDirectory = nil
        }
        connected = false
    }

    @MainActor
    private func startMonitoringUI() {
        monitorTask?.cancel()
        monitorTask = Task { @MainActor [weak self] in
            var known: Int?
            while !Task.isCancelled {
                if let self {
                    do {
                        let snapshot = try await self.request("/monitor/status")
                        self.monitoring = snapshot
                        let events = snapshot["events"] as? [[String: Any]] ?? []
                        if let known, flag(snapshot, "enabled") {
                            for event in events.reversed() where (event["id"] as? Int ?? 0) > known {
                                let content = UNMutableNotificationContent()
                                content.title = text(event, "title")
                                content.body = "Open GrowthDesk and check Monitoring for details."
                                try? await UNUserNotificationCenter.current().add(UNNotificationRequest(
                                    identifier: "growthdesk-" + String(event["id"] as? Int ?? 0), content: content, trigger: nil))
                            }
                        }
                        known = max(known ?? 0, events.first?["id"] as? Int ?? 0)
                        self.riskStatus = try await self.request("/risk/status")
                        self.gate = try await self.request("/gate")
                        self.orders = try await self.orderList()
                        self.forwardSummary = try await self.request("/monitor/summary")
                    } catch {
                        self.monitoring["message"] = "Could not read monitoring status. \(error.localizedDescription)"
                    }
                }
                try? await Task.sleep(for: .seconds(10))
            }
        }
    }

    @MainActor
    func setMonitorEnabled(_ enabled: Bool) async {
        await update("monitor_enabled", enabled)
        if enabled && flag(settings, "monitor_enabled") {
            let allowed = (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert])) ?? false
            if !allowed { message = "Monitoring is on. Review alerts in the app or allow notifications in System Settings." }
        }
    }

    @MainActor
    func checkMonitoring() async {
        await perform {
            monitoring = try await request("/monitor/check", method: "POST", body: [:])
            riskStatus = try await request("/risk/status")
            message = text(monitoring, "message")
        }
    }

    @MainActor
    func saveGatewayCertificate(_ url: URL) {
        do {
            guard let supportDirectory else { throw BackendProblem("Open GrowthDesk first") }
            let pem = try Data(contentsOf: url)
            guard pem.count <= 64_000, let contents = String(data: pem, encoding: .utf8),
                  contents.contains("-----BEGIN CERTIFICATE-----"), !contents.contains("PRIVATE KEY-----") else {
                throw BackendProblem("Choose the public PEM certificate exported from your local Gateway.")
            }
            try pem.write(to: supportDirectory.appendingPathComponent("ibkr-gateway.pem"), options: .atomic)
            message = "IBKR Gateway certificate saved. Test the local paper connection from Positions."
        } catch { message = error.localizedDescription }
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
            if path == "broker" || path == "mode" {
                brokerSnapshot = [:]
                orderNotice = ""
                orderCheck = [:]
            }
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
    func runPaper(confirmReset: Bool, strategy: String) async {
        await perform {
            paper = try await request("/paper/replay", method: "POST",
                                      body: ["confirm_reset": confirmReset, "strategy": strategy])
            paperDetail = try await request("/paper/detail")
            message = flag(paper, "same_data_as_previous")
                ? "Replay completed. The same historical dates produced the same result."
                : "Historical replay completed through \(text(paper, "end"))"
        }
    }

    @MainActor
    func loadOrderCheck() async {
        do {
            orderCheck = try await request("/orders/check")
            orders = try await orderList()
        } catch {
            orderCheck = ["headline": "Could not check the current rule",
                          "reasons": [error.localizedDescription]]
        }
    }

    @MainActor
    func syncPaper() async {
        await perform {
            try await syncKeychainSecrets()
            let result = try await request("/paper/sync", method: "POST", body: [:])
            gate = object(result, "forward_gate")
            riskStatus = object(result, "risk")
            forwardSummary = try await request("/monitor/summary")
            forwardReport = [:]
            orders = try await orderList()
            message = text(result, "mark_message")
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
            try await syncKeychainSecrets()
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
    func proposeOrder(strategy: String) async {
        busy = true
        orderNoticeIsError = false
        orderNotice = "Checking the trading window, market data, broker account, and risk limits…"
        defer { busy = false }
        do {
            try await syncKeychainSecrets()
            let result = try await request("/orders/propose", method: "POST", body: ["strategy": strategy])
            orders = try await orderList()
            orderNotice = text(result, "status", fallback: "Order proposal prepared")
            message = orderNotice
        } catch {
            let reason = error.localizedDescription
            orderNoticeIsError = !(reason.contains("targets cash") ||
                                   reason.contains("New entries require an open US trading session"))
            orderNotice = "No proposal: " + reason
            message = orderNotice
        }
        await loadOrderCheck()
    }

    @MainActor
    func approveOrder(_ id: String) async {
        busy = true
        orderNoticeIsError = false
        orderNotice = "Checking the proposal again before sending it to Alpaca…"
        defer { busy = false }
        do {
            try await syncKeychainSecrets()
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
    func discardOrder(_ id: String) async {
        await perform {
            _ = try await request("/orders/discard", method: "POST", body: ["id": id])
            orders = try await orderList()
            message = "Unsent proposal discarded"
        }
    }

    @MainActor
    func reviewUnknownOrder(_ id: String) async {
        await perform {
            try await syncKeychainSecrets()
            let result = try await request("/orders/review-unknown", method: "POST",
                                           body: ["id": id, "reviewed": true])
            orders = try await orderList()
            orderNotice = text(result, "message")
            orderNoticeIsError = false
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
            try await syncKeychainSecrets()
            brokerSnapshot = try await request("/broker/snapshot", method: "POST", body: [:])
            message = "Broker account snapshot loaded"
        }
    }

    @MainActor
    func checkOllama() async {
        ollamaNotice = "Checking local Ollama…"
        do {
            ollamaStatus = try await request("/ollama/status")
            ollamaNotice = text(ollamaStatus, "message")
        } catch {
            ollamaStatus = [:]
            ollamaNotice = error.localizedDescription
        }
    }

    @MainActor
    func loadLocalAI() async {
        do {
            feedStatus = try await request("/feeds")
            scenario = try await request("/scenario")
            stockResearch = try await request("/stocks")
            marketResearch = try await request("/market-research")
            quickView = try await request("/market-research/quick")
            let notes = try await request("/ollama/notes")
            modelNotes = notes["notes"] as? [[String: Any]] ?? []
        } catch {
            localAINotice = error.localizedDescription
        }
        await loadManualHoldings()
        await checkOllama()
    }

    @MainActor
    func loadFeeds() async {
        do {
            feedStatus = try await request("/feeds")
        } catch {
            localAINotice = error.localizedDescription
        }
    }

    @MainActor
    func setFeedSources(_ sources: [String]) async {
        do {
            let response = try await request("/settings", method: "POST",
                                             body: ["path": "ai_sources", "value": sources])
            settings = object(response, "settings")
            feedStatus = try await request("/feeds")
            localAINotice = text(response, "reason")
        } catch {
            localAINotice = error.localizedDescription
        }
    }

    @MainActor
    func setFeedAutoRefresh(_ enabled: Bool) async {
        do {
            let response = try await request("/settings", method: "POST",
                                             body: ["path": "ai_auto_refresh", "value": enabled])
            settings = object(response, "settings")
            feedStatus = try await request("/feeds")
            localAINotice = text(response, "reason")
        } catch {
            localAINotice = error.localizedDescription
        }
    }

    @MainActor
    func refreshFeeds() async {
        localAINotice = "Checking selected public feeds…"
        do {
            feedStatus = try await request("/feeds/refresh", method: "POST", body: [:])
            localAINotice = "Selected feeds checked. Individual source errors appear below."
        } catch {
            localAINotice = error.localizedDescription
        }
    }

    @MainActor
    func runScenario(_ symbol: String) async {
        scenarioIsError = false
        scenarioNotice = "Loading history and running 500 local scenarios…"
        do {
            do { try await syncKeychainSecrets() }
            catch { brokerNotice = error.localizedDescription }
            scenario = try await request("/scenario/run", method: "POST", body: ["symbol": symbol])
            scenarioNotice = "Historical scenarios finished. No trade was proposed or placed."
        } catch {
            scenarioIsError = true
            scenarioNotice = error.localizedDescription
        }
    }

    @MainActor
    @discardableResult
    func saveStockWatchlist(_ symbols: [String]) async -> Bool {
        do {
            let response = try await request("/settings", method: "POST",
                                             body: ["path": "stock_watchlist", "value": symbols])
            settings = object(response, "settings")
            stockResearch = try await request("/stocks")
            stockNotice = "Saved \(symbols.count) tickers on this Mac. Run the comparison when ready."
            return true
        } catch {
            stockNotice = error.localizedDescription
            return false
        }
    }

    @MainActor
    func compareStockWatchlist() async {
        let symbols = settings["stock_watchlist"] as? [String] ?? []
        guard !symbols.isEmpty else {
            stockNotice = "Add at least one ticker first."
            return
        }
        stockBusy = true
        stockNotice = "Loading public daily history and comparing the same 500 paths…"
        defer { stockBusy = false }
        do {
            stockResearch = try await request("/stocks/compare", method: "POST", body: [:])
            stockNotice = "Compared \(symbols.count) tickers. Research only; no order was created."
        } catch {
            stockNotice = error.localizedDescription
        }
    }

    @MainActor
    func refreshMarketResearch() async {
        marketResearchBusy = true
        marketResearchNotice = "Refreshing dated quotes, distributions, and filed earnings…"
        defer { marketResearchBusy = false }
        do {
            do { try await syncKeychainSecrets() }
            catch { brokerNotice = error.localizedDescription }
            marketResearch = try await request("/market-research/refresh", method: "POST", body: [:])
            marketResearchNotice = "Research refreshed. Check each source and time below before acting."
        } catch {
            marketResearchNotice = error.localizedDescription
        }
    }

    @MainActor
    func assessQuickView(amount: String, focusSymbol: String) async {
        guard let dollars = Double(amount), dollars >= 0.01, dollars <= 1_000_000,
              dollars.isFinite else {
            quickNotice = "Enter an amount from $0.01 to $1,000,000."
            return
        }
        quickBusy = true
        quickView = [:]
        quickNotice = "Checking your portfolio and the latest available research…"
        defer { quickBusy = false }
        do {
            do { try await syncKeychainSecrets() }
            catch { brokerNotice = error.localizedDescription }
            quickView = try await request("/market-research/quick", method: "POST",
                                          body: ["amount": dollars,
                                                 "focus_symbol": focusSymbol.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()])
            marketResearch = try await request("/market-research")
            quickNotice = "Ready. No order was placed."
        } catch {
            quickNotice = error.localizedDescription
        }
    }

    @MainActor
    func loadManualHoldings() async {
        do {
            let response = try await request("/holdings/manual")
            manualHoldings = response["holdings"] as? [[String: Any]] ?? []
            settings = try await request("/settings")
            manualHoldingsRisk = try await request("/holdings/manual/risk")
        } catch {
            manualHoldingsNotice = error.localizedDescription
        }
    }

    @MainActor
    func addManualHolding(symbol: String, quantity: String, acquiredOn: String) async -> Bool {
        manualHoldingsBusy = true
        defer { manualHoldingsBusy = false }
        do {
            _ = try await request("/holdings/manual/add", method: "POST",
                                  body: ["symbol": symbol.uppercased().trimmingCharacters(in: .whitespacesAndNewlines),
                                         "quantity": quantity.trimmingCharacters(in: .whitespacesAndNewlines),
                                         "acquired_on": acquiredOn.trimmingCharacters(in: .whitespacesAndNewlines)])
            await loadManualHoldings()
            manualHoldingsNotice = "Saved privately on this Mac. Ollama receives them only if you select My shares and click Ask."
            return true
        } catch {
            manualHoldingsNotice = error.localizedDescription
            return false
        }
    }

    @MainActor
    func removeManualHolding(_ id: String) async {
        manualHoldingsBusy = true
        defer { manualHoldingsBusy = false }
        do {
            _ = try await request("/holdings/manual/remove", method: "POST", body: ["id": id])
            await loadManualHoldings()
            manualHoldingsNotice = "Manual holding removed."
        } catch {
            manualHoldingsNotice = error.localizedDescription
        }
    }

    @MainActor
    func saveManualCash(_ amount: Double) async {
        do {
            let response = try await request("/settings", method: "POST",
                                             body: ["path": "manual_cash", "value": amount])
            settings = object(response, "settings")
            manualHoldingsRisk = try await request("/holdings/manual/risk")
            manualHoldingsNotice = "Available cash saved locally."
        } catch {
            manualHoldingsNotice = error.localizedDescription
        }
    }

    @MainActor
    func setManualPortfolioComplete(_ complete: Bool) async {
        do {
            let response = try await request("/settings", method: "POST",
                                             body: ["path": "manual_portfolio_complete", "value": complete])
            settings = object(response, "settings")
            manualHoldingsRisk = try await request("/holdings/manual/risk")
            manualHoldingsNotice = complete ? "Manual position list marked complete." :
                                               "Manual position list marked incomplete."
        } catch {
            manualHoldingsNotice = error.localizedDescription
        }
    }

    @MainActor
    func refreshManualHoldingsRisk() async {
        manualHoldingsBusy = true
        manualHoldingsNotice = "Refreshing public quotes and research for your entered tickers…"
        defer { manualHoldingsBusy = false }
        do {
            manualHoldingsRisk = try await request("/holdings/manual/refresh-risk", method: "POST", body: [:])
            marketResearch = try await request("/market-research")
            manualHoldingsNotice = "Exposure estimate refreshed. Compare it with Fidelity before acting."
        } catch {
            manualHoldingsNotice = error.localizedDescription
        }
    }

    @MainActor
    func configureOllamaLocalOnly() async {
        do {
            let response = try await request("/ollama/configure-local-only", method: "POST", body: [:])
            ollamaNotice = text(response, "message")
        } catch {
            ollamaNotice = error.localizedDescription
        }
    }

    @MainActor
    func askOllama(model: String, question: String, sections: [String] = []) async {
        ollamaBusy = true
        ollamaResult = [:]
        ollamaNotice = "The local model is answering…"
        defer { ollamaBusy = false }
        do {
            var body: [String: Any] = ["model": model, "question": question]
            if !sections.isEmpty {
                ollamaNotice = "Loading only the selected data for this question…"
                let prepared = try await request("/ollama/prepare", method: "POST",
                                                 body: ["sections": sections, "include_preview": false])
                body["share_id"] = text(prepared, "id")
            }
            let started = try await request("/ollama/ask", method: "POST", body: body)
            let id = text(started, "id")
            for _ in 0..<120 {
                try await Task.sleep(nanoseconds: 1_000_000_000)
                let result = try await request("/ollama/result")
                guard text(result, "id") == id else { continue }
                ollamaResult = result
                switch text(result, "status") {
                case "done":
                    ollamaNotice = "Answered by \(model) on this Mac"
                    return
                case "error":
                    ollamaNotice = text(result, "error", fallback: "The local model could not answer")
                    return
                default: break
                }
            }
            ollamaNotice = "The model is still working. Use Check answer to see the result."
        } catch {
            ollamaNotice = error.localizedDescription
        }
    }

    @MainActor
    func checkOllamaAnswer() async {
        do {
            ollamaResult = try await request("/ollama/result")
            if text(ollamaResult, "status") == "error" {
                ollamaNotice = text(ollamaResult, "error")
            } else if text(ollamaResult, "status") == "working" {
                ollamaNotice = "The local model is still answering…"
            } else if text(ollamaResult, "status") == "done" {
                ollamaNotice = "Local model answer ready"
            }
        } catch {
            ollamaNotice = error.localizedDescription
        }
    }

    @MainActor
    func saveOllamaNote() async {
        do {
            _ = try await request("/ollama/notes/save", method: "POST", body: [:])
            let response = try await request("/ollama/notes")
            modelNotes = response["notes"] as? [[String: Any]] ?? []
            modelNoteNotice = "Saved the first 1,200 characters as a local research note. The trading rules did not change."
        } catch {
            modelNoteNotice = error.localizedDescription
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
            try await syncKeychainSecrets()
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
            try await syncKeychainSecrets()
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
    func syncKeychainSecrets() async throws {
        let services = ["GrowthDesk.AlpacaPaper.Key", "GrowthDesk.AlpacaPaper.Secret",
                        "GrowthDesk.AlpacaLive.Key", "GrowthDesk.AlpacaLive.Secret",
                        "GrowthDesk.SnapTrade.ClientId", "GrowthDesk.SnapTrade.ConsumerKey"]
        var values: [String: String] = [:]
        for service in services {
            if let secret = try KeychainVault.read(service: service) {
                values[service] = secret
            }
        }
        brokerKeyStatus = try await request("/broker/keys", method: "POST", body: ["values": values])
        let available = brokerKeyStatus["available"] as? [String] ?? []
        brokerNotice = (available.contains("GrowthDesk.AlpacaPaper.Key") &&
                        available.contains("GrowthDesk.AlpacaPaper.Secret"))
            ? "Paper key ID and secret are available to the local service. Use Test paper connection to check Alpaca."
            : "Save both Alpaca paper keys, then test the connection."
    }

    @MainActor
    func refreshKeychainSecrets() async {
        do { try await syncKeychainSecrets() }
        catch { brokerNotice = error.localizedDescription }
    }

    @MainActor
    func checkPaperConnection() async {
        paperConnection = [:]
        brokerNotice = "Checking the Alpaca paper account and market-data endpoints…"
        do {
            try await syncKeychainSecrets()
            paperConnection = try await request("/broker/check-paper", method: "POST", body: [:])
            let checks = object(paperConnection, "checks")
            brokerNotice = (flag(object(checks, "account"), "connected") &&
                            flag(object(checks, "market_data"), "connected"))
                ? "Paper account and market data both connected."
                : "A connection check failed. Read the two results below."
        } catch {
            brokerNotice = error.localizedDescription
        }
    }

    @MainActor
    private func request(_ path: String, method: String = "GET", body: [String: Any]? = nil) async throws -> [String: Any] {
        guard let base else { throw BackendProblem("GrowthDesk is still connecting to its local service") }
        var request = URLRequest(url: base.appendingPathComponent(String(path.dropFirst())))
        request.timeoutInterval = 120
        request.httpMethod = method
        request.setValue("Bearer " + localToken, forHTTPHeaderField: "Authorization")
        if let body {
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse,
              let payload = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw BackendProblem("Local service sent an unreadable response")
        }
        guard (200..<300).contains(http.statusCode) else {
            throw BackendProblem(text(payload, "error", fallback: text(payload, "reason", fallback: "Local service rejected the request")))
        }
        return payload
    }

    @MainActor
    func exportCSV(_ path: String) async throws -> String {
        guard let base else { throw BackendProblem("GrowthDesk is still connecting to its local service") }
        var request = URLRequest(url: base.appendingPathComponent(String(path.dropFirst())))
        request.setValue("Bearer " + localToken, forHTTPHeaderField: "Authorization")
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              let text = String(data: data, encoding: .utf8) else {
            throw BackendProblem("Could not export the local audit")
        }
        return text
    }

    deinit {
        if process?.isRunning == true { process?.terminate() }
    }
}

private final class LocalSessionDelegate: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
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
func number(_ value: [String: Any], _ key: String) -> Double? {
    let amount = (value[key] as? NSNumber)?.doubleValue ?? (value[key] as? String).flatMap(Double.init)
    return amount.map { $0.isFinite } == true ? amount : nil
}
func flag(_ value: [String: Any], _ key: String) -> Bool { (value[key] as? Bool) ?? false }
func dollars(_ value: Double?) -> String {
    value?.formatted(.currency(code: "USD").precision(.fractionLength(0))) ?? "—"
}
func sharePrice(_ value: Double?, currency: String = "USD") -> String {
    value?.formatted(.currency(code: currency).precision(.fractionLength(2))) ?? "—"
}
func percent(_ value: Double?) -> String { value?.formatted(.percent.precision(.fractionLength(1))) ?? "—" }
func metricNumber(_ value: Double?, digits: Int = 2) -> String {
    value?.formatted(.number.precision(.fractionLength(digits))) ?? "—"
}

func smokeLog(_ line: String) {
    if ProcessInfo.processInfo.environment["GROWTHDESK_MAC_SMOKE_DIR"] != nil {
        FileHandle.standardError.write(Data((line + "\n").utf8))
    }
}
