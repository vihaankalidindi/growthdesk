import Foundation
import SwiftUI

private enum GuideColors {
    static let panel = Color(red: 0.075, green: 0.11, blue: 0.13)
    static let mint = Color(red: 0.39, green: 0.85, blue: 0.73)
    static let orange = Color(red: 0.95, green: 0.67, blue: 0.38)
}

private struct GuideCard<Content: View>: View {
    @ViewBuilder let content: () -> Content

    var body: some View {
        VStack(alignment: .leading, spacing: 14, content: content)
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(GuideColors.panel, in: RoundedRectangle(cornerRadius: 12))
            .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(.white.opacity(0.09)) }
    }
}

private enum GuideSection: String, CaseIterable {
    case start = "Start paper trading"
    case fidelity = "Connect Fidelity"
    case stocks = "Research my stocks"
    case trade = "How a trade works"
    case help = "Troubleshooting"
    case reference = "Reference"
}

private struct GuideDocument: Identifiable {
    let id: String
    let title: String
    let summary: String
}

struct GrowthGuideView: View {
    @ObservedObject var backend: AppBackend
    @Binding var page: DeskPage
    @AppStorage("GrowthDeskGuideSection") private var section = GuideSection.start

    private let documents: [GuideDocument] = [
        .init(id: "USER_GUIDE", title: "Full user guide", summary: "Accounts, paper flow, and live gate"),
        .init(id: "STRATEGIES", title: "Strategy guide", summary: "Rules, backtests, and limits"),
        .init(id: "RISK", title: "Risk guide", summary: "Stops, sizing, and kill switch"),
        .init(id: "LOCAL_AI", title: "Local AI guide", summary: "Ollama, scenarios, and sources"),
        .init(id: "TROUBLESHOOTING", title: "Troubleshooting", summary: "What to check when a step fails"),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            VStack(alignment: .leading, spacing: 6) {
                Text("GrowthDesk, step by step")
                    .font(.title2.weight(.semibold))
                Text("Choose the task you want. Paper trading, Fidelity research, and historical replay are separate workflows.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            Picker("Guide section", selection: $section) {
                ForEach(GuideSection.allCases, id: \.self) { item in
                    Text(item.rawValue).tag(item)
                }
            }
            .pickerStyle(.menu)
            .frame(maxWidth: 300, alignment: .leading)

            switch section {
            case .start: quickStart
            case .fidelity: fidelityWalkthrough
            case .stocks: stockWalkthrough
            case .trade: tradeFlow
            case .help: troubleshooting
            case .reference: reference
            }
        }
    }

