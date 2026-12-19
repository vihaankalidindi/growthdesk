import AppKit
import Charts
import Security
import SwiftUI

enum DeskPage: String, CaseIterable {
    case localAI = "Local AI"
    case guide = "Guide"
    case overview = "Overview"
    case advisor = "Portfolio Advisor"
    case monitor = "Monitoring"
    case paper = "Paper trading"
    case positions = "Positions"
    case orders = "Orders"
    case strategies = "Strategies"
    case risk = "Risk & controls"
    case brokers = "Brokers"
    case journal = "Journal"

    var icon: String {
        switch self {
        case .overview: "square.grid.2x2"
        case .advisor: "chart.pie"
        case .monitor: "bell"
        case .paper: "chart.xyaxis.line"
        case .positions: "square.stack.3d.up"
        case .orders: "ticket"
        case .strategies: "line.3.horizontal.decrease.circle"
        case .risk: "shield.lefthalf.filled"
        case .brokers: "building.columns"
        case .journal: "list.bullet.rectangle"
        case .localAI: "cpu"
        case .guide: "book.closed"
        }
    }
}

private enum Palette {
    static let background = Color(red: 0.045, green: 0.072, blue: 0.085)
    static let panel = Color(red: 0.075, green: 0.11, blue: 0.13)
    static let mint = Color(red: 0.39, green: 0.85, blue: 0.73)
    static let orange = Color(red: 0.95, green: 0.67, blue: 0.38)
    static let purple = Color(red: 0.70, green: 0.63, blue: 1.0)
}

private struct DeskCard<Content: View>: View {
    @ViewBuilder let content: () -> Content
    var body: some View {
        VStack(alignment: .leading, spacing: 14, content: content)
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Palette.panel, in: RoundedRectangle(cornerRadius: 12))
            .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(.white.opacity(0.09)) }
    }
}

private struct ChartPoint: Identifiable {
    let id: Int
    let date: String
    let equity: Double
    let drawdown: Double
}

private struct MetricTile: View {
    let title: String
    let value: String
    let icon: String
    @State private var showingHelp = false

    var body: some View {
        Button { showingHelp = true } label: {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Label(title, systemImage: icon).foregroundStyle(.secondary)
                    Spacer()
                    Image(systemName: "questionmark.circle").foregroundStyle(.secondary)
                }.font(.callout)
                Text(value).font(.system(size: 23, weight: .medium, design: .rounded))
                    .monospacedDigit().foregroundStyle(.primary)
            }
            .padding(20).frame(maxWidth: .infinity, alignment: .leading)
            .background(Palette.panel, in: RoundedRectangle(cornerRadius: 12))
            .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(.white.opacity(0.09)) }
        }
        .buttonStyle(.plain)
        .popover(isPresented: $showingHelp) {
            VStack(alignment: .leading, spacing: 10) {
                Text(title).font(.headline)
                Text(MetricTile.explanation(title)).font(.callout)
                Text(MetricTile.decisionUse(title)).font(.callout).foregroundStyle(.secondary)
                Text("One number cannot prove a strategy will work next time.")
                    .font(.caption).foregroundStyle(Palette.orange)
            }
            .padding(18).frame(width: 330, alignment: .leading)
        }
        .accessibilityLabel("\(title): \(value). Click for explanation")
    }

    private static func explanation(_ title: String) -> String {
        switch title {
        case "Net Sharpe": return "Annualized return divided by the variability of returns, after modeled trading costs. Higher means more return for the volatility taken; a negative value means the strategy lost on average."
        case "Net Sortino": return "Like Sharpe, but counts harmful downside volatility instead of all volatility. Higher can be better, but a few quiet months can make it look deceptively strong."
        case "Profit factor": return "Total profit from completed winning trades divided by total losses from completed losing trades. Above 1 means past wins exceeded past losses; it says nothing about open positions."
        case "Max drawdown": return "The largest fall from an earlier account peak to a later low during the measured period. It shows how deep a loss you would have had to endure."
        case "Win rate": return "The share of completed trades that made money. A high win rate can still lose overall if losing trades are much larger."
        case "CAGR": return "The annual growth rate that would produce the same start-to-end return if it were steady. Actual returns were not steady."
        case "Return": return "The total change over this period after modeled costs. Compare it with SPY over the same dates and with the drawdown required to earn it."
        case "Ending equity": return "The simulated account value at the end of the historical replay. It is not a live balance or a forecast."
        case "Research data": return "The latest historical market date cached for research. A recent date does not mean a live quote is available."
        case "Forward paper days": return "Distinct completed trading days observed from the Alpaca paper account. Historical replay days do not count."
        case "Forward paper trades": return "Confirmed GrowthDesk Alpaca paper fills. Proposals and unfilled submissions do not count."
        case "Trades": return "Number of completed sale events in the historical test. A small count makes the other metrics less reliable."
        case "Average hold": return "Average number of trading sessions between entry and completed exit in the historical test."
        default: return "A summary of observed or simulated performance for the displayed period."
        }
    }

    private static func decisionUse(_ title: String) -> String {
        switch title {
        case "Net Sharpe", "Net Sortino": return "GrowthDesk checks risk-adjusted performance alongside drawdown and later-period results before admitting a strategy to paper. The model can explain it, but cannot change the admission rule."
        case "Profit factor", "Win rate": return "Read this together with average win versus loss, drawdown, and number of trades. GrowthDesk does not select a trade from this figure alone."
        case "Max drawdown": return "Compare the loss with your comfort level. GrowthDesk's separate drawdown kill switch uses actual account equity, not this backtest number."
        default: return "Use it as context with the data dates, costs, out-of-sample test, and risk limits."
        }
    }
}

struct TradingDashboard: View {
    @ObservedObject var backend: AppBackend
    @AppStorage("GrowthDeskHasSeenGuide") private var hasSeenGuide = false
    @AppStorage("GrowthDeskCurrentPage") private var page = DeskPage.localAI
    @AppStorage("GrowthDeskGuideSection") private var guideSection = "Start paper trading"
    @State private var confirmReplay = false
    @AppStorage("GrowthDeskOrderStrategy") private var orderStrategy = "dual_momentum"
    @AppStorage("GrowthDeskReplayStrategy") private var replayStrategy = "dual_momentum"
    @State private var smokeVisited: Set<DeskPage> = []
    @State private var advisorChecked = false
    @AppStorage("GrowthDeskLiveCapitalDraft") private var liveCapital = ""
    @AppStorage("GrowthDeskMaxLossDraft") private var maxLoss = ""
    @AppStorage("GrowthDeskIBKRAccountDraft") private var ibkrAccount = ""
    @AppStorage("GrowthDeskHoldingTickerDraft") private var holdingTicker = ""
    @AppStorage("GrowthDeskHoldingSharesDraft") private var holdingShares = ""
    @AppStorage("GrowthDeskHoldingDateDraft") private var holdingDate = ""
    @AppStorage("GrowthDeskCashDraft") private var manualCashInput = ""
    @State private var holdingToRemove = ""
    @State private var confirmHoldingRemoval = false
    @State private var confirmOrderReview = false
    @State private var reviewedOrderID = ""
    @State private var budgetNotice = ""

