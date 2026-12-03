import Foundation
import SwiftUI

private struct AICard<Content: View>: View {
    @ViewBuilder let content: () -> Content

    var body: some View {
        VStack(alignment: .leading, spacing: 14, content: content)
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color(red: 0.075, green: 0.11, blue: 0.13),
                        in: RoundedRectangle(cornerRadius: 12))
            .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(.white.opacity(0.09)) }
    }
}

private struct ShareSection: Identifiable {
    let id: String
    let label: String
}

struct LocalAIView: View {
    @ObservedObject var backend: AppBackend
    @Binding var page: DeskPage
    @AppStorage("GrowthDeskLocalModel") private var selectedModel = ""
    @AppStorage("GrowthDeskLocalQuestion") private var question = ""
    @AppStorage("GrowthDeskScenarioSymbol") private var symbol = "SPY"
    @AppStorage("GrowthDeskStockInput") private var stockInput = ""
    @AppStorage("GrowthDeskQuickAmount") private var quickAmount = "30"
    @AppStorage("GrowthDeskQuickFocus") private var quickFocus = "SCHD"
    @AppStorage("GrowthDeskSelectedDataSections") private var selectedSectionsCSV = ""
    @State private var loadingFeeds = false
    @State private var loadingScenario = false

    private let sectionLabels: [ShareSection] = [
        ShareSection(id: "stocks", label: "Public price history and stock comparison (no holdings)"),
        ShareSection(id: "market", label: "Refreshed quotes, distributions, and filed earnings (public)"),
        ShareSection(id: "portfolio", label: "My shares, cash, and risk limits (private)"),
        ShareSection(id: "results", label: "Strategy research and historical simulation (no account data)"),
        ShareSection(id: "scenario", label: "Latest single-ticker historical scenarios"),
        ShareSection(id: "lessons", label: "Historical paper decision notes (no personal holdings)"),
        ShareSection(id: "feeds", label: "Selected public source headlines")
    ]

    private var selectedSections: Set<String> {
        get { Set(selectedSectionsCSV.split(separator: ",").map(String.init)) }
        nonmutating set {
            selectedSectionsCSV = sectionLabels.map(\.id).filter { newValue.contains($0) }
                .joined(separator: ",")
        }
    }