    private var fidelityWalkthrough: some View {
        VStack(alignment: .leading, spacing: 18) {
            GuideCard {
                Text("Fidelity is read only in GrowthDesk").font(.title3.weight(.semibold))
                Text("Fidelity does not provide a public retail order API. GrowthDesk can read account information only through a connection you approve in SnapTrade Personal. It cannot sign in to Fidelity or place a Fidelity order. A Fidelity signal is something you check and place yourself.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            step(1, "Get a SnapTrade Personal key",
                 "Create a SnapTrade Personal account and get its client ID and consumer key. This is separate from your Fidelity login. GrowthDesk does not need your Fidelity password.",
                 actions: [("Open Brokers", .brokers)])
            GuideCard {
                Link("Open SnapTrade Personal setup instructions",
                     destination: URL(string: "https://docs.snaptrade.com/docs/personal-api-key")!)
            }
            step(2, "Save the two values in GrowthDesk",
                 "In Brokers, select Fidelity. In Fidelity through SnapTrade Personal, paste the client ID and consumer key into their own fields and press Save beside each one. They go to macOS Keychain.",
                 actions: [("Open Brokers", .brokers)])
            step(3, "Approve the connection in the portal",
                 "Click Open approved connection portal. In the browser portal, choose Fidelity and approve the read-only link there. Enter any Fidelity credentials only in that approved portal. Return to GrowthDesk after it finishes.",
                 actions: [("Open Brokers", .brokers)])
            step(4, "Check the account and holdings",
                 "Click Read account in Brokers. It should show at least one connected investment account. Then open Positions and click Refresh from selected broker to see returned holdings. If zero accounts appear, check SnapTrade's connection status; GrowthDesk has not imported a portfolio.",
                 actions: [("Open Brokers", .brokers), ("Open Positions", .positions)])
            step(5, "Use manual signals carefully",
                 "Orders → Show manual Fidelity signal displays only the SPY/QQQ research rule. It is not an account-sized order. To ask about your own shares in Local AI, enter them separately in Positions → My stocks; the read-only broker snapshot does not fill that list yet.",
                 actions: [("Open Orders", .orders), ("Open Positions", .positions)])
        }
    }

    private var stockWalkthrough: some View {
        VStack(alignment: .leading, spacing: 18) {
            GuideCard {
                Text("Your stocks are private until you click Ask with them").font(.headline)
                Text("GrowthDesk stores shares, purchase dates, and cash on this Mac. Public research can be shared alone. Your manual portfolio and risk limits reach local Ollama only when you select the private section and click Ask.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            step(1, "Enter stocks you own",
                 "Open Positions → My stocks. Enter AAPL, 1.2 shares, and a purchase date such as 11.15.2026. Add each lot separately. Enter available cash, then confirm the list is complete only if it includes every position in that account.",
                 actions: [("Open Positions", .positions)])
            step(2, "Compare candidates",
                 "Click Research ticker beside one holding, or Local AI → Compare my stocks to test all entered tickers. You can also type a comma-separated list and press Compare these stocks. The 500 historical paths use the same dates for every ticker.",
                 actions: [("Open Local AI", .localAI)])
            step(3, "Get a quick cash decision",
                 "Open Local AI → Quick decision. Enter the amount you are considering and an optional focus ticker such as SCHD, then click What should I do? The short result states Hold cash, Review trim, or No action, and shows the focus ticker's past-year cash-distribution yield when available. It fetches current research if needed; no order is placed.",
                 actions: [("Open Local AI", .localAI)])
            step(4, "Ask Ollama if useful",
                 "The quick decision works without Ollama. To get an explanation, click Ask Ollama with my portfolio. That click shares your entered shares, cash, and risk limits with your local model for this question. A historical positive-path percentage is past simulation evidence, never the chance of a future gain.",
                 actions: [("Open Local AI", .localAI)])
            GuideCard {
                Text("Stock trading status").font(.headline)
                Text("The stock-selection strategy has not passed an unbiased historical review, so GrowthDesk does not yet submit stock paper orders or issue stock trade tickets for Fidelity. The current executable paper rule remains long SPY/QQQ ETFs. A Fidelity signal is manual and GrowthDesk never places it for you.")
                    .font(.callout).foregroundStyle(GuideColors.orange)
            }
        }
    }

    private var quickStart: some View {
        VStack(alignment: .leading, spacing: 18) {
            GuideCard {
                Text("Your current selection").font(.headline)
                HStack {
                    Label("\(text(backend.settings, "mode").capitalized) account", systemImage: "circle.grid.2x2")
                    Label("\(text(backend.settings, "broker").capitalized) broker", systemImage: "building.columns")
                }.font(.callout)
                if text(backend.settings, "mode") != "paper" || text(backend.settings, "broker") != "alpaca" {
                    Label("Choose Paper in Risk & controls and Alpaca in Brokers to follow this walkthrough.",
                          systemImage: "exclamationmark.triangle.fill")
                        .font(.callout).foregroundStyle(GuideColors.orange)
                } else {
                    Label("Ready to set up Alpaca paper trading.", systemImage: "checkmark.circle")
                        .font(.callout).foregroundStyle(GuideColors.mint)
                }
            }

            step(1, "Choose Paper and Alpaca",
                 "In Risk & controls, set Account mode to Paper and keep Paper ETF approval on Manual. In Brokers, choose Alpaca. Paper Auto can send a generated proposal without a second approval click.",
                 actions: [("Open Risk & controls", .risk), ("Open Brokers", .brokers)])
            step(2, "Save the two Alpaca paper keys",
                 "In Alpaca, switch to its Paper Trading dashboard and find API Keys. Copy the paper key ID into Paper key ID and the paper secret into Paper secret on GrowthDesk’s Brokers page. Click Save for each, then Test paper connection. Both Account and Market data should say Connected. Live keys are not needed.",
                 actions: [("Open Brokers", .brokers)])
            step(3, "Ask for a paper ETF proposal",
                 "On a US trading day between 9:45 a.m. and 4:00 p.m. Eastern, open Orders. Read the current cached rule status, then click Generate ETF proposal once. The current rule considers only a long SPY or QQQ entry. It can choose cash or block a trade; the page says why.",
                 actions: [("Open Orders", .orders)])
            step(4, "Review before sending",
                 "If a proposal appears, read its ETF, share count, limit price, protective stop, target, and sizing reason. With Manual approval, click Approve and send to Alpaca only if you accept the paper order. A proposal is not an order, and an accepted order is not a fill.",
                 actions: [("Open Orders", .orders)])
            step(5, "Check the fill and sync",
                 "Check Alpaca’s paper order page or refresh Positions to see whether it filled. After a completed trading session, click Sync paper account in Paper trading. Only confirmed paper fills and observed paper days count toward GrowthDesk’s live gate.",
                 actions: [("Open Positions", .positions), ("Open Paper trading", .paper)])

            Text("Every paper trade can lose in the simulation. A stop can fill beyond its price after a gap. Live trading stays locked until its separate paper gate passes.")
                .font(.caption).foregroundStyle(.secondary)
        }
    }

    private var tradeFlow: some View {
        VStack(alignment: .leading, spacing: 18) {
            GuideCard {
                Text("What the Orders button actually does").font(.title3.weight(.semibold))
                Text("Orders shows existing proposals when opened. Generate ETF proposal checks fresh prices, the SPY/QQQ dual-momentum rule, your selected Alpaca account, open positions, and independent risk limits. It does not search every stock. When the rule chooses cash or a check fails, there is no proposal, and the reason appears on the page.")
                    .font(.callout).foregroundStyle(.secondary)
                Label("Signal → proposal → broker submission → fill → position",
                      systemImage: "arrow.right.circle.fill")
                    .font(.callout.weight(.semibold)).foregroundStyle(GuideColors.mint)
            }
            GuideCard {
                Text("Why only SPY and QQQ?").font(.headline)
                Text("Dual momentum was tested on these two ETFs. Changing the trade universe would change the rule and require a new unbiased test. Other tickers can be compared in Local AI, including your own list, but those scenarios do not create broker orders.")
                    .font(.callout).foregroundStyle(.secondary)
                Button("Compare my tickers") { page = .localAI }
            }
            GuideCard {
                Text("Why does the paper replay stay the same?").font(.headline)
                Text("The historical replay restarts a fixed test over past SPY/QQQ data. The same dates and seed produce the same chart. Alpaca is a separate forward paper account: it changes only after new broker activity or a completed session, followed by Sync paper account.")
                    .font(.callout).foregroundStyle(.secondary)
                Button("Open Paper trading") { page = .paper }
            }
            GuideCard {
                Text("Read the order status").font(.headline)
                definition("Signal", "The rule’s target is SPY, QQQ, or cash. Cash means no entry.")
                definition("Proposal", "A draft with quantity, limit, stop, and target. Nothing has been sent to Alpaca yet.")
                definition("Submitted", "Alpaca accepted the order request. It may still be open or unfilled.")
                definition("Filled", "The broker reports that shares traded. Check the position and protective orders at Alpaca.")
                definition("Unknown", "The request may have reached Alpaca. Check its order page before trying again.")
            }
            GuideCard {
                Text("Three things that look similar").font(.headline)
                definition("Run replay", "A resettable historical simulation. It does not use your Alpaca account or advance the live gate.")
                definition("Run 500 scenarios", "A historical comparison of possible paths. It does not create an order.")
                definition("Sync paper account", "Reads actual Alpaca paper equity, orders, and confirmed fills. It does not place an order.")
                Button("Open Paper trading") { page = .paper }
            }
            GuideCard {
                Text("What this build can trade").font(.headline)
                Text("Orders currently supports long SPY or QQQ entries through Alpaca. The other strategy, stock, short, and options controls do not make those trades available from this screen. Fidelity signals are manual: you place them yourself in Fidelity, and GrowthDesk does not execute them.")
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
    }

    private var troubleshooting: some View {
        VStack(alignment: .leading, spacing: 18) {
            GuideCard {
                Text("A good first check").font(.headline)
                Text("Open Brokers → Test paper connection. It checks the paper account and market data separately and never places an order. If either fails, read its exact message. A network or certificate error does not mean your keys are wrong.")
                    .font(.callout).foregroundStyle(.secondary)
                Button("Open Brokers") { page = .brokers }
            }
            GuideCard {
                Text("Generate ETF proposal made no proposal").font(.headline)
                Text("Read the message beside the button on Orders. Common reasons: the market is closed or it is before 9:45 a.m. Eastern; the rule targets cash; SPY or QQQ is already held; history or quote data is unavailable; or a risk limit blocks entry. Repeated clicks will not change a blocked decision.")
                    .font(.callout).foregroundStyle(.secondary)
                Button("Open Orders") { page = .orders }
            }
            GuideCard {
                Text("Run 500 scenarios failed").font(.headline)
                Text("Read the message beside Run 500 scenarios in Local AI. Historical scenarios can use cached prices. A new ticker still needs Yahoo or Alpaca data and at least 400 shared daily bars with SPY and QQQ. This is separate from submitting a paper trade.")
                    .font(.callout).foregroundStyle(.secondary)
                Button("Open Local AI") { page = .localAI }
            }
            GuideCard {
                Text("Ollama appears to do nothing").font(.headline)
                Text("In Local AI, read the status beside Ask. Check Ollama should show a downloaded chat model and local-only ready. If it says setup needed, open Ollama, enable local-only mode, restart it, and check again. A reasoning model may need a shorter question or another downloaded chat model. Select the wanted data sections and click Ask to send one question.")
                    .font(.callout).foregroundStyle(.secondary)
                Button("Open Local AI") { page = .localAI }
            }
            GuideCard {
                Text("Research says data is missing or stale").font(.headline)
                Text("Open Local AI → Current research and actions → Refresh research data. Check the per-ticker quote time, provider, and any source error. Valuation uses the last SEC-filed fiscal-year earnings, and fund yield uses past cash distributions. A provider outage or an incomplete manual portfolio is a real reason to show No action; an unrelated missing valuation should not block a price-based risk review.")
                    .font(.callout).foregroundStyle(.secondary)
                Button("Open Local AI") { page = .localAI }
            }
            GuideCard {
                Text("An order says Unknown").font(.headline)
                Text("Check the order directly in Alpaca using its GrowthDesk client order ID. A timed-out submission may already be there. Do not submit a replacement until you know its status.")
                    .font(.callout).foregroundStyle(GuideColors.orange)
            }
        }
    }

    private var reference: some View {
        VStack(alignment: .leading, spacing: 18) {
            GuideCard {
                Text("Detailed documents").font(.title3.weight(.semibold))
                Text("Open only the topic you need. These documents contain the longer explanations and research limits.")
                    .font(.callout).foregroundStyle(.secondary)
                ForEach(documents) { document in
                    DisclosureGroup {
                        if let rendered = try? AttributedString(markdown: guideText(document.id)) {
                            Text(rendered).textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        } else {
                            Text(guideText(document.id)).textSelection(.enabled)
                        }
                    } label: {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(document.title).font(.headline)
                            Text(document.summary).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    Divider()
                }
            }
        }
    }

    private func step(_ number: Int, _ title: String, _ detail: String,
                      actions: [(String, DeskPage)]) -> some View {
        GuideCard {
            HStack(alignment: .top, spacing: 14) {
                Text("\(number)")
                    .font(.headline.weight(.bold)).foregroundStyle(.black)
                    .frame(width: 30, height: 30)
                    .background(GuideColors.mint, in: Circle())
                VStack(alignment: .leading, spacing: 9) {
                    Text(title).font(.headline)
                    Text(detail).font(.callout).foregroundStyle(.secondary)
                    HStack {
                        ForEach(actions.indices, id: \.self) { index in
                            Button(actions[index].0) { page = actions[index].1 }
                        }
                    }
                }
            }
        }
    }

    private func definition(_ word: String, _ meaning: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(word).font(.callout.weight(.semibold)).frame(width: 85, alignment: .leading)
            Text(meaning).font(.callout).foregroundStyle(.secondary)
        }
    }

    private func guideText(_ name: String) -> String {
        let packaged = Bundle.main.resourceURL?.appendingPathComponent("docs/\(name).md")
        let source = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("docs/\(name).md")
        return (try? String(contentsOf: packaged ?? source, encoding: .utf8))
            ?? (try? String(contentsOf: source, encoding: .utf8))
            ?? "This guide was not bundled. Rebuild the app with Scripts/build-macos.sh."
    }
}
