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
    @State private var selectedModel = ""
    @State private var question = ""
    @State private var symbol = "SPY"
    @State private var selectedSections: Set<String> = []
    @State private var confirmShare = false
    @State private var loadingFeeds = false
    @State private var loadingScenario = false

    private let sectionLabels: [ShareSection] = [
        ShareSection(id: "results", label: "Existing research and paper results"),
        ShareSection(id: "scenario", label: "Latest historical scenario comparison and price closes"),
        ShareSection(id: "feeds", label: "Selected source headlines")
    ]

    private var models: [String] { backend.ollamaStatus["models"] as? [String] ?? [] }
    private var sources: [[String: Any]] { backend.feedStatus["sources"] as? [[String: Any]] ?? [] }
    private var enabledSources: [String] { backend.settings["ai_sources"] as? [String] ?? [] }
    private var shareID: String { text(backend.ollamaPrepared, "id", fallback: "") }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            AICard {
                Text("Local assistant").font(.title3.weight(.semibold))
                Text("GrowthDesk uses Ollama already installed on your Mac. The model can explain data you choose to share. It cannot propose or place orders, change risk controls, or prove a trade will profit.")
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

            scenarioCard
            feedsCard
            chatCard
        }
        .task {
            await backend.loadLocalAI()
            if selectedModel.isEmpty { selectedModel = models.first ?? "" }
            while !Task.isCancelled {
                do { try await Task.sleep(nanoseconds: 60_000_000_000) }
                catch { break }
                await backend.loadFeeds()
            }
        }
        .confirmationDialog("Share this preview with Ollama once?", isPresented: $confirmShare) {
            Button("Send selected data and ask") {
                let id = shareID
                guard !id.isEmpty else { return }
                Task { await backend.askOllama(model: selectedModel, question: question, shareID: id) }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Only the exact snapshot displayed below will be sent to your local Ollama model for this one question. GrowthDesk does not send it automatically.")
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
            Text("Official source list").font(.title3.weight(.semibold))
            Text("Ten free public feeds, ranked qualitatively by publisher reliability and publication speed. Choose the sources you want. Auto-refresh checks only enabled feeds, at most every 15 minutes while GrowthDesk is open. Headlines stay on your Mac until you preview and approve sharing them.")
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
                HStack(alignment: .top) {
                    Toggle("\(Int(number(source, "rank") ?? 0)). \(text(source, "name"))",
                           isOn: Binding(
                            get: { enabledSources.contains(text(source, "id")) },
                            set: { value in
                                let id = text(source, "id")
                                let updated = value ? enabledSources + [id] : enabledSources.filter { $0 != id }
                                Task { await backend.setFeedSources(updated) }
                            }))
                        .frame(width: 260, alignment: .leading)
                    VStack(alignment: .leading, spacing: 3) {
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
            Picker("Downloaded local model", selection: $selectedModel) {
                if models.isEmpty { Text("No local models found").tag("") }
                ForEach(models, id: \.self) { model in Text(model).tag(model) }
            }.frame(maxWidth: 420)
            TextEditor(text: $question)
                .frame(minHeight: 90, maxHeight: 130)
                .padding(5)
                .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(.white.opacity(0.2)) }
            HStack {
                Button("Ask without GrowthDesk data") {
                    Task { await backend.askOllama(model: selectedModel, question: question) }
                }.disabled(selectedModel.isEmpty || question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || backend.ollamaBusy)
                Button("Check answer") { Task { await backend.checkOllamaAnswer() } }
                Spacer()
                Text("No results shared by default").font(.caption).foregroundStyle(.secondary)
            }
            Divider()
            Text("Optional one-question data share").font(.headline)
            Text("Choose data, preview the exact snapshot, then confirm a one-time send. Nothing is attached to ordinary questions.")
                .font(.callout).foregroundStyle(.secondary)
            ForEach(sectionLabels) { section in
                Toggle(section.label, isOn: Binding(
                    get: { selectedSections.contains(section.id) },
                    set: { value in
                        if value { selectedSections.insert(section.id) }
                        else { selectedSections.remove(section.id) }
                        backend.ollamaPrepared = [:]
                    }))
            }
            Button("Preview selected data") {
                let ordered = sectionLabels.map(\.id).filter { selectedSections.contains($0) }
                Task { await backend.prepareOllamaShare(ordered) }
            }.disabled(selectedSections.isEmpty)
            if !shareID.isEmpty {
                Text("Exact snapshot ready for one use; expires at \(text(backend.ollamaPrepared, "expires_at"))")
                    .font(.caption).foregroundStyle(.secondary)
                ScrollView {
                    Text(previewText).font(.system(.caption, design: .monospaced))
                        .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                }.frame(maxHeight: 240)
                Button("Review and send this snapshot once") { confirmShare = true }
                    .disabled(selectedModel.isEmpty || question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || backend.ollamaBusy)
            }
            if text(backend.ollamaResult, "status") == "done" {
                Divider()
                Text("Model answer").font(.headline)
                Text(text(backend.ollamaResult, "answer")).textSelection(.enabled)
                Text("Check source dates and the risk screen before relying on this explanation. The model has no broker controls.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private var previewText: String {
        guard let value = backend.ollamaPrepared["preview"],
              JSONSerialization.isValidJSONObject(value),
              let data = try? JSONSerialization.data(withJSONObject: value,
                                                     options: [.prettyPrinted, .sortedKeys]),
              let output = String(data: data, encoding: .utf8) else { return "Preview unavailable" }
        return output
    }
}