    private var models: [String] { backend.ollamaStatus["models"] as? [String] ?? [] }
    private var sources: [[String: Any]] { backend.feedStatus["sources"] as? [[String: Any]] ?? [] }
    private var enabledSources: [String] { backend.settings["ai_sources"] as? [String] ?? [] }
    private var typedSymbols: [String] {
        let pieces = stockInput.split(whereSeparator: { $0 == "," || $0.isWhitespace })
            .map { $0.uppercased() }
        var seen = Set<String>()
        return pieces.filter { seen.insert($0).inserted }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            AICard {
                Text("Local assistant").font(.title3.weight(.semibold))
                Text("GrowthDesk uses Ollama already installed on your Mac. Select the data sections you want, then click Ask to send them for that question. Your choices stay selected on this Mac. Broker credentials and orders are never shared. Ollama cannot place trades or change risk controls.")
                    .foregroundStyle(.secondary)
                HStack {
                    Button("Check Ollama") {
                        Task {
                            await backend.checkOllama()
                            if !models.contains(selectedModel) { selectedModel = models.first ?? "" }
                        }
                    }
                    Button("Enable local-only mode") {
                        Task { await backend.configureOllamaLocalOnly() }
                    }
                    Spacer()
                    Text(flag(backend.ollamaStatus, "can_ask") ? "Ready on this Mac" : "Setup needed")
                        .foregroundStyle(flag(backend.ollamaStatus, "can_ask") ? Color.green : Color.orange)
                }
                if !backend.ollamaNotice.isEmpty {
                    Text(backend.ollamaNotice).font(.callout).foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
                if !flag(backend.ollamaStatus, "can_ask") {
                    Text("Install and open Ollama, download a local model, enable local-only mode above, restart Ollama, then click Check Ollama. No Ollama cloud models are accepted.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }

            quickCard
            stocksCard
            refreshedResearchCard
            chatCard
            DisclosureGroup("More research tools: one ticker and news feeds") {
                VStack(alignment: .leading, spacing: 18) {
                    scenarioCard
                    feedsCard
                }.padding(.top, 12)
            }
        }
        .task {
            await backend.loadLocalAI()
            if stockInput.isEmpty {
                stockInput = (backend.settings["stock_watchlist"] as? [String] ?? []).joined(separator: ", ")
            }
            if !models.isEmpty && !models.contains(selectedModel) { selectedModel = models.first ?? "" }
            if !backend.pendingAISections.isEmpty {
                question = backend.pendingAIQuestion
                selectedSections = Set(backend.pendingAISections)
                backend.pendingAIQuestion = ""
                backend.pendingAISections = []
            }
            while !Task.isCancelled {
                do { try await Task.sleep(nanoseconds: 60_000_000_000) }
                catch { break }
                await backend.loadFeeds()
            }
        }
    }

    private var quickCard: some View {
        AICard {
            Text("Quick decision").font(.title3.weight(.semibold))
            Text("Enter the cash amount you are considering. GrowthDesk checks your entered holdings, position limit, fresh quotes, and any historical stock comparison. This is a short rules-based review, not an order.")
                .font(.callout).foregroundStyle(.secondary)
            HStack {
                TextField("Amount in USD", text: $quickAmount)
                    .textFieldStyle(.roundedBorder).frame(maxWidth: 150)
                TextField("Focus ticker", text: $quickFocus)
                    .textFieldStyle(.roundedBorder).frame(maxWidth: 140)
                Button(backend.quickBusy ? "Checking…" : "What should I do?") {
                    Task { await backend.assessQuickView(amount: quickAmount, focusSymbol: quickFocus) }
                }.buttonStyle(.borderedProminent).disabled(backend.quickBusy)
            }
            if !backend.quickNotice.isEmpty {
                Text(backend.quickNotice).font(.caption).foregroundStyle(.secondary)
                    .textSelection(.enabled)
            }
            let headline = text(backend.quickView, "headline", fallback: "")
            if !headline.isEmpty {
                Divider()
                Text(headline).font(.title3.weight(.semibold))
                Text(text(backend.quickView, "reason")).font(.callout)
                let yieldLine = text(backend.quickView, "distribution_context", fallback: "")
                if !yieldLine.isEmpty {
                    Text(yieldLine).font(.caption).foregroundStyle(.secondary)
                }
                let historical = object(backend.quickView, "historical_evidence")
                if let positive = number(historical, "positive_path_percent") {
                    Text("\(text(historical, "symbol")): \(positive.formatted(.number.precision(.fractionLength(1))))% of \(Int(number(historical, "paths") ?? 0)) modeled historical paths ended positive. This is not a future success probability.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Text(text(backend.quickView, "where")).font(.caption).foregroundStyle(.secondary)
                if !backend.manualHoldings.isEmpty {
                    Button("Ask Ollama with my portfolio") {
                        selectedSections = ["portfolio"]
                        let focus = text(backend.quickView, "focus_symbol", fallback: "")
                        question = "Explain the approved quick decision for \(dollars(number(backend.quickView, "amount"))) in two short sentences. " +
                            (focus.isEmpty ? "" : "Include \(focus)'s past-year cash-distribution yield if present. ") +
                            "Do not invent a success probability or a trade."
                        Task { await backend.askOllama(model: selectedModel, question: question,
                                                       sections: ["portfolio"]) }
                    }.disabled(!flag(backend.ollamaStatus, "can_ask") || selectedModel.isEmpty || backend.ollamaBusy)
                }
            }
        }
    }

    private var stocksCard: some View {
        AICard {
            Text("Research stocks").font(.title3.weight(.semibold))
            Text("Enter stocks you want GrowthDesk to compare. It runs the same 500 historical market paths for every ticker and ranks downside first. This is research, not an order or a promise about tomorrow.")
                .font(.callout).foregroundStyle(.secondary)
            TextField("Tickers separated by commas, e.g. AAPL, MSFT", text: $stockInput)
                .textFieldStyle(.roundedBorder)
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 170), spacing: 10)], alignment: .leading) {
                Button(backend.stockBusy ? "Comparing…" : "Compare these stocks") {
                    let selected = typedSymbols
                    Task {
                        if await backend.saveStockWatchlist(selected) {
                            await backend.compareStockWatchlist()
                        }
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(backend.stockBusy || typedSymbols.isEmpty || typedSymbols.count > 12)
                Button("Compare my stocks") {
                    let owned = Array(Set(backend.manualHoldings.map { text($0, "symbol") })).sorted()
                    stockInput = owned.joined(separator: ", ")
                    Task {
                        if await backend.saveStockWatchlist(owned) {
                            await backend.compareStockWatchlist()
                        }
                    }
                }.disabled(backend.manualHoldings.isEmpty || backend.stockBusy)
                Button("Try 5 sample tickers") { stockInput = "AAPL, MSFT, JPM, JNJ, PG" }
            }
            if typedSymbols.count > 12 {
                Text("Use at most 12 tickers per comparison.").foregroundStyle(.orange)
            }
            if backend.manualHoldings.isEmpty {
                Button("Enter my shares and purchase dates in Positions") { page = .positions }
                    .font(.caption)
            }
            if !backend.stockNotice.isEmpty {
                Text(backend.stockNotice).font(.callout).foregroundStyle(.secondary)
                    .textSelection(.enabled)
            }
            let comparison = object(backend.stockResearch, "comparison")
            if !comparison.isEmpty {
                Divider()
                Text("Historical comparison · through \(text(comparison, "as_of"))")
                    .font(.headline)
                if (number(comparison, "data_age_days") ?? 0) > 4 {
                    Text("This is older cached history. Refresh before relying on the comparison.")
                        .font(.caption).foregroundStyle(.orange)
                }
                Text("Ranked by better bad-tail outcome, then fewer losing paths. Cash can still be safer. This list is selected today, so it cannot validate a stock strategy.")
                    .font(.caption).foregroundStyle(.secondary)
                Text("Conservative historical choice, including cash: \(text(comparison, "risk_first_choice"))")
                    .font(.callout.weight(.semibold)).foregroundStyle(.orange)
                let ranked = comparison["risk_first_ranking"] as? [String] ?? []
                let options = comparison["options"] as? [String: [String: Any]] ?? [:]
                let providers = comparison["data_provider"] as? [String: String] ?? [:]
                ForEach(Array(ranked.enumerated()), id: \.offset) { index, ticker in
                    let result = options[ticker] ?? [:]
                    VStack(alignment: .leading, spacing: 6) {
                        Text("\(index + 1). \(ticker)").font(.callout.weight(.semibold))
                        Text(providers[ticker] ?? "Unknown history source")
                            .font(.caption2).foregroundStyle(.secondary)
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 130), spacing: 8)], alignment: .leading) {
                            Text("Median \(percent(number(result, "median_return")))")
                            Text("Bad tail \(percent(number(result, "tenth_percentile")))")
                            Text("Loss paths \(percent(number(result, "loss_frequency")))")
                        }.font(.caption.monospacedDigit())
                    }
                    Divider()
                }
                Button("Ask Ollama about this public comparison") {
                    selectedSections = ["stocks"]
                    question = "Compare these stocks using the dated historical evidence and downside risk. Explain what is uncertain in 2–3 simple sentences."
                    Task { await backend.askOllama(model: selectedModel, question: question,
                                                   sections: ["stocks"]) }
                }.disabled(!flag(backend.ollamaStatus, "can_ask") || selectedModel.isEmpty || backend.ollamaBusy)
                Text("This click shares the public comparison with local Ollama. Owned shares and balances are excluded.")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                Text("No stock comparison yet. Add your own tickers or use a sample list, then press Compare these stocks.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Text(text(backend.stockResearch, "paper_stock_orders"))
                .font(.caption).foregroundStyle(.orange)
        }
    }

    private var refreshedResearchCard: some View {
        AICard {
            Text("Current research and actions").font(.title3.weight(.semibold))
            Text("Refresh public quotes, cash distributions, and company earnings. Each price shows its source and time. An action is a rules-based risk review; stock buys stay locked until a strategy passes paper testing.")
                .font(.callout).foregroundStyle(.secondary)
            HStack {
                Button(backend.marketResearchBusy ? "Refreshing…" : "Refresh research data") {
                    Task { await backend.refreshMarketResearch() }
                }.buttonStyle(.borderedProminent)
                    .disabled(backend.marketResearchBusy ||
                              ((backend.settings["stock_watchlist"] as? [String] ?? []).isEmpty && backend.manualHoldings.isEmpty))
                Text("No order is placed").font(.caption).foregroundStyle(.secondary)
            }
            if !backend.marketResearchNotice.isEmpty {
                Text(backend.marketResearchNotice).font(.callout).foregroundStyle(.secondary)
                    .textSelection(.enabled)
            }
            let facts = object(backend.marketResearch, "facts")
            if !facts.isEmpty {
                Text("Last checked \(text(backend.marketResearch, "refreshed_at"))")
                    .font(.caption).foregroundStyle(.secondary)
                ForEach(facts.keys.sorted(), id: \.self) { symbol in
                    let item = facts[symbol] as? [String: Any] ?? [:]
                    Divider()
                    VStack(alignment: .leading, spacing: 5) {
                        Text(symbol).font(.callout.weight(.semibold))
                        if let price = number(item, "price") {
                            Text("\(dollars(price)) · \(text(item, "price_kind")) · \(text(item, "quote_provider"))")
                                .font(.callout)
                            Text("Quote dated \(text(item, "quote_as_of"))")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        if let distribution = number(item, "distribution_yield_12m") {
                            Text("Past 12-month cash distribution yield \(percent(distribution))")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        if let multiple = number(item, "price_to_earnings_fy") {
                            Text("Price / last filed fiscal-year diluted earnings \(multiple.formatted(.number.precision(.fractionLength(1))))× · year ended \(text(item, "eps_period_end"))")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        if let issue = item["issue"] as? String, !issue.isEmpty {
                            Text(issue).font(.caption).foregroundStyle(.orange)
                        }
                        if let issue = item["fundamentals_issue"] as? String, !issue.isEmpty {
                            Text(issue).font(.caption).foregroundStyle(.orange)
                        }
                    }
                }
                let actions = backend.marketResearch["actions"] as? [[String: Any]] ?? []
                if !actions.isEmpty {
                    Divider()
                    Text("What to do next").font(.headline)
                    ForEach(actions.indices, id: \.self) { index in
                        let action = actions[index]
                        VStack(alignment: .leading, spacing: 5) {
                            Text("\(text(action, "symbol")) · \(text(action, "status"))")
                                .font(.callout.weight(.semibold))
                            Text(text(action, "blurb")).font(.callout)
                            Text(text(action, "where")).font(.caption).foregroundStyle(.secondary)
                        }
                        Divider()
                    }
                }
                Button("Ask Ollama with my portfolio") {
                    selectedSections = ["portfolio"]
                    question = "Explain the rules-based action review for my approved portfolio in 2–3 simple sentences. Use the dated facts shown, and do not invent an order."
                    Task { await backend.askOllama(model: selectedModel, question: question,
                                                   sections: ["portfolio"]) }
                }.disabled(backend.manualHoldings.isEmpty || !flag(backend.ollamaStatus, "can_ask") ||
                           selectedModel.isEmpty || backend.ollamaBusy)
                Text("This click shares your entered shares, cash, and risk limits with local Ollama for one question.")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                Text("Add tickers or manual holdings, then refresh. A quote or source failure will appear here as an actual issue.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private var scenarioCard: some View {
        AICard {
            Text("Historical scenarios").font(.title3.weight(.semibold))
            Text("Compare 500 resampled 63-session paths for cash, SPY, QQQ, and one ticker. This runs locally without Ollama and does not produce an order or a validated trading signal.")
                .font(.callout).foregroundStyle(.secondary)
            HStack {
                TextField("Stock or ETF ticker", text: $symbol)
                    .textFieldStyle(.roundedBorder).frame(width: 180)
                Button(loadingScenario ? "Running…" : "Run 500 scenarios") {
                    loadingScenario = true
                    Task {
                        await backend.runScenario(symbol.trimmingCharacters(in: .whitespacesAndNewlines))
                        loadingScenario = false
                    }
                }.disabled(loadingScenario || symbol.isEmpty)
            }
            if !backend.scenarioNotice.isEmpty {
                Label(backend.scenarioNotice,
                      systemImage: backend.scenarioIsError ? "exclamationmark.triangle.fill" : "info.circle")
                    .font(.callout)
                    .foregroundStyle(backend.scenarioIsError ? Color.orange : Color.secondary)
                    .textSelection(.enabled)
            }
            if let options = backend.scenario["options"] as? [String: [String: Any]] {
                Text("Data through \(text(backend.scenario, "as_of")) · \(text(backend.scenario, "current_regime"))")
                    .font(.caption).foregroundStyle(.secondary)
                if (number(backend.scenario, "data_age_days") ?? 0) > 4 {
                    Text("This is older cached history. The simulation is historical and does not use a current quote.")
                        .font(.caption).foregroundStyle(.orange)
                }
                ForEach(options.keys.sorted(), id: \.self) { candidate in
                    let result = options[candidate] ?? [:]
                    Text(candidate).font(.callout.weight(.semibold))
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 140), spacing: 10)], alignment: .leading) {
                        Text("Median \(percent(number(result, "median_return")))")
                        Text("Bad-tail \(percent(number(result, "tenth_percentile")))")
                        Text("Loss paths \(percent(number(result, "loss_frequency")))")
                        Text("Drawdown \(percent(number(result, "median_drawdown")))")
                    }.font(.caption.monospacedDigit())
                }
                Text("Highest historical median: \(text(backend.scenario, "highest_median")). This is a comparison of simulated paths, not the best future trade.")
                    .font(.callout).foregroundStyle(.orange)
                Text(text(backend.scenario, "note"))
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                Text(text(backend.scenario, "message", fallback: "No scenario has run yet."))
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private var feedsCard: some View {
        AICard {
            Text("Public source list").font(.title3.weight(.semibold))
            Text("Ten free public feeds, ranked qualitatively by publisher reliability and publication speed. Choose the sources you want. Auto-refresh checks only enabled feeds, at most every 15 minutes while GrowthDesk is open. Headlines reach local Ollama only when you select that section and click Ask.")
                .font(.callout).foregroundStyle(.secondary)
            HStack {
                Toggle("Refresh selected feeds automatically", isOn: Binding(
                    get: { flag(backend.settings, "ai_auto_refresh") },
                    set: { value in Task { await backend.setFeedAutoRefresh(value) } }))
                Spacer()
                Button(loadingFeeds ? "Refreshing…" : "Refresh now") {
                    loadingFeeds = true
                    Task {
                        await backend.refreshFeeds()
                        loadingFeeds = false
                    }
                }.disabled(enabledSources.isEmpty || loadingFeeds)
            }
            ForEach(sources.indices, id: \.self) { index in
                let source = sources[index]
                Divider()
                VStack(alignment: .leading, spacing: 6) {
                    Toggle("\(Int(number(source, "rank") ?? 0)). \(text(source, "name"))",
                           isOn: Binding(
                            get: { enabledSources.contains(text(source, "id")) },
                            set: { value in
                                let id = text(source, "id")
                                let updated = value ? enabledSources + [id] : enabledSources.filter { $0 != id }
                                Task { await backend.setFeedSources(updated) }
                            }))
                        .frame(maxWidth: .infinity, alignment: .leading)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(text(source, "reliability")).font(.caption).foregroundStyle(.secondary)
                        Text(text(source, "speed")).font(.caption).foregroundStyle(.secondary)
                        if let fetched = source["fetched_at"] as? String {
                            Text("Last fetched: \(fetched)").font(.caption2).foregroundStyle(.secondary)
                        }
                        if let error = source["error"] as? String, !error.isEmpty {
                            Text(error).font(.caption2).foregroundStyle(.orange)
                        }
                        if flag(source, "enabled") {
                            let items = source["items"] as? [[String: Any]] ?? []
                            ForEach(items.prefix(3).indices, id: \.self) { itemIndex in
                                Text("• \(text(items[itemIndex], "title"))")
                                    .font(.caption2).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
            }
            Text("Feed speed is the publisher's cadence, not a guaranteed delivery time. A headline is not a price signal; verify corrections at the original source.")
                .font(.caption).foregroundStyle(.secondary)
            if !backend.localAINotice.isEmpty {
                Text(backend.localAINotice).font(.caption).foregroundStyle(.secondary)
                    .textSelection(.enabled)
            }
            let backgroundError = text(backend.feedStatus, "background_error", fallback: "")
            if !backgroundError.isEmpty {
                Text(backgroundError).font(.caption).foregroundStyle(.orange)
            }
        }
    }

    private var chatCard: some View {
        AICard {
            Text("Ask the local model").font(.title3.weight(.semibold))
            Text("Your selected sections are sent to Ollama on this Mac only when you click Ask. Selections remain saved between tabs. The private portfolio section includes your manually entered holdings, cash, and risk limits; broker credentials and orders are excluded.")
                .font(.callout).foregroundStyle(.secondary)
            if !flag(backend.ollamaStatus, "can_ask") {
                Label("Model not ready: \(backend.ollamaNotice)", systemImage: "exclamationmark.triangle.fill")
                    .font(.callout).foregroundStyle(.orange)
                Button("Check Ollama again") {
                    Task {
                        await backend.checkOllama()
                        if !models.isEmpty && !models.contains(selectedModel) { selectedModel = models.first ?? "" }
                    }
                }
            }
            Picker("Downloaded local model", selection: $selectedModel) {
                if models.isEmpty { Text("No local models found").tag("") }
                ForEach(models, id: \.self) { model in Text(model).tag(model) }
            }.frame(maxWidth: 420)
            TextEditor(text: $question)
                .frame(minHeight: 90, maxHeight: 130)
                .padding(5)
                .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(.white.opacity(0.2)) }
            Text("Optional data for this question").font(.headline)
            Text("Turn on the sections you want the model to use. Clear all switches for a question without GrowthDesk data. Clicking Ask sends the selected sections once; merely changing a switch sends nothing.")
                .font(.callout).foregroundStyle(.secondary)
            ForEach(sectionLabels) { section in
                Toggle(section.label, isOn: Binding(
                    get: { selectedSections.contains(section.id) },
                    set: { value in
                        var chosen = selectedSections
                        if value { chosen.insert(section.id) }
                        else { chosen.remove(section.id) }
                        selectedSections = chosen
                    }))
            }
            HStack {
                Button(selectedSections.isEmpty ? "Ask without GrowthDesk data" : "Ask with selected data") {
                    let ordered = sectionLabels.map(\.id).filter { selectedSections.contains($0) }
                    Task { await backend.askOllama(model: selectedModel, question: question,
                                                   sections: ordered) }
                }.buttonStyle(.borderedProminent)
                    .disabled(!flag(backend.ollamaStatus, "can_ask") || selectedModel.isEmpty ||
                              question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || backend.ollamaBusy)
                Button("Check answer") { Task { await backend.checkOllamaAnswer() } }
                Spacer()
            }
            if backend.ollamaBusy { ProgressView("Waiting for the local model…") }
            if !backend.ollamaNotice.isEmpty {
                Text(backend.ollamaNotice).font(.callout)
                    .foregroundStyle(text(backend.ollamaResult, "status") == "error" ? Color.orange : Color.secondary)
                    .textSelection(.enabled)
            }
            if text(backend.ollamaResult, "status") == "done" {
                Divider()
                Text("Model answer").font(.headline)
                Text(text(backend.ollamaResult, "answer")).textSelection(.enabled)
                Text("Check source dates and the risk screen before relying on this explanation. The model has no broker controls.")
                    .font(.caption).foregroundStyle(.secondary)
                let shared = backend.ollamaResult["sections"] as? [String] ?? []
                if !shared.isEmpty {
                    Button("Save short answer as a research note") {
                        Task { await backend.saveOllamaNote() }
                    }
                }
            }
            if !backend.modelNoteNotice.isEmpty {
                Text(backend.modelNoteNotice).font(.caption).foregroundStyle(.secondary)
                    .textSelection(.enabled)
            }
            if !backend.modelNotes.isEmpty {
                DisclosureGroup("Saved research notes (\(backend.modelNotes.count))") {
                    VStack(alignment: .leading, spacing: 10) {
                        Text("Saved notes are sent with a later question only when you select Decision notes and click Ask. Check notes for personal details you previously typed.")
                            .font(.caption).foregroundStyle(.secondary)
                        ForEach(Array(backend.modelNotes.prefix(5).enumerated()), id: \.offset) { _, note in
                            Divider()
                            Text(text(note, "created_at")).font(.caption2).foregroundStyle(.secondary)
                            Text(text(note, "note")).font(.callout).textSelection(.enabled)
                        }
                    }.padding(.top, 8)
                }
            }
        }
    }

}