    var body: some View {
        GeometryReader { geometry in
            if geometry.size.width < 1000 {
                VStack(spacing: 0) {
                    compactNavigation
                    Divider()
                    mainContent
                }
            } else {
                HStack(spacing: 0) {
                    sidebar
                    Divider()
                    mainContent
                }
            }
        }
            .onAppear {
                if !hasSeenGuide {
                    page = .guide
                    hasSeenGuide = true
                }
            }
            .background(Palette.background)
            .tint(Palette.mint)
            .task(id: backend.connected) {
                if backend.connected && backend.isSmokeTest { await checkPackagedWindow() }
            }
            .confirmationDialog("Replace historical paper replay?", isPresented: $confirmReplay) {
                Button("Reset and run replay", role: .destructive) {
                    Task { await backend.runPaper(confirmReset: true, strategy: replayStrategy) }
                }
            } message: {
                Text("The prior paper account and fills remain in the audit history. A new replay starts at the beginning of the selected dates.")
            }
            .confirmationDialog("Remove this manually entered holding?", isPresented: $confirmHoldingRemoval) {
                Button("Remove holding", role: .destructive) {
                    Task { await backend.removeManualHolding(holdingToRemove) }
                }
            } message: {
                Text("This only removes the entry from GrowthDesk. It does not place a broker order.")
            }
            .confirmationDialog("Did you check this order at the broker?", isPresented: $confirmOrderReview) {
                Button("I checked the order and positions") { Task { await backend.reviewUnknownOrder(reviewedOrderID) } }
            } message: {
                Text("Use the client order ID to check for the order and any fills. GrowthDesk verifies that the broker reports no working order or matching position before closing this ticket locally.")
            }
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("GrowthDesk", systemImage: "chart.line.uptrend.xyaxis")
                .font(.system(size: 21, weight: .semibold, design: .rounded))
                .foregroundStyle(Palette.mint)
                .padding(.bottom, 20)
            ForEach(DeskPage.allCases, id: \.self) { item in
                Button { page = item } label: {
                    Label(item.rawValue, systemImage: item.icon)
                        .foregroundStyle(page == item ? Palette.mint : Color.primary.opacity(0.8))
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(10)
                        .background(page == item ? Palette.mint.opacity(0.12) : .clear,
                                    in: RoundedRectangle(cornerRadius: 8))
                }.buttonStyle(.plain)
            }
            Spacer()
            HStack {
                Circle().fill(backend.connected ? Palette.mint : Palette.orange).frame(width: 7, height: 7)
                Text(backend.connected ? "Local service" : "Disconnected")
                    .foregroundStyle(.secondary)
            }.font(.caption)
        }.padding(18).frame(width: 205).background(Palette.panel)
    }

    private var compactNavigation: some View {
        HStack {
            Label("GrowthDesk", systemImage: "chart.line.uptrend.xyaxis")
                .font(.headline).foregroundStyle(Palette.mint)
            Spacer()
            Picker("Page", selection: $page) {
                ForEach(DeskPage.allCases, id: \.self) { item in
                    Label(item.rawValue, systemImage: item.icon).tag(item)
                }
            }
            .pickerStyle(.menu)
            .frame(width: 220)
        }
        .padding(.horizontal, 20).padding(.vertical, 10)
        .background(Palette.panel)
    }

    private var mainContent: some View {
        Group {
            if backend.connected, page == .advisor, let url = backend.advisorURL {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Portfolio Advisor").font(.title2.weight(.semibold))
                    Text("Review holdings you enter manually and check public prices. Use Positions for a broker snapshot.")
                        .font(.callout).foregroundStyle(.secondary)
                    AdvisorView(url: url, token: backend.localToken,
                                onChecked: backend.isSmokeTest ? { advisorChecked = true; smokeLog("Market check responded") } : nil)
                        .id(url)
                }.padding(16).onAppear { smokeVisited.insert(.advisor) }
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 20) {
                        header
                        if !backend.connected {
                            DeskCard {
                                Text(backend.startupFailed ? "GrowthDesk could not connect" : "Opening your dashboard…")
                                    .font(.headline)
                                if backend.startupFailed { Button("Retry") { backend.start() } }
                            }
                        } else {
                            let mountedPage = page
                            VStack(alignment: .leading, spacing: 0) { pageContent }
                                .onAppear { smokeVisited.insert(mountedPage) }
                                .id(mountedPage)
                        }
                    }
                    .padding(20)
                    .frame(maxWidth: 1120)
                    .frame(maxWidth: .infinity)
                }
            }
        }.frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    @ViewBuilder private var pageContent: some View {
        switch page {
        case .overview: overview
        case .advisor: Text("Opening Portfolio Advisor…")
        case .monitor: monitorPage
        case .paper: paperPage
        case .positions: positionsPage
        case .orders: ordersPage
        case .strategies: strategyPage
        case .risk: riskPage
        case .brokers: brokersPage
        case .journal: journalPage
        case .localAI: LocalAIView(backend: backend, page: $page)
        case .guide: guidePage
        }
    }

    @MainActor private func checkPackagedWindow() async {
        guard let root = ProcessInfo.processInfo.environment["GROWTHDESK_MAC_SMOKE_DIR"] else { return }
        NSApp.activate(ignoringOtherApps: true)
        var resized = false
        for width: CGFloat in [1180, 760] {
            for _ in 0..<30 where NSApp.windows.first(where: { $0.contentView != nil && $0.canBecomeKey }) == nil {
                try? await Task.sleep(for: .milliseconds(100))
            }
            guard let window = NSApp.windows.first(where: { $0.contentView != nil && $0.canBecomeKey }) else {
                smokeLog("No application window found. Titles: \(NSApp.windows.map(\.title))")
                return
            }
            window.makeKeyAndOrderFront(nil)
            window.setContentSize(NSSize(width: width, height: 780))
            try? await Task.sleep(for: .milliseconds(200))
            let actual = window.contentView?.bounds.width ?? 0
            resized = abs(actual - width) < 40
            smokeLog("Window \(window.title) requested width \(width), observed \(actual)")
            smokeVisited.removeAll()
            for item in DeskPage.allCases {
                page = item
                for _ in 0..<50 where !smokeVisited.contains(item) {
                    try? await Task.sleep(for: .milliseconds(40))
                }
                if item == .advisor {
                    for _ in 0..<30 where !advisorChecked { try? await Task.sleep(for: .milliseconds(120)) }
                }
                smokeLog("\(item.rawValue) appeared: \(smokeVisited.contains(item))")
            }
            guard Set(DeskPage.allCases) == smokeVisited, resized else { return }
        }
        for _ in 0..<30 where !advisorChecked { try? await Task.sleep(for: .milliseconds(100)) }
        guard advisorChecked, backend.connected, flag(backend.status, "risk_tests_passed"),
              !flag(backend.gate, "live_allowed"),
              backend.research["results"] != nil else {
            smokeLog("Window checks failed. Advisor: \(advisorChecked). Connected: \(backend.connected). Risk tests: \(flag(backend.status, "risk_tests_passed")).")
            return
        }
        let report: [String: Any] = ["screens": DeskPage.allCases.map(\.rawValue),
                                     "advisor_refresh": advisorChecked, "responsive_window": resized]
        if let data = try? JSONSerialization.data(withJSONObject: report) {
            try? data.write(to: URL(fileURLWithPath: root).appendingPathComponent("window.json"), options: .atomic)
        }
    }

    private var monitorPage: some View {
        VStack(alignment: .leading, spacing: 16) {
            DeskCard {
                Toggle("Monitor broker accounts while GrowthDesk is open", isOn: Binding(
                    get: { flag(backend.settings, "monitor_enabled") },
                    set: { enabled in Task { await backend.setMonitorEnabled(enabled) } }))
                Text("Checks open orders and account equity every minute. Alerts and reports appear here. macOS notifications are optional.")
                    .font(.callout).foregroundStyle(.secondary)
                Button("Check connected brokers") { Task { await backend.checkMonitoring() } }.disabled(backend.busy)
                if let checked = backend.monitoring["checked_at"] as? String {
                    Text("Last checked \(checked)").font(.caption).foregroundStyle(.secondary)
                }
                if let status = backend.monitoring["message"] as? String { Text(status).font(.callout) }
                let accounts = object(backend.monitoring, "accounts")
                ForEach(accounts.keys.sorted(), id: \.self) { name in
                    Text("\(name) · \(text(accounts, name))").font(.callout).textSelection(.enabled)
                }
            }
            let alerts = backend.monitoring["events"] as? [[String: Any]] ?? []
            ForEach(Array(alerts.enumerated()), id: \.offset) { _, alert in
                DeskCard {
                    Text(text(alert, "title")).font(.headline)
                    Text(text(alert, "message")).font(.callout)
                    Text(text(alert, "at")).font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }

    private var header: some View {
        HStack(alignment: .top) {
            VStack(alignment: .leading, spacing: 5) {
                Text(page.rawValue).font(.system(size: 32, weight: .semibold, design: .rounded))
                Text(backend.message).font(.callout).foregroundStyle(.secondary)
            }
            Spacer()
            Text(text(backend.settings, "mode").uppercased())
                .font(.caption.weight(.bold))
                .foregroundStyle(text(backend.settings, "mode") == "paper" ? Palette.mint : Palette.orange)
                .padding(.horizontal, 12).padding(.vertical, 7)
                .background(Palette.panel, in: Capsule())
        }
    }

    private var overview: some View {
        VStack(alignment: .leading, spacing: 18) {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 190), spacing: 16)]) {
                metric("Research data", text(backend.status, "data_as_of"), "calendar")
                metric("Forward paper days", "\(Int(number(backend.gate, "paper_days") ?? 0)) / 60", "clock")
                metric("Forward paper trades", "\(Int(number(backend.gate, "paper_trades") ?? 0)) / 50", "checkmark.circle")
            }
            DeskCard {
                Text("Live trading gate").font(.title3.weight(.semibold))
                if flag(backend.gate, "live_allowed") {
                    Label("All gate conditions currently pass", systemImage: "checkmark.shield")
                        .foregroundStyle(Palette.mint)
                } else {
                    ForEach(gateReasons, id: \.self) { reason in
                        Label(reason, systemImage: "lock.fill").font(.callout).foregroundStyle(.secondary)
                    }
                }
                Text("Historical replay never counts toward forward paper days or trades.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            DeskCard {
                Text("Latest historical replay").font(.title3.weight(.semibold))
                if let value = number(backend.paper, "ending_equity") {
                    HStack {
                        VStack(alignment: .leading) {
                            Text("Paper ending equity").foregroundStyle(.secondary)
                            Text(dollars(value)).font(.title.weight(.medium)).monospacedDigit()
                        }
                        Spacer()
                        VStack(alignment: .leading) {
                            Text("SPY buy and hold").foregroundStyle(.secondary)
                            Text(dollars(number(object(object(backend.paper, "benchmark"), "SPY"), "ending_equity")))
                                .font(.title.weight(.medium)).monospacedDigit()
                        }
                    }
                    if flag(backend.paper, "underperformed_spy") {
                        Label("The paper agent underperformed buying and holding SPY.",
                              systemImage: "exclamationmark.triangle.fill")
                            .foregroundStyle(Palette.orange)
                    }
                } else {
                    Text("Run the paper replay to compare its decisions with SPY and QQQ.")
                        .foregroundStyle(.secondary)
                }
            }
            DeskCard {
                Text("Forward paper summary").font(.title3.weight(.semibold))
                if let equity = number(backend.forwardSummary, "equity") {
                    Text("Last mark \(text(backend.forwardSummary, "date")) · equity \(dollars(equity))")
                    Text("Last session \(percent(number(backend.forwardSummary, "daily_return")))")
                    Text("Recent five sessions: paper \(percent(number(backend.forwardSummary, "week_return"))) · SPY \(percent(number(backend.forwardSummary, "spy_week_return"))) · \(Int(number(backend.forwardSummary, "week_fills") ?? 0)) fills")
                    if flag(backend.forwardSummary, "underperformed_spy_week") {
                        Text("Paper trailed SPY over these sessions.").foregroundStyle(Palette.orange)
                    }
                } else {
                    Text(text(backend.forwardSummary, "message"))
                        .foregroundStyle(.secondary)
                }
            }
            Text("Every trade can lose money. The rules and controls limit exposure and record decisions. They do not guarantee a return.")
                .font(.caption).foregroundStyle(.secondary)
        }
    }

    private func metric(_ label: String, _ value: String, _ icon: String) -> some View {
        MetricTile(title: label, value: value, icon: icon)
    }

    private var gateReasons: [String] { backend.gate["reasons"] as? [String] ?? ["Checking gate status"] }

    private var paperPage: some View {
        VStack(alignment: .leading, spacing: 18) {
            DeskCard {
                HStack {
                    VStack(alignment: .leading, spacing: 5) {
                        Text("Historical paper replay").font(.title3.weight(.semibold))
                        Text("SPY and QQQ · simulated balance")
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("Run replay") { confirmReplay = true }
                        .buttonStyle(.borderedProminent).disabled(backend.busy)
                }
                Picker("Replay strategy", selection: $replayStrategy) {
                    Text("Dual momentum").tag("dual_momentum")
                    Text("ETF trend").tag("etf_trend")
                }
                Text("Saved report covers \(text(backend.paper, "start")) through \(text(backend.paper, "end")). The same dates, limits and strategy produce the same result. Broker paper accounts have separate balances.")
                    .font(.callout)
                if let runAt = backend.paper["run_at"] as? String {
                    Text("Last recalculated \(runAt)").font(.caption).foregroundStyle(.secondary)
                }
                Text(text(backend.paper, "model", fallback: "The replay uses daily prices and estimated trading costs."))
                    .font(.callout).foregroundStyle(.secondary)
                if flag(backend.paperDetail, "bundled_report") {
                    Text("Saved release report. Run replay to update it with your settings.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Button("Test another ticker in Local AI") { page = .localAI }
                Text("Paper profit does not prove this will make money live.")
                    .font(.headline).foregroundStyle(Palette.orange)
            }
            if let ending = number(backend.paper, "ending_equity") {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 190), spacing: 16)]) {
                    metric("Ending equity", dollars(ending), "dollarsign.circle")
                    metric("Max drawdown", percent(number(backend.paper, "max_drawdown")), "arrow.down.right")
                    metric("Net Sharpe", metricNumber(number(backend.paper, "sharpe")), "chart.line.uptrend.xyaxis")
                    metric("Net Sortino", metricNumber(number(backend.paper, "sortino")), "chart.bar")
                    metric("Win rate", percent(number(backend.paper, "win_rate")), "checkmark.circle")
                    metric("Profit factor", metricNumber(number(backend.paper, "profit_factor")), "divide.circle")
                }
                if flag(backend.paper, "underperformed_spy") {
                    DeskCard {
                        Label("This paper run underperformed simply holding SPY over the same dates.",
                              systemImage: "exclamationmark.triangle.fill")
                            .foregroundStyle(Palette.orange)
                    }
                }
                paperCharts
                paperFills
                paperDecisionNotes
            }
            DeskCard {
                HStack {
                    VStack(alignment: .leading) {
                        Text(text(backend.settings, "broker") == "ibkr" ? "IBKR paper account" : "Alpaca forward paper account").font(.headline)
                        Text("Broker paper marks and fills are tracked separately from the historical replay.")
                            .font(.callout).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("Sync paper account") { Task { await backend.syncPaper() } }
                        .disabled(backend.busy)
                }
                Text("Connect your practice account in Brokers. Open Orders during market hours to request a proposal. Completed Alpaca sessions and confirmed fills contribute to the live gate.")
                    .font(.callout)
                Button("View full forward paper report") { Task { await backend.viewForwardReport() } }
                    .disabled(backend.busy)
            }
            if !backend.forwardReport.isEmpty { forwardReportCard }
        }
    }

    private var forwardReportCard: some View {
        let metrics = object(backend.forwardReport, "metrics")
        let marks = backend.forwardReport["marks"] as? [[String: Any]] ?? []
        let fills = backend.forwardReport["fills"] as? [[String: Any]] ?? []
        let initialEquity = number(marks.first ?? [:], "equity") ?? 0
        let initialSPY = number(marks.first ?? [:], "spy_close") ?? 1
        let initialQQQ = number(marks.first ?? [:], "qqq_close")
        return DeskCard {
            Text("Full forward paper report").font(.title3.weight(.semibold))
            Text("\(marks.count) observed paper dates · \(fills.count) confirmed broker fills")
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 170), spacing: 12)]) {
                metric("Return", percent(number(metrics, "paper_return")), "chart.line.uptrend.xyaxis")
                metric("SPY return", percent(number(metrics, "spy_return")), "chart.xyaxis.line")
                metric("Net Sharpe", metricNumber(number(metrics, "paper_sharpe")), "waveform.path.ecg")
                metric("Max drawdown", percent(number(metrics, "paper_drawdown")), "arrow.down.right")
            }
            if flag(backend.forwardReport, "underperformed_spy") {
                Text("Forward paper underperformed SPY over these dates.")
                    .foregroundStyle(Palette.orange)
            }
            Text(text(backend.forwardReport, "note"))
                .font(.caption).foregroundStyle(.secondary)
            if marks.count > 1 {
                Chart {
                    ForEach(Array(marks.enumerated()), id: \.offset) { index, mark in
                        LineMark(x: .value("Session", index),
                                 y: .value("Equity", number(mark, "equity") ?? 0),
                                 series: .value("Series", "Paper account"))
                            .foregroundStyle(by: .value("Series", "Paper account"))
                            .lineStyle(StrokeStyle(lineWidth: 2.5))
                        LineMark(x: .value("Session", index),
                                 y: .value("Equity", initialEquity *
                                           (number(mark, "spy_close") ?? initialSPY) / initialSPY),
                                 series: .value("Series", "SPY buy and hold"))
                            .foregroundStyle(by: .value("Series", "SPY buy and hold"))
                            .lineStyle(StrokeStyle(lineWidth: 2, dash: [6, 3]))
                        if let initialQQQ, let close = number(mark, "qqq_close") {
                            LineMark(x: .value("Session", index),
                                     y: .value("Equity", initialEquity * close / initialQQQ),
                                     series: .value("Series", "QQQ buy and hold"))
                                .foregroundStyle(by: .value("Series", "QQQ buy and hold"))
                                .lineStyle(StrokeStyle(lineWidth: 2, dash: [2, 3]))
                        }
                    }
                }
                .chartForegroundStyleScale(["Paper account": Palette.mint,
                                            "SPY buy and hold": Palette.orange, "QQQ buy and hold": Palette.purple])
                .chartLegend(position: .bottom, alignment: .leading)
                .frame(height: 210)
            }
            ForEach(Array(fills.enumerated()), id: \.offset) { _, fill in
                Text("\(text(fill, "date")) · \(text(fill, "trade_type")) · broker order \(text(fill, "broker_order_id"))")
                    .font(.caption.monospaced()).foregroundStyle(.secondary)
            }
        }
    }

    private var ordersPage: some View {
        VStack(alignment: .leading, spacing: 18) {
            DeskCard {
                Text("Order proposals").font(.title3.weight(.semibold))
                Text("Selected account: \(text(backend.settings, "mode").uppercased()) · \(text(backend.settings, "broker").uppercased())")
                    .foregroundStyle(text(backend.settings, "mode") == "paper" ? Palette.mint : Palette.orange)
                Text("A proposal is not an order. Recheck its size, limit, stop and target before approving. A submitted order is not a fill.")
                    .font(.callout).foregroundStyle(.secondary)
                Text("The broker can activate bracket exits after the entry fills completely. Check your protective orders when a fill is partial.")
                    .font(.caption).foregroundStyle(Palette.orange)
                if text(backend.settings, "broker") != "fidelity" {
                    Picker("ETF strategy", selection: $orderStrategy) {
                        Text("Dual momentum").tag("dual_momentum")
                        Text("ETF trend (paper)").tag("etf_trend")
                    }.disabled(text(backend.settings, "mode") == "live")
                    Text(text(backend.orderCheck, "headline", fallback: "Checking the current ETF rule…"))
                        .font(.headline)
                    if let signal = backend.orderCheck["signal"] as? String {
                        Text("Rule target: \(signal.uppercased()) · data through \(text(backend.orderCheck, "as_of")) · \(text(backend.orderCheck, "source"))")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    let reasons = backend.orderCheck["reasons"] as? [String] ?? []
                    ForEach(reasons, id: \.self) { reason in
                        Label(reason, systemImage: "info.circle")
                            .font(.callout).foregroundStyle(Palette.orange)
                    }
                    HStack {
                        Button("Refresh saved proposals") { Task { await backend.loadOrderCheck() } }
                        Button("Generate ETF proposal") {
                            let strategy = text(backend.settings, "mode") == "live" ? "dual_momentum" : orderStrategy
                            Task { await backend.proposeOrder(strategy: strategy) }
                        }
                        .buttonStyle(.borderedProminent).disabled(backend.busy)
                    }
                    if text(backend.settings, "mode") == "live" {
                        Button("Sync live account and order fills") { Task { await backend.syncLive() } }
                            .disabled(backend.busy)
                    } else {
                        Button("Sync paper account and order fills") { Task { await backend.syncPaper() } }
                            .disabled(backend.busy)
                    }
                    Text(text(backend.settings, "broker") == "ibkr"
                         ? "IBKR paper proposals require confirmation here and a fresh quote from your local Gateway."
                         : "Alpaca sends an order after your approval or when the selected mode allows ETF auto-execution.")
                        .font(.caption).foregroundStyle(.secondary)
                    Text(text(backend.orderCheck, "next_step", fallback: "Opening this page never places an order."))
                        .font(.caption).foregroundStyle(.secondary)
                    if !backend.orderNotice.isEmpty {
                        Label(backend.orderNotice, systemImage: backend.orderNoticeIsError ? "exclamationmark.triangle.fill" : "info.circle")
                            .font(.callout)
                            .foregroundStyle(backend.orderNoticeIsError ? Palette.orange : Palette.mint)
                    }
                } else {
                    Button("Show manual Fidelity signal") { Task { await backend.loadFidelitySignal() } }
                        .buttonStyle(.borderedProminent).disabled(backend.busy)
                }
            }
            if text(backend.settings, "broker") == "fidelity", !backend.fidelitySignal.isEmpty {
                DeskCard {
                    Text("Fidelity handoff · \(text(backend.fidelitySignal, "as_of"))")
                        .font(.headline)
                    Text(text(backend.fidelitySignal, "status"))
                        .foregroundStyle(Palette.orange)
                    Text("Target: \(fidelityTarget)")
                    Text(text(backend.fidelitySignal, "reason"))
                        .font(.callout).foregroundStyle(.secondary)
                    Text(text(backend.fidelitySignal, "risk_note"))
                        .font(.callout).foregroundStyle(Palette.orange)
                    if flag(backend.fidelitySignal, "historical_only") {
                        Text("This price history is stale. Refresh before using the signal.")
                            .foregroundStyle(Palette.orange)
                    }
                    Text("Check your holdings and a current quote in Fidelity before placing any order yourself.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            ForEach(Array(backend.orders.enumerated()), id: \.offset) { _, row in
                let proposal = object(row, "proposal")
                DeskCard {
                    HStack {
                        Text("\(text(proposal, "symbol")) · \(text(row, "mode").uppercased())")
                            .font(.headline)
                        Spacer()
                        Text(text(row, "status")).foregroundStyle(Palette.orange)
                    }
                    Text("\(text(proposal, "strategy")) · signal \(text(proposal, "signal_date"))")
                        .font(.callout).foregroundStyle(.secondary)
                    HStack(spacing: 20) {
                        Text("Size \(Int(number(proposal, "units") ?? 0)) shares")
                        Text("Limit \(dollars(number(proposal, "limit")))")
                        Text("Stop \(dollars(number(proposal, "stop")))")
                        Text("Target \(dollars(number(proposal, "target")))")
                    }.font(.callout.monospacedDigit())
                    Text(text(proposal, "sizing"))
                        .font(.caption).foregroundStyle(.secondary)
                    let broker = text(proposal, "broker", fallback: "alpaca")
                    if text(row, "status") == "pending" {
                        Text("Expires \(text(row, "expires_at"))")
                            .font(.caption).foregroundStyle(.secondary)
                        HStack {
                            Button("Approve and send to \(broker == "ibkr" ? "IBKR paper" : "Alpaca")") {
                                Task { await backend.approveOrder(text(row, "id")) }
                            }.buttonStyle(.borderedProminent)
                                .disabled(backend.busy || text(backend.settings, "broker") != broker ||
                                          text(backend.settings, "mode") != text(row, "mode"))
                            Button("Discard unsent proposal") { Task { await backend.discardOrder(text(row, "id")) } }
                                .disabled(backend.busy)
                        }
                    }
                    let response = object(row, "response")
                    if !text(proposal, "explanation", fallback: "").isEmpty {
                        Text(text(proposal, "explanation"))
                            .font(.callout).foregroundStyle(.secondary)
                    }
                    if !response.isEmpty {
                        Text(text(response, "message")).font(.caption).foregroundStyle(.secondary)
                        if let filled = number(response, "filled_units"), filled > 0 {
                            Text("Filled \(metricNumber(filled)) shares at \(sharePrice(number(response, "average_price"))) average")
                                .font(.caption)
                        }
                    }
                    if ["unknown", "submitting"].contains(text(row, "status")) {
                        Text("Client order ID \(text(row, "id"))").font(.caption.monospaced()).textSelection(.enabled)
                        Button("I checked the broker") {
                            reviewedOrderID = text(row, "id")
                            confirmOrderReview = true
                        }.disabled(backend.busy)
                    }
                }
            }
        }
        .task { await backend.loadOrderCheck() }
    }

    private var positionsPage: some View {
        VStack(alignment: .leading, spacing: 18) {
            DeskCard {
                Text("My stocks · private on this Mac").font(.title3.weight(.semibold))
                Text("Enter a ticker, the shares you own, and when you bought them. These entries are separate from Alpaca paper positions. They reach local Ollama only when you select My shares and click Ask. GrowthDesk does not place a Fidelity order from this list.")
                    .font(.callout).foregroundStyle(.secondary)
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 175), spacing: 10)], alignment: .leading) {
                    TextField("Ticker, e.g. AAPL", text: $holdingTicker)
                        .textFieldStyle(.roundedBorder)
                    TextField("Shares, e.g. 1.2", text: $holdingShares)
                        .textFieldStyle(.roundedBorder)
                    TextField("Bought MM.DD.YYYY", text: $holdingDate)
                        .textFieldStyle(.roundedBorder)
                    Button("Add stock") {
                        Task {
                            let added = await backend.addManualHolding(
                                symbol: holdingTicker, quantity: holdingShares, acquiredOn: holdingDate)
                            if added {
                                holdingTicker = ""
                                holdingShares = ""
                                holdingDate = ""
                            }
                        }
                    }.buttonStyle(.borderedProminent)
                        .disabled(backend.manualHoldingsBusy || holdingTicker.isEmpty ||
                                  holdingShares.isEmpty || holdingDate.isEmpty)
                }
                if !backend.manualHoldingsNotice.isEmpty {
                    Text(backend.manualHoldingsNotice).font(.callout).foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
                if backend.manualHoldings.isEmpty {
                    Text("No manual stocks entered yet. Example: AAPL · 1.2 shares · 11.15.2026")
                        .font(.caption).foregroundStyle(.secondary)
                }
                ForEach(Array(backend.manualHoldings.enumerated()), id: \.offset) { _, holding in
                    let ticker = text(holding, "symbol")
                    Divider()
                    VStack(alignment: .leading, spacing: 8) {
                        Text("\(ticker) · \(text(holding, "quantity")) shares · bought \(text(holding, "acquired_on"))")
                            .font(.callout.weight(.semibold))
                        HStack {
                            Button("Research ticker") {
                                let existing = backend.settings["stock_watchlist"] as? [String] ?? []
                                page = .localAI
                                Task {
                                    if await backend.saveStockWatchlist(Array(Set(existing + [ticker])).sorted()) {
                                        await backend.compareStockWatchlist()
                                    }
                                }
                            }.disabled(backend.stockBusy)
                            Button("Remove", role: .destructive) {
                                holdingToRemove = text(holding, "id")
                                confirmHoldingRemoval = true
                            }.disabled(backend.manualHoldingsBusy)
                        }.font(.callout)
                    }
                }
                Text("Researching a ticker uses public market history only. Your share count and purchase date stay out of the model prompt.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            DeskCard {
                Text("My portfolio risk view").font(.title3.weight(.semibold))
                Text("GrowthDesk uses your entered holdings and the single-position limit in Risk & controls to estimate concentration. Enter available cash and confirm the list is complete before treating it as a whole-account estimate. Refresh research to prefer dated raw quotes over cached adjusted closes.")
                    .font(.callout).foregroundStyle(.secondary)
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 180), spacing: 10)], alignment: .leading) {
                    TextField("Available cash in USD", text: $manualCashInput)
                        .textFieldStyle(.roundedBorder)
                    Button("Save cash") {
                        if let amount = Double(manualCashInput), amount >= 0 {
                            Task { await backend.saveManualCash(amount) }
                        } else {
                            backend.manualHoldingsNotice = "Enter zero or a positive cash amount."
                        }
                    }
                    Button("Refresh public research prices") {
                        Task { await backend.refreshManualHoldingsRisk() }
                    }.disabled(backend.manualHoldingsBusy || backend.manualHoldings.isEmpty)
                }
                Toggle("This list includes every position in this account", isOn: Binding(
                    get: { flag(backend.settings, "manual_portfolio_complete") },
                    set: { complete in Task { await backend.setManualPortfolioComplete(complete) } }))
                if flag(backend.manualHoldingsRisk, "complete_estimate") {
                    Text("Estimated equity \(dollars(number(backend.manualHoldingsRisk, "estimated_equity"))) · position limit \(percent(number(backend.manualHoldingsRisk, "max_position")))")
                        .font(.callout.weight(.semibold))
                } else {
                    let reasons = backend.manualHoldingsRisk["reasons"] as? [String] ?? []
                    ForEach(reasons, id: \.self) { reason in
                        Label(reason, systemImage: "info.circle")
                            .font(.caption).foregroundStyle(.orange)
                    }
                }
                let positions = backend.manualHoldingsRisk["positions"] as? [[String: Any]] ?? []
                ForEach(Array(positions.enumerated()), id: \.offset) { _, position in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(text(position, "symbol")).font(.callout.weight(.semibold))
                        Text("Approx. \(dollars(number(position, "estimated_value"))) · \(percent(number(position, "weight"))) of entered account")
                        Text("\(text(position, "price_kind")) · \(text(position, "price_provider")) · \(text(position, "as_of"))")
                            .foregroundStyle(.secondary)
                        HStack {
                            if flag(position, "stale") { Text("Old data").foregroundStyle(.orange) }
                            if flag(position, "over_position_limit") {
                                Text("Above limit").foregroundStyle(.orange)
                            }
                        }
                    }.font(.caption)
                }
                Text(text(backend.manualHoldingsRisk, "note"))
                    .font(.caption).foregroundStyle(.secondary)
            }
            DeskCard {
                HStack {
                    Text("Broker account snapshot").font(.title3.weight(.semibold))
                    Spacer()
                    Button("Refresh from selected broker") { Task { await backend.loadBrokerSnapshot() } }
                        .disabled(backend.busy)
                }
                Text("This is a user-triggered read. Check your broker directly before making a trade decision.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            if !backend.brokerSnapshot.isEmpty {
                let account = object(backend.brokerSnapshot, "account")
                DeskCard {
                    Text("\(text(backend.brokerSnapshot, "broker").uppercased()) · \(text(backend.brokerSnapshot, "mode").uppercased())")
                        .font(.headline)
                    if let equity = number(account, "equity") {
                        Text("Equity \(dollars(equity))")
                    }
                    if let cash = number(account, "cash") {
                        Text("Cash \(dollars(cash))")
                    }
                    if flag(account, "read_only") {
                        Text("Read-only. Fidelity orders are always manual.")
                            .foregroundStyle(Palette.orange)
                    }
                }
                let positions = backend.brokerSnapshot["positions"] as? [[String: Any]] ?? []
                DeskCard {
                    Text("\(positions.count) position records").font(.headline)
                    if positions.isEmpty { Text("No positions were returned.").foregroundStyle(.secondary) }
                    ForEach(Array(positions.enumerated()), id: \.offset) { _, row in
                        Divider()
                        snapshotRow(row, fidelity: text(backend.brokerSnapshot, "broker") == "fidelity")
                    }
                }
            }
        }
        .task {
            await backend.loadManualHoldings()
            if manualCashInput.isEmpty,
               let saved = backend.settings["manual_cash"] as? NSNumber {
                manualCashInput = saved.stringValue
            }
        }
    }

    private func snapshotRow(_ row: [String: Any], fidelity: Bool) -> some View {
        let currency = text(row, "currency", fallback: "USD")
        let value = sharePrice(number(row, "market_value"), currency: currency)
        let symbol = text(row, "symbol", fallback: "Ticker unavailable")
        let cash = text(row, "kind") == "cash"
        return VStack(alignment: .leading, spacing: 5) {
            Text(cash ? "\(symbol) · Cash" : symbol).font(.callout.weight(.semibold))
            if let name = row["account_name"] as? String { Text(name).font(.caption).foregroundStyle(.secondary) }
            if cash {
                Text(value)
            } else {
                Text("\(text(row, "qty", fallback: metricNumber(number(row, "qty")))) shares · Value \(value)")
                Text("Share price \(sharePrice(number(row, "price") ?? number(row, "current_price"), currency: currency)) · Average cost \(sharePrice(number(row, "avg_entry_price"), currency: currency))")
                Text("Gain or loss \(sharePrice(number(row, "unrealized_pl"), currency: currency)) · \(percent(number(row, "unrealized_plpc")))")
                if fidelity {
                    Text("Weight \(percent(number(row, "weight"))) · Day change \(percent(number(row, "day_change_pct").map { $0 / 100 }))")
                    Text("Broker data as of \(text(row, "as_of", fallback: "time unavailable"))")
                        .foregroundStyle(.secondary)
                    if let source = row["day_change_source"] as? String {
                        Text("Day change from \(source) · \(text(row, "day_change_as_of"))").foregroundStyle(.secondary)
                    }
                }
            }
        }.font(.callout)
    }

    private var fidelityTarget: String {
        let target = object(backend.fidelitySignal, "target")
        if target.isEmpty { return "cash" }
        return target.keys.sorted().map { symbol in
            "\(symbol) \(percent(number(target, symbol)))"
        }.joined(separator: ", ")
    }

    private var chartPoints: [ChartPoint] {
        let rows = backend.paperDetail["equity_curve"] as? [[Any]] ?? []
        var peak = 0.0
        return rows.enumerated().compactMap { index, row in
            guard row.count == 2, let date = row[0] as? String,
                  let value = (row[1] as? NSNumber)?.doubleValue else { return nil }
            peak = max(peak, value)
            return ChartPoint(id: index, date: date, equity: value,
                              drawdown: peak > 0 ? 1 - value / peak : 0)
        }
    }

    private var paperCharts: some View {
        DeskCard {
            Text("Equity and drawdown").font(.headline)
            Chart {
                ForEach(chartPoints) { point in
                    LineMark(x: .value("Session", point.id), y: .value("Equity", point.equity),
                             series: .value("Series", "GrowthDesk"))
                        .foregroundStyle(by: .value("Series", "GrowthDesk"))
                        .lineStyle(StrokeStyle(lineWidth: 2.5))
                }
                ForEach(comparisonPoints("SPY")) { point in
                    LineMark(x: .value("Session", point.id), y: .value("Equity", point.equity),
                             series: .value("Series", "SPY buy and hold"))
                        .foregroundStyle(by: .value("Series", "SPY buy and hold"))
                        .lineStyle(StrokeStyle(lineWidth: 2, dash: [6, 3]))
                }
                ForEach(comparisonPoints("QQQ")) { point in
                    LineMark(x: .value("Session", point.id), y: .value("Equity", point.equity),
                             series: .value("Series", "QQQ buy and hold"))
                        .foregroundStyle(by: .value("Series", "QQQ buy and hold"))
                        .lineStyle(StrokeStyle(lineWidth: 2, dash: [2, 3]))
                }
            }
            .chartForegroundStyleScale(["GrowthDesk": Palette.mint,
                                        "SPY buy and hold": Palette.orange,
                                        "QQQ buy and hold": Palette.purple])
            .chartLegend(position: .bottom, alignment: .leading)
            .frame(height: 250)
            Chart(chartPoints) { point in
                AreaMark(x: .value("Session", point.id), y: .value("Drawdown", point.drawdown))
                    .foregroundStyle(Palette.orange.opacity(0.45))
            }.frame(height: 110)
        }
    }

    private func comparisonPoints(_ symbol: String) -> [ChartPoint] {
        let curves = object(backend.paperDetail, "comparison_curves")
        let rows = curves[symbol] as? [[Any]] ?? []
        return rows.enumerated().compactMap { index, row in
            guard row.count == 2, let day = row[0] as? String,
                  let value = (row[1] as? NSNumber)?.doubleValue else { return nil }
            return ChartPoint(id: index, date: day, equity: value, drawdown: 0)
        }
    }

    private var paperFills: some View {
        let fills = backend.paperDetail["fills"] as? [[String: Any]] ?? []
        return DeskCard {
            HStack {
                Text("Trade journal").font(.headline)
                Spacer()
                Text("\(fills.count) fills").foregroundStyle(.secondary)
            }
            ForEach(Array(fills.suffix(30).reversed().enumerated()), id: \.offset) { _, fill in
                Divider()
                HStack(alignment: .top) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("\(text(fill, "symbol")) · \(text(fill, "side").capitalized) · \(text(fill, "fill_date"))")
                            .font(.callout.weight(.semibold))
                        Text(text(fill, "signal")).font(.caption).foregroundStyle(.secondary)
                        Text(text(fill, "sizing_reason")).font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    VStack(alignment: .trailing, spacing: 4) {
                        Text("\((number(fill, "filled_units") ?? 0).formatted(.number.precision(.fractionLength(2)))) @ \(dollars(number(fill, "price")))")
                        Text("Stop \(dollars(number(fill, "stop_loss"))) · Target \(dollars(number(fill, "target_price")))")
                            .font(.caption).foregroundStyle(.secondary)
                        Text("Slippage \(dollars(number(fill, "assumed_slippage"))) · fees \(dollars(number(fill, "regulatory_fee")))")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    private var paperDecisionNotes: some View {
        let notes = backend.paperDetail["decision_notes"] as? [[String: Any]] ?? []
        return DeskCard {
            HStack {
                Text("Decision notebook").font(.headline)
                Spacer()
                Button("Review with local model") {
                    backend.pendingAIQuestion = "Review these historical paper decisions and outcomes in 2–3 simple sentences. What should be tested next, and what remains uncertain?"
                    backend.pendingAISections = ["lessons"]
                    page = .localAI
                }.disabled(notes.isEmpty)
            }
            Text("Each historical paper entry has a short reason. Completed exits show their realized result and a testable lesson. These notes do not change the trading rules or train the model automatically.")
                .font(.callout).foregroundStyle(.secondary)
            if notes.isEmpty {
                Text("Run a historical paper replay to see decision notes.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            ForEach(Array(notes.suffix(12).reversed().enumerated()), id: \.offset) { _, note in
                Divider()
                Text("\(text(note, "date")) · \(text(note, "symbol")) · \(text(note, "kind").capitalized)")
                    .font(.callout.weight(.semibold))
                Text(text(note, "explanation")).font(.callout)
                Text(text(note, "review")).font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private var strategyPage: some View {
        VStack(alignment: .leading, spacing: 18) {
            DeskCard {
                Text("What this page does").font(.title3.weight(.semibold))
                Text("A strategy is a fixed rule for choosing a trade. Dual momentum and ETF trend can generate SPY or QQQ paper proposals when enabled. Use Risk & controls to set your loss limits before requesting a proposal.")
                    .font(.callout).foregroundStyle(.secondary)
                HStack {
                    Button("Open Risk & controls") { page = .risk }
                    Button("Research my tickers") { page = .localAI }
                }
            }
            DeskCard {
                HStack {
                    VStack(alignment: .leading) {
                        Text("Why these five?").font(.headline)
                        Text("They were the initial momentum, quality, trend, and short-term reversal candidates. More ideas need honest later-period and paper tests before they can affect an order.")
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("Refresh free data") { Task { await backend.runResearch() } }
                        .disabled(backend.busy)
                }
                Text("The historical scorecards below include costs. They do not predict your next return. Stock momentum and quality are blocked because their historical inputs are not reliable enough.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            ForEach(["dual_momentum", "cross_sectional_momentum", "quality_profitability",
                     "etf_trend", "etf_mean_reversion"], id: \.self) { name in
                let item = object(object(backend.research, "results"), name)
                let later = object(item, "test")
                DeskCard {
                    HStack {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(name.replacingOccurrences(of: "_", with: " ").capitalized)
                                .font(.headline)
                            Text(strategySummary(name)).font(.callout)
                            Text(strategyStatus(name)).font(.caption.weight(.semibold))
                                .foregroundStyle(name == "dual_momentum" ? Palette.mint : Palette.orange)
                        }
                        Spacer()
                        if flag(item, "paper_enabled") {
                            Toggle("Use for ETF Orders", isOn: setting("strategies." + name,
                                in: object(backend.settings, "strategies"), key: name))
                                .toggleStyle(.switch).disabled(!flag(item, "paper_enabled"))
                        }
                    }
                    DisclosureGroup("Why this status and how did it test?") {
                        VStack(alignment: .leading, spacing: 12) {
                            Text(text(item, "reason")).font(.callout).foregroundStyle(.secondary)
                            if later.isEmpty {
                                Text("No valid historical test is available.")
                                    .foregroundStyle(Palette.orange)
                            } else {
                                LazyVGrid(columns: [GridItem(.adaptive(minimum: 165), spacing: 12)]) {
                                    metric("Return", percent(number(later, "total_return")), "chart.line.uptrend.xyaxis")
                                    metric("CAGR", percent(number(later, "cagr")), "calendar")
                                    metric("Net Sharpe", metricNumber(number(later, "sharpe")), "waveform.path.ecg")
                                    metric("Net Sortino", metricNumber(number(later, "sortino")), "chart.bar")
                                    metric("Max drawdown", percent(number(later, "max_drawdown")), "arrow.down.right")
                                    metric("Win rate", percent(number(later, "win_rate")), "checkmark.circle")
                                    metric("Profit factor", metricNumber(number(later, "profit_factor")), "divide.circle")
                                    metric("Trades", "\(Int(number(later, "trades") ?? 0))", "number")
                                    metric("Average hold", "\(metricNumber(number(later, "average_holding_sessions"), digits: 1)) sessions", "clock")
                                }
                                let stress = object(item, "stress")
                                Text("Calendar stress returns: 2008 \(percent(number(stress, "2008"))) · 2020 \(percent(number(stress, "2020"))) · 2022 \(percent(number(stress, "2022")))")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }.padding(.top, 10)
                    }
                }
            }
        }
    }

    private func strategySummary(_ name: String) -> String {
        switch name {
        case "dual_momentum": return "Compare SPY and QQQ over roughly a year. Consider the stronger one only if its return was positive; otherwise stay in cash."
        case "cross_sectional_momentum": return "Rank stocks by past returns and scale the position down when price swings are larger."
        case "quality_profitability": return "Favor companies with stronger published profits. Historical filings were insufficient to test it fairly."
        case "etf_trend": return "Look for an ETF breaking above its recent price range while its longer trend is positive."
        default: return "Look for a short-term rebound after a liquid ETF falls. The later historical test was too weak."
        }
    }

    private func strategyStatus(_ name: String) -> String {
        switch name {
        case "dual_momentum": return "Connected to Orders for SPY/QQQ paper proposals"
        case "etf_trend": return "Historical test passed; no Orders or replay control yet"
        default: return "Research only · cannot create an order"
        }
    }

    private var riskPage: some View {
        VStack(alignment: .leading, spacing: 18) {
            if flag(backend.riskStatus, "halted") {
                DeskCard {
                    Label("All new paper and live entries are halted", systemImage: "hand.raised.fill")
                        .font(.headline).foregroundStyle(Palette.orange)
                    Text(text(backend.riskStatus, "reason"))
                    Text("Check your actual broker positions and protective orders. A stop can fill beyond its price after a gap.")
                        .font(.callout).foregroundStyle(.secondary)
                    Button("I reviewed the account — re-enable entries") {
                        Task { await backend.resumeAfterReview() }
                    }.disabled(backend.busy)
                }
            }
            DeskCard {
                Text("Trading modes").font(.title3.weight(.semibold))
                HStack {
                    Text("Account mode")
                    Spacer()
                    Picker("Account mode", selection: choice("mode", values: ["paper", "live"])) {
                        Text("Paper").tag("paper")
                        Text("Live").tag("live")
                    }.frame(width: 170)
                }
                HStack {
                    Text("Direction")
                    Spacer()
                    Picker("Direction", selection: choice("direction", values: ["long_only", "long_short"])) {
                        Text("Long only").tag("long_only")
                        Text("Long and short").tag("long_short")
                    }.frame(width: 170)
                }
                ForEach(["stocks", "etfs", "options"], id: \.self) { name in
                    Toggle(name.uppercased(), isOn: setting("assets." + name,
                           in: object(backend.settings, "assets"), key: name))
                }
                Text("Stock, options and short order entry is locked. These preferences affect research and risk checks. A strategy must pass validation before it can submit orders.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            DeskCard {
                Text("Approval by trade type").font(.title3.weight(.semibold))
                ForEach(["stocks", "etfs", "options", "short_stock"], id: \.self) { kind in
                    HStack {
                        Text(kind.replacingOccurrences(of: "_", with: " ").capitalized)
                            .frame(width: 125, alignment: .leading)
                        Text("Paper")
                        Picker("Paper \(kind)", selection: nestedChoice("paper_approval", kind)) {
                            Text("Manual").tag("manual")
                            Text("Auto").tag("auto")
                        }.frame(width: 120)
                        Spacer()
                        Text("Live")
                        Picker("Live \(kind)", selection: nestedChoice("live_approval", kind)) {
                            Text("Manual").tag("manual")
                            Text("Auto").tag("auto")
                        }.frame(width: 120)
                    }
                }
                Text("Live auto-execution remains locked until 30 distinct live manual trading days in that type without a risk breach.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            DeskCard {
                Text("Risk limits").font(.title3.weight(.semibold))
                let risk = object(backend.settings, "risk")
                HStack(spacing: 28) {
                    Text("Per trade  \(percent(number(risk, "risk_per_trade")))")
                    Text("Daily loss  \(percent(number(risk, "daily_loss_limit")))")
                    Text("Drawdown stop  \(percent(number(risk, "drawdown_limit")))")
                }
                HStack(spacing: 28) {
                    Text("Single position  \(percent(number(risk, "max_position")))")
                    Text("Open positions  \(Int(number(risk, "max_open_positions") ?? 0))")
                    Text("Options allocation  \(percent(number(risk, "max_options_allocation")))")
                }
                riskSlider("Drawdown kill switch", key: "drawdown_limit", range: 0.02...0.30, step: 0.01)
                riskSlider("Single position limit", key: "max_position", range: 0.01...0.50, step: 0.01)
                riskSlider("Risk per trade", key: "risk_per_trade", range: 0.001...0.01, step: 0.001)
                riskSlider("Daily loss cap", key: "daily_loss_limit", range: 0.005...0.02, step: 0.005)
                riskSlider("Options allocation", key: "max_options_allocation", range: 0.05...0.50, step: 0.05)
                riskSlider("Maximum net short", key: "max_net_short", range: 0.05...0.20, step: 0.05)
                Stepper("Maximum open positions  \(Int(number(risk, "max_open_positions") ?? 5))",
                        value: Binding(get: { Int(number(risk, "max_open_positions") ?? 5) },
                                       set: { value in Task { await backend.update("risk.max_open_positions", value) } }),
                        in: 1...20)
                Toggle("Enable shorts", isOn: setting("risk.shorts_enabled", in: risk, key: "shorts_enabled"))
                Toggle("Enable ETF leverage up to 2x", isOn: setting("risk.leverage_enabled", in: risk, key: "leverage_enabled"))
                Text("Every entry needs a 1.5–2.5 ATR stop. The kill switch blocks new entries until reviewed. Existing protective stops remain active.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            DeskCard {
                Text("Live capital and warning").font(.title3.weight(.semibold))
                HStack {
                    TextField("Live capital in USD", text: $liveCapital)
                    TextField("Maximum acceptable loss in USD", text: $maxLoss)
                    Button("Save amounts") {
                        guard let capital = Double(liveCapital), let loss = Double(maxLoss),
                              capital.isFinite, loss.isFinite, capital > 0, loss > 0, loss <= capital else {
                            budgetNotice = "Enter positive dollar amounts. Maximum loss must be at most your live capital."
                            return
                        }
                        budgetNotice = ""
                        Task {
                            await backend.update("live_budget", ["capital": capital, "maximum_loss": loss])
                        }
                    }
                }.textFieldStyle(.roundedBorder)
                Text("No live capital is assumed. Setting amounts does not place orders or enable live mode.")
                    .font(.caption).foregroundStyle(.secondary)
                if !budgetNotice.isEmpty { Text(budgetNotice).font(.caption).foregroundStyle(Palette.orange) }
                if let savedCapital = number(backend.settings, "live_capital"), let savedLoss = number(backend.settings, "max_acceptable_loss") {
                    Text("Saved capital \(sharePrice(savedCapital)) · Maximum loss \(sharePrice(savedLoss))").font(.callout)
                }
                Toggle("I have read that every live trade can lose money", isOn:
                       setting("warning_read", in: backend.settings, key: "warning_read"))
                Toggle("I reviewed the full forward paper report", isOn:
                       setting("paper_report_seen", in: backend.settings, key: "paper_report_seen"))
                Toggle("Override paper performance after review", isOn:
                       setting("performance_override", in: backend.settings, key: "performance_override"))
                Toggle("Enable live trading when the gate allows it", isOn:
                       setting("live_enabled_by_user", in: backend.settings, key: "live_enabled_by_user"))
                Toggle("Enable live ETF proposals", isOn:
                       setting("live_etfs_enabled", in: backend.settings, key: "live_etfs_enabled"))
                    .disabled(!flag(backend.gate, "live_allowed"))
                ForEach(gateReasons, id: \.self) { reason in
                    Label(reason, systemImage: "lock").font(.caption).foregroundStyle(Palette.orange)
                }
            }
        }
    }

    private func riskSlider(_ label: String, key: String,
                            range: ClosedRange<Double>, step: Double) -> some View {
        let risk = object(backend.settings, "risk")
        return HStack {
            Text(label).frame(width: 180, alignment: .leading)
            Slider(value: Binding(get: { number(risk, key) ?? range.lowerBound },
                                  set: { value in Task { await backend.update("risk." + key, value) } }),
                   in: range, step: step)
            Text(percent(number(risk, key))).frame(width: 55, alignment: .trailing)
                .monospacedDigit()
        }
    }

    private func setting(_ path: String, in dictionary: [String: Any], key: String) -> Binding<Bool> {
        Binding(get: { flag(dictionary, key) }, set: { value in
            Task { await backend.update(path, value) }
        })
    }

    private func choice(_ path: String, values: [String]) -> Binding<String> {
        Binding(get: { text(backend.settings, path) }, set: { value in
            if values.contains(value) { Task { await backend.update(path, value) } }
        })
    }

    private func nestedChoice(_ parent: String, _ key: String) -> Binding<String> {
        Binding(get: { text(object(backend.settings, parent), key) }, set: { value in
            Task { await backend.update(parent + "." + key, value) }
        })
    }

    private var brokersPage: some View {
        VStack(alignment: .leading, spacing: 18) {
            DeskCard {
                Text("Broker selection").font(.title3.weight(.semibold))
                Picker("Broker", selection: choice("broker", values: ["alpaca", "ibkr", "fidelity"])) {
                    Text("Alpaca").tag("alpaca")
                    Text("IBKR paper").tag("ibkr")
                    Text("Fidelity manual").tag("fidelity")
                }.pickerStyle(.segmented)
                Text("Alpaca is the separate practice broker for new paper orders. It does not run the historical replay. Connect paper keys, generate a proposal in Orders during market hours, and sync the paper account after a completed session. Fidelity is read only here; any Fidelity order is manual.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            DeskCard {
                Text("Alpaca API keys").font(.headline)
                Text("Enter keys from your Alpaca dashboard. They are stored in macOS Keychain and never written to the project or logs.")
                    .font(.callout).foregroundStyle(.secondary)
                KeychainEditor(service: "GrowthDesk.AlpacaPaper.Key", label: "Paper key ID",
                               onSave: { Task { await backend.refreshKeychainSecrets() } })
                KeychainEditor(service: "GrowthDesk.AlpacaPaper.Secret", label: "Paper secret",
                               onSave: { Task { await backend.refreshKeychainSecrets() } })
                KeychainEditor(service: "GrowthDesk.AlpacaLive.Key", label: "Live key ID",
                               onSave: { Task { await backend.refreshKeychainSecrets() } })
                KeychainEditor(service: "GrowthDesk.AlpacaLive.Secret", label: "Live secret",
                               onSave: { Task { await backend.refreshKeychainSecrets() } })
                Button("Test paper connection") { Task { await backend.checkPaperConnection() } }
                if !backend.brokerNotice.isEmpty {
                    Text(backend.brokerNotice).font(.callout).foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
                let checks = object(backend.paperConnection, "checks")
                ForEach(["account", "market_data"], id: \.self) { name in
                    let result = object(checks, name)
                    if !result.isEmpty {
                        Label("\(name == "account" ? "Paper account" : "Market data"): \(text(result, "message"))",
                              systemImage: flag(result, "connected") ? "checkmark.circle" : "exclamationmark.triangle")
                            .font(.callout).foregroundStyle(flag(result, "connected") ? Palette.mint : Palette.orange)
                            .textSelection(.enabled)
                    }
                }
            }
            DeskCard {
                Text("Fidelity through SnapTrade Personal").font(.headline)
                Text("Read-only account data uses the user-authorized SnapTrade connection. Enter Fidelity credentials only in the approved connection flow, never in this app. Orders are placed by you at Fidelity.")
                    .font(.callout).foregroundStyle(.secondary)
                Text("1. Get a Personal client ID and consumer key from SnapTrade. 2. Save both fields below. 3. Open the approved connection portal and select Fidelity there. 4. Return here and click Read account; then check Positions → Refresh from selected broker.")
                    .font(.callout)
                HStack {
                    Link("SnapTrade setup", destination: URL(string: "https://docs.snaptrade.com/docs/personal-api-key")!)
                    Button("Full Fidelity guide") {
                        guideSection = "Connect Fidelity"
                        page = .guide
                    }
                }
                KeychainEditor(service: "GrowthDesk.SnapTrade.ClientId", label: "Personal client ID",
                               onSave: { Task { await backend.refreshKeychainSecrets() } })
                KeychainEditor(service: "GrowthDesk.SnapTrade.ConsumerKey", label: "Personal consumer key",
                               onSave: { Task { await backend.refreshKeychainSecrets() } })
                HStack {
                    Button("Open approved connection portal") {
                        Task { if let url = await backend.connectFidelity() { NSWorkspace.shared.open(url) } }
                    }
                    Button("Read account") { Task { await backend.loadFidelity() } }
                }
                if !backend.fidelity.isEmpty {
                    Text("Connected investment accounts  \((backend.fidelity["accounts"] as? [Any] ?? []).count)")
                }
                Text("This connection never fills My stocks automatically and cannot place Fidelity orders.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            DeskCard {
                Text("IBKR paper").font(.headline)
                Text("An authenticated IBKR Client Portal Gateway on this Mac can be used for paper orders. The Gateway’s certificate must be trusted. Live IBKR execution is locked in this build.")
                    .font(.callout).foregroundStyle(.secondary)
                HStack {
                    TextField("Paper account DU number", text: $ibkrAccount)
                        .textFieldStyle(.roundedBorder)
                    Button("Save paper account") {
                        Task { await backend.update("ibkr_paper_account_id", ibkrAccount) }
                    }.disabled(ibkrAccount.isEmpty)
                }
                HStack {
                    Link("IBKR Gateway setup", destination: URL(string: "https://www.interactivebrokers.com/campus/ibkr-api-page/cpapi-v1/")!)
                    Button("Choose Gateway certificate…") {
                        let panel = NSOpenPanel()
                        panel.message = "Choose the public PEM certificate for your local IBKR Gateway."
                        if panel.runModal() == .OK, let url = panel.url { backend.saveGatewayCertificate(url) }
                    }
                }
                Text("Sign into the Gateway with your paper account. In Positions, click Refresh from selected broker. Then open Orders to request an ETF proposal.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private var journalPage: some View {
        VStack(alignment: .leading, spacing: 18) {
            DeskCard {
                Text("Decision audit").font(.title3.weight(.semibold))
                Text("Toggle changes, rejected settings, research runs, broker syncs, and service errors are recorded locally with timestamps.")
                    .foregroundStyle(.secondary)
                Button("Export settings audit CSV") {
                    Task { await exportCSV(path: "/events.csv", name: "growthdesk-audit.csv") }
                }
                Button("Export broker request audit CSV") {
                    Task { await exportCSV(path: "/broker/events.csv", name: "growthdesk-broker-audit.csv") }
                }
            }
            DeskCard {
                Text("Paper fill history").font(.title3.weight(.semibold))
                Text("Each simulated fill records the strategy, signal, size, stop, target, slippage allowance, fees, and outcome.")
                    .foregroundStyle(.secondary)
                Button("Export paper audit CSV") {
                    Task { await exportCSV(path: "/paper/events.csv", name: "growthdesk-paper-audit.csv") }
                }
            }
        }
    }

    @MainActor
    private func exportCSV(path: String, name: String) async {
        do {
            let csv = try await backend.exportCSV(path)
            let panel = NSSavePanel()
            panel.nameFieldStringValue = name
            if panel.runModal() == .OK, let url = panel.url {
                try csv.write(to: url, atomically: true, encoding: .utf8)
                backend.message = "Exported \(name)"
            }
        } catch { backend.message = error.localizedDescription }
    }

    private var guidePage: some View { GrowthGuideView(backend: backend, page: $page) }
}

private struct KeychainEditor: View {
    let service: String
    let label: String
    var onSave: (() -> Void)? = nil
    @State private var secret = ""
    @State private var feedback = ""

    var body: some View {
        HStack {
            SecureField(label, text: $secret)
                .textFieldStyle(.roundedBorder)
                .accessibilityLabel(label)
            Button("Save") {
                do {
                    try KeychainVault.save(service: service, value: secret)
                    secret = ""
                    feedback = "Saved in Keychain"
                    onSave?()
                } catch { feedback = error.localizedDescription }
            }.disabled(secret.isEmpty)
            if !feedback.isEmpty { Text(feedback).font(.caption).foregroundStyle(.secondary) }
        }
    }
}

enum KeychainVault {
    static func save(service: String, value: String) throws {
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { throw BackendProblem("Enter a key before saving") }
        let key: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                  kSecAttrAccount as String: "GrowthDesk",
                                  kSecAttrService as String: service]
        let update = [kSecValueData as String: Data(trimmed.utf8)] as CFDictionary
        let existing = SecItemUpdate(key as CFDictionary, update)
        if existing == errSecSuccess { return }
        guard existing == errSecItemNotFound else {
            throw BackendProblem("Keychain could not update this API key")
        }
        var item = key
        item[kSecValueData as String] = Data(trimmed.utf8)
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let status = SecItemAdd(item as CFDictionary, nil)
        guard status == errSecSuccess else { throw BackendProblem("Keychain could not save this API key") }
    }

    static func read(service: String) throws -> String? {
        let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                    kSecAttrAccount as String: "GrowthDesk",
                                    kSecAttrService as String: service,
                                    kSecReturnData as String: true,
                                    kSecMatchLimit as String: kSecMatchLimitOne]
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        if status == errSecInteractionNotAllowed {
            throw BackendProblem("Unlock your Mac login Keychain, then reopen GrowthDesk")
        }
        guard status == errSecSuccess, let data = result as? Data,
              let secret = String(data: data, encoding: .utf8), !secret.isEmpty else {
            throw BackendProblem("GrowthDesk could not read its saved API key from macOS Keychain")
        }
        return secret.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
