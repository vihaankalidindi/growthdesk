"""Token-protected localhost service for the native macOS client."""
from __future__ import annotations

import argparse
import fcntl
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import csv
import io
from threading import Event, RLock, Thread
from zoneinfo import ZoneInfo
from uuid import uuid4
from statistics import mean
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from math import ceil, isfinite
from urllib.parse import urlsplit
import json
import os
import signal
import unittest
from .brokers import (AlpacaAdapter, BrokerAudit, BrokerError, BrokerSecrets, FidelityReadOnlyAdapter,
                      IBKRPaperAdapter, OrderNotFound, OrderRejected, OrderUncertain, broker_number)
from .data import MarketStore, app_data_dir, fetch_yahoo, load_universe
from .paper import PaperJournal
from .paper_replay import run_historical_paper, atr, benchmark_curves
from .ollama import OllamaLocal
from .feeds import FeedCache
from .research import generate
from .scenarios import run_scenarios
from .decision_notes import historical_decision_notes
from .settings import SettingsStore
from .strategies import DualMomentum, ETFTrend
from .risk import RiskConfig, TradeIntent, Portfolio, assess_and_record
from .market_research import MarketResearch, TICKER, _fresh_quote, _positive
from .monitoring import Monitoring
from .legacy import stop_legacy

METRIC_GLOSSARY = {
    "net_sharpe": "Annualized mean return divided by return volatility after modeled costs; unstable with small samples.",
    "profit_factor": "Sum of profits on closed winning trades divided by losses on closed losing trades; open positions are excluded.",
    "max_drawdown": "Largest peak-to-trough decline over the measured period.",
    "bad_tail": "Tenth-percentile historical scenario return; one in ten simulated paths was worse under the model.",
    "loss_frequency": "Fraction of simulated paths with a negative outcome; not a probability forecast.",
}


class Service:
    def __init__(self, data_dir: Path, report_dir: Path, tests_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        report_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir = data_dir
        self.market = MarketStore(data_dir / "market.sqlite")
        self.paper = PaperJournal(data_dir / "paper.sqlite")
        self.audit = BrokerAudit(data_dir / "broker_audit.sqlite")
        self.broker_secrets = BrokerSecrets()
        suite = unittest.TestLoader().discover(str(tests_dir), pattern="test_risk.py")
        risk_ok = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite).wasSuccessful()
        self.settings = SettingsStore(data_dir / "settings.sqlite", risk_tests_passed=risk_ok)
        self.reports = report_dir
        report_path = report_dir / "backtests.json"
        self.settings.paper_admitted = ({name for name, item in json.loads(report_path.read_text())["results"].items()
                                         if item.get("paper_enabled")}
                                        if report_path.exists() else set())
        self.lock = RLock()
        self.ollama = OllamaLocal()
        self.ollama_lock = RLock()
        self.ollama_job = {"status": "idle"}
        self.ollama_prepared = None
        self.scenario_report = None
        self.stock_comparison = None
        self.market_research_provider = MarketResearch()
        self.market_research = {}
        self.quick_view_report = {}
        self.quick_view_signature = None
        self.feeds = FeedCache(data_dir / "feeds.json")
        self.feed_last_error = ""
        self.feed_refresh_lock = RLock()
        self.feed_stop = Event()
        self.feed_thread = Thread(target=self._feed_loop, daemon=True)
        self.feed_thread.start()
        self.monitor = Monitoring(self)

    def close(self):
        self.monitor.close()
        self.feed_stop.set()
        self.feed_thread.join(timeout=2)
        self.settings.close()
        self.audit.close()
        self.paper.close()
        self.market.close()

    def status(self):
        source = self.market.source("SPY")
        return {"service": "GrowthDesk", "version": "1.0.0", "mode": self.settings.get()["mode"],
                "data_as_of": self.market.get("SPY")[-1].date if source else None,
                "market_provider": source[0] if source else None,
                "risk_tests_passed": self.settings.risk_tests_passed,
                "fidelity": "read-only through approved SnapTrade Personal connection; orders manual",
                "alpaca_paper": "connect with keys stored in macOS Keychain",
                "ibkr_paper": "requires authenticated local Client Portal Gateway"}

    def load_broker_secrets(self, values: dict):
        names = self.broker_secrets.replace(values)
        self.settings.log("keychain_handoff", "Native app passed broker keys to local service memory",
                          {"services": names})
        if self.settings.get()["monitor_enabled"]:
            self.monitor.wake.set()
        return {"available": names, "note": "Keys remain in memory and are not returned or written to logs"}

    def paper_connection_status(self):
        adapter = AlpacaAdapter(paper=True, audit=self.audit, secrets=self.broker_secrets)
        checks = {}
        for name, check in (("account", adapter.account),
                            ("market_data", lambda: adapter.latest_iex_quote("SPY"))):
            try:
                check()
                checks[name] = {"connected": True, "message": "Connected"}
            except BrokerError as error:
                checks[name] = {"connected": False, "message": str(error)}
        return {"checks": checks, "available_key_names": self.broker_secrets.available(),
                "note": "Account and market-data access are checked separately. No order is placed."}

    def research(self):
        path = self.reports / "backtests.json"
        return json.loads(path.read_text()) if path.exists() else {"message": "Run the research evaluation from the app."}

    def paper_summary(self):
        path = self.reports / "paper_run.json"
        return json.loads(path.read_text()) if path.exists() else {"message": "Run a historical paper replay from the app."}

    def order_check(self):
        """Read-only rule status; opening Orders must never create or submit an order."""
        config = self.settings.get()
        now = datetime.now(ZoneInfo("America/New_York"))
        minute = now.hour * 60 + now.minute - (9 * 60 + 30)
        session_open = now.weekday() < 5 and 15 <= minute < 390
        reasons = []
        if config["broker"] == "fidelity":
            reasons.append("Fidelity is read-only. Use the manual signal below.")
        elif config["broker"] == "ibkr" and not config["ibkr_paper_account_id"]:
            reasons.append("Save your IBKR paper DU account in Brokers and log into its Gateway")
        if not config["assets"]["etfs"] or not any(config["strategies"].get(name) for name in self.settings.paper_admitted):
            reasons.append("Enable ETFs and an admitted strategy in Strategies and Risk & controls")
        if config["mode"] == "live":
            reasons.extend(self.settings.gate_status()["reasons"])
        if not session_open:
            reasons.append("New entries are checked only on US trading days from 9:45 a.m. to 4:00 p.m. Eastern")
        signal, as_of, source = None, None, None
        try:
            histories = {symbol: self.market.get(symbol) for symbol in ("SPY", "QQQ")}
            if any(len(bars) < 253 for bars in histories.values()):
                raise ValueError("No SPY/QQQ history is cached yet; Generate fetches it when requested")
            from .data import align
            dates, bars = align(histories)
            index = len(dates) - 1
            as_of = dates[-1]
            if (now.date() - date.fromisoformat(as_of)).days > 4:
                reasons.append("Daily history is stale")
            else:
                target = DualMomentum().target(bars, index, {}, {})
                signal = next(iter(target), "cash")
                if signal == "cash":
                    reasons.append("The fixed SPY/QQQ momentum rule currently chooses cash")
            source = self.market.source("SPY")[0] if self.market.source("SPY") else None
        except (ValueError, IndexError, KeyError) as error:
            reasons.append(f"Daily history could not be checked: {error}")
        return {"signal": signal, "as_of": as_of, "source": source,
                "can_request_proposal": bool(signal and signal != "cash" and not reasons),
                "headline": (f"{signal} is the current research candidate" if signal and signal != "cash"
                             else "The rule currently chooses cash" if signal == "cash"
                             else "The current rule has not been checked yet"),
                "reasons": reasons,
                "next_step": "Generate proposal checks the latest quote, selected account, positions and risk limits."}

    def ollama_status(self):
        return self.ollama.status()

    def configure_ollama_local_only(self):
        result = self.ollama.configure_local_only()
        self.settings.log("ollama_local_only", "Enabled Ollama local-only configuration", {})
        return result

    def ollama_result(self):
        with self.ollama_lock:
            return dict(self.ollama_job)

    def save_ollama_note(self):
        with self.ollama_lock:
            result = dict(self.ollama_job)
        if result.get("status") != "done" or not result.get("sections"):
            raise ValueError("Ask Ollama with a reviewed research snapshot before saving a note")
        return {"note": self.settings.save_model_research_note(
            result["id"], result["answer"], result["sections"])}

    def feeds_status(self):
        config = self.settings.get()
        return {**self.feeds.snapshot(config["ai_sources"]),
                "auto_refresh": config["ai_auto_refresh"],
                "background_error": self.feed_last_error}

    def refresh_feeds(self):
        with self.feed_refresh_lock:
            ids = self.settings.get()["ai_sources"]
            result = self.feeds.refresh(ids)
            self.feed_last_error = ""
            self.settings.log("feed_refresh", "Checked selected public feeds",
                              {"sources": ids, "errors":
                               [source["id"] for source in result["sources"]
                                if source["enabled"] and source["error"]]})
            return {**result, "auto_refresh": self.settings.get()["ai_auto_refresh"],
                    "background_error": self.feed_last_error}

    def _feed_loop(self):
        while not self.feed_stop.is_set():
            try:
                config = self.settings.get()
                if (config["ai_auto_refresh"] and config["ai_sources"] and
                    self.feeds.due(config["ai_sources"])):
                    self.refresh_feeds()
            except Exception as error:
                self.feed_last_error = f"Automatic feed check failed ({type(error).__name__})"
                try:
                    self.settings.log("feed_refresh_error", self.feed_last_error, {})
                except Exception:
                    pass  # Service may be closing; nothing reached a broker or model.
            self.feed_stop.wait(60)

    def run_scenario(self, symbol: str):
        if not isinstance(symbol, str) or not symbol.isascii() or not symbol.isalpha() or not (1 <= len(symbol) <= 6):
            raise ValueError("Enter a US stock or ETF ticker with 1–6 letters")
        symbol = symbol.upper()
        symbols = list(dict.fromkeys(("SPY", "QQQ", symbol)))
        histories = self._scenario_histories(symbols)
        config = self.settings.get()["risk"]
        report = run_scenarios(histories, symbol, max_weight=config["max_position"],
                               risk_per_trade=config["risk_per_trade"])
        report["data_provider"] = {name: self.market.source(name)[0] for name in symbols}
        report["data_age_days"] = (date.today() - date.fromisoformat(report["as_of"])).days
        self.scenario_report = report
        self.settings.log("scenario_run", "Ran historical paper-only scenarios",
                          {"symbol": symbol, "as_of": report["as_of"], "paths": report["paths"]})
        return report

    def _scenario_histories(self, symbols: list[str]):
        """Historical-only data: preserve usable cache and fall back per symbol."""
        histories = {}
        for symbol in symbols:
            bars = self.market.get(symbol)
            if len(bars) < 400:
                try:
                    bars = fetch_yahoo(symbol)
                    self.market.put(symbol, bars, "Yahoo Finance chart, dividend-adjusted")
                except ValueError as yahoo_error:
                    self.settings.log("scenario_fallback", "Yahoo history unavailable; trying Alpaca IEX",
                                      {"symbol": symbol})
                    try:
                        bars = AlpacaAdapter(paper=True, audit=self.audit,
                                             secrets=self.broker_secrets).historical_iex_bars(symbol)
                        self.market.put(symbol, bars, "Alpaca IEX daily, all adjustments (single exchange)")
                    except BrokerError as alpaca_error:
                        raise ValueError(
                            f"No historical data for {symbol}. {yahoo_error}. "
                            f"Alpaca fallback: {alpaca_error}. "
                            "Check the paper connection in Brokers, or retry when data is available.") from None
            histories[symbol] = bars
        return histories

    def scenario_status(self):
        return self.scenario_report or {"message": "Run a historical scenario test from Local AI."}

    def stock_research_status(self):
        watchlist = self.settings.get()["stock_watchlist"]
        comparison = self.stock_comparison
        if comparison and comparison.get("watchlist") != watchlist:
            comparison = None
        return {"watchlist": watchlist, "comparison": comparison,
                "paper_stock_orders": "Stock paper orders are locked until a stock strategy passes an unbiased historical review and required market-data checks",
                "note": "These comparisons rank historical scenarios, not future returns or executable trades."}

    def market_research_status(self):
        snapshot = self.market_research
        if not snapshot:
            return {"refreshed_at": None, "facts": {}, "actions": [],
                    "message": "Refresh research to fetch dated quotes, distributions, and filed earnings."}
        return {**snapshot, "actions": self._research_actions(snapshot["facts"])}

    def quick_view_status(self):
        stamp = self.quick_view_report.get("market_refreshed_at")
        if (self.quick_view_signature != self._quick_view_inputs() or
            (stamp and (stamp != self.market_research.get("refreshed_at") or
                        datetime.now(timezone.utc) - datetime.fromisoformat(stamp) >
                        timedelta(minutes=10)))):
            self.quick_view_report = {}
        return self.quick_view_report or {"headline": "", "message": "Enter an amount to assess."}

    def _quick_view_inputs(self):
        config = self.settings.get()
        return json.dumps({"holdings": self.settings.manual_holdings(),
                           "cash": config["manual_cash"],
                           "complete": config["manual_portfolio_complete"],
                           "risk": config["risk"],
                           "watchlist": config["stock_watchlist"]}, sort_keys=True)

    def assess_quick_view(self, amount, focus_symbol=None):
        """Short, auditable $-amount decision. Historical paths are never forward odds."""
        if (not isinstance(amount, (int, float)) or isinstance(amount, bool) or
            amount <= 0 or amount > 1_000_000 or not isfinite(amount)):
            raise ValueError("Enter an amount between $0.01 and $1,000,000")
        dollars = Decimal(str(amount)).quantize(Decimal("0.01"))
        if dollars <= 0:
            raise ValueError("Enter at least $0.01")
        if focus_symbol is not None:
            if not isinstance(focus_symbol, str):
                raise ValueError("Enter a valid focus ticker such as SCHD")
            focus_symbol = focus_symbol.strip().upper() or None
            if focus_symbol is not None and not TICKER.fullmatch(focus_symbol):
                raise ValueError("Enter a valid focus ticker such as SCHD")
        config = self.settings.get()
        holdings = self.settings.manual_holdings()
        if not holdings:
            report = {"amount": float(dollars), "action": "No action",
                      "headline": "Add your holdings first",
                      "reason": "Enter your shares and cash in Positions so the $ amount can be checked against your risk limits.",
                      "where": "Positions → My stocks", "historical_evidence": None}
            self.quick_view_report = report
            self.quick_view_signature = self._quick_view_inputs()
            return report
        desired = {item["symbol"] for item in holdings}
        if focus_symbol:
            desired.add(focus_symbol)
        old = self.market_research
        fetched = old.get("refreshed_at")
        now = datetime.now(timezone.utc)
        def usable(symbol):
            fact = old.get("facts", {}).get(symbol, {})
            try:
                as_of = datetime.fromisoformat(fact["quote_as_of"])
                return bool(fact.get("quote_fresh") and _positive(fact.get("price")) and
                            _fresh_quote(as_of, now))
            except (KeyError, TypeError, ValueError):
                return False
        if (not fetched or set(old.get("facts", {})) != desired or
            now - datetime.fromisoformat(fetched) > timedelta(minutes=10) or
            any(not usable(symbol) for symbol in desired) or
            (focus_symbol and old.get("facts", {}).get(focus_symbol, {}).get(
                "distribution_yield_percent_12m") is None)):
            self.refresh_market_research(sorted(desired))
        facts = self.market_research["facts"]
        actions = self._research_actions(facts)
        issue = next((symbol for symbol in sorted(desired)
                      if not facts.get(symbol, {}).get("quote_fresh")), None)
        cash = config["manual_cash"]
        amount_text = f"${dollars:,.2f}"
        if issue:
            action, headline = "No action", f"Wait on {issue} data"
            reason = f"A current quote for {issue} could not be verified. Refresh research before using {amount_text} or changing shares."
        elif cash is None or not config["manual_portfolio_complete"]:
            action, headline = "No action", "Complete your portfolio first"
            reason = "Confirm all holdings and available cash in Positions before GrowthDesk sizes a move."
        elif dollars > Decimal(str(cash)):
            action, headline = "No action", "Amount exceeds entered cash"
            reason = f"Only ${Decimal(str(cash)):,.2f} of cash is entered. Check the balance before using {amount_text}."
        else:
            trims = [card for card in actions if card["status"] == "Review trim"]
            trim = max(trims, key=lambda card: card.get("portfolio_weight", 0)) if trims else None
            if trim:
                action, headline = "Review trim", f"Review trimming {trim['symbol']}"
                reason = (f"Its estimated weight is above your position limit. Review about "
                          f"{trim['suggested_shares']} shares in your manual account; keep "
                          f"{amount_text} unallocated until that risk check is resolved.")
            else:
                action, headline = "Hold cash", f"Keep {amount_text} in cash for now"
                reason = ("No stock buy rule has passed paper admission, and your current holdings "
                          "do not breach the position cap. GrowthDesk has no evidence-based stock "
                          "purchase to recommend today.")
        distribution_line = None
        focus = facts.get(focus_symbol or "", {})
        if focus_symbol and focus.get("distribution_yield_percent_12m") is not None:
            distribution_line = (f"{focus_symbol} past-year cash distribution yield: "
                                 f"{focus['distribution_yield_percent_12m']:.2f}% "
                                 f"({focus.get('distribution_provider', 'Yahoo Finance chart')} cash; "
                                 f"{focus['quote_provider']} price dated {focus['quote_as_of'][:10]}). "
                                 "Not a forward yield.")
        elif focus_symbol:
            distribution_line = (f"{focus_symbol} distribution yield could not be verified: "
                                 f"{focus.get('issue', 'no cash distribution events were returned')}.")
        historical = None
        comparison = self.stock_comparison
        if (comparison and comparison.get("watchlist") == config["stock_watchlist"] and
            0 <= (date.today() - date.fromisoformat(comparison["as_of"])).days <= 4):
            ranked = comparison.get("risk_first_ranking") or []
            if ranked and (not focus_symbol or focus_symbol in comparison["watchlist"]):
                ticker = focus_symbol or ranked[0]
                value = comparison["options"][ticker]
                historical = {
                    "symbol": ticker, "positive_path_percent": round(100 * value["positive_frequency"], 1),
                    "paths": comparison["paths"], "as_of": comparison["as_of"],
                    "label": "Share of modeled historical paths that ended positive; not a probability of a future gain."}
        report = {"amount": float(dollars), "action": action, "headline": headline,
                  "reason": reason,
                  "where": "Your manual account; if it is Fidelity, place any trade yourself. GrowthDesk placed none.",
                  "focus_symbol": focus_symbol, "distribution_context": distribution_line,
                  "historical_evidence": historical,
                  "market_refreshed_at": self.market_research["refreshed_at"],
                  "note": "A historical positive-path share is not a calibrated probability that a suggestion will work."}
        self.quick_view_report = report
        self.quick_view_signature = self._quick_view_inputs()
        self.settings.log("quick_view", "Assessed requested cash amount without placing an order",
                          {"amount": float(dollars), "focus_symbol": focus_symbol, "action": action,
                           "market_refreshed_at": report["market_refreshed_at"]})
        return report

    def _research_actions(self, facts: dict):
        """Deterministic risk review. Unvalidated stock strategies cannot make buy tickets."""
        config = self.settings.get()
        quantities: dict[str, Decimal] = {}
        for holding in self.settings.manual_holdings():
            symbol = holding["symbol"]
            quantities[symbol] = quantities.get(symbol, Decimal(0)) + Decimal(holding["quantity"])
        cash = config["manual_cash"]
        ready = bool(quantities and cash is not None and config["manual_portfolio_complete"] and
                     all(facts.get(symbol, {}).get("quote_fresh") and
                         _positive(facts[symbol].get("price")) for symbol in quantities))
        equity = (Decimal(str(cash)) + sum(
            (shares * Decimal(str(facts[symbol]["price"])) for symbol, shares in quantities.items()),
            Decimal(0))) if ready else None
        cap = Decimal(str(config["risk"]["max_position"]))
        result = []
        for symbol in sorted(set(facts) & (set(config["stock_watchlist"]) | set(quantities))):
            fact = facts.get(symbol, {})
            timestamp = fact.get("quote_as_of", "unavailable")
            source = fact.get("quote_provider") or "no quote provider"
            where = ("Manual holdings account. If this is Fidelity, place any trade yourself in "
                     "Fidelity; GrowthDesk did not place it.")
            card = {"symbol": symbol, "where": where, "as_of": timestamp,
                    "source": source, "shares": str(quantities[symbol]) if symbol in quantities else None,
                    "suggested_shares": None, "status": "No action"}
            if not fact.get("quote_fresh") or not _positive(fact.get("price")):
                card["blurb"] = (f"No trade in {symbol} is recommended because a current usable quote "
                                 f"could not be verified. {fact.get('issue', 'Refresh the data and check the source before acting')}")
            elif symbol not in quantities:
                card["status"] = "Watch"
                card["blurb"] = (f"Watch {symbol}; no buy order is supported because no stock entry strategy "
                                 f"has passed the paper gate. The {source} price was dated {timestamp}; "
                                 "historical scenario rankings do not prove a future gain.")
            elif not ready or not equity or equity <= 0:
                card["blurb"] = (f"No sized trade in {symbol} is recommended until the manual holdings list "
                                 "and cash are confirmed complete with current prices. "
                                 f"The {source} price was dated {timestamp}.")
            else:
                price = Decimal(str(fact["price"]))
                value = quantities[symbol] * price
                weight = value / equity
                card["portfolio_weight"] = round(float(weight), 6)
                if weight > cap:
                    excess_shares = (value - cap * equity) / price
                    review_shares = Decimal(ceil(excess_shares * 1000)) / Decimal(1000)
                    card["status"] = "Review trim"
                    card["suggested_shares"] = str(min(review_shares, quantities[symbol]))
                    card["blurb"] = (f"Review trimming about {card['suggested_shares']} shares of {symbol} "
                                     f"in your manual account: its estimated {weight:.1%} weight exceeds "
                                     f"your {cap:.1%} position limit. Confirm the live quote, taxes, and "
                                     f"share count before any manual order; {source} was dated {timestamp}.")
                else:
                    card["status"] = "Hold / no new order"
                    card["blurb"] = (f"Hold {symbol} for now; its estimated {weight:.1%} weight is within "
                                     f"your {cap:.1%} limit, and no stock entry strategy is admitted. "
                                     f"The {source} price was dated {timestamp}; this is a risk review, "
                                     "not a forecast of gains.")
            result.append(card)
        return result

    def refresh_market_research(self, symbols: list[str] | None = None):
        config = self.settings.get()
        symbols = sorted(set(symbols) if symbols is not None else
                         (set(config["stock_watchlist"]) |
                          {item["symbol"] for item in self.settings.manual_holdings()}))
        if not symbols:
            raise ValueError("Add tickers in Research stocks or Positions before refreshing market facts")
        if len(symbols) > 24:
            raise ValueError("Research at most 24 distinct tickers at one time")
        with ThreadPoolExecutor(max_workers=4) as pool:
            values = list(pool.map(self.market_research_provider.one, symbols))
        facts = {symbol: fact for symbol, fact in zip(symbols, values)}
        available = set(self.broker_secrets.available())
        if {"GrowthDesk.AlpacaPaper.Key", "GrowthDesk.AlpacaPaper.Secret"} <= available:
            adapter = AlpacaAdapter(paper=True, audit=self.audit, secrets=self.broker_secrets)
            for symbol in symbols:
                if facts[symbol].get("quote_fresh"):
                    continue
                try:
                    item = adapter.latest_iex_quote(symbol).get("quote") or {}
                    bid, ask = _positive(item.get("bp")), _positive(item.get("ap"))
                    stamp = datetime.fromisoformat(str(item["t"]).replace("Z", "+00:00"))
                    if bid and ask and ask >= bid and _fresh_quote(stamp, datetime.now(timezone.utc)):
                        fact = facts[symbol]
                        old_stamp = fact.get("quote_as_of")
                        if not old_stamp or stamp >= datetime.fromisoformat(old_stamp):
                            price = round((bid + ask) / 2, 4)
                            fact.update({"price": price, "quote_as_of": stamp.isoformat(),
                                         "quote_provider": "Alpaca IEX (single-exchange bid/ask midpoint)",
                                         "price_kind": "indicative midpoint, not a fill price",
                                         "quote_fresh": True})
                            fact.pop("issue", None)
                            if fact.get("distribution_12m_per_share") is not None:
                                fact["distribution_yield_12m"] = round(
                                    fact["distribution_12m_per_share"] / price, 6)
                                fact["distribution_yield_percent_12m"] = round(
                                    100 * fact["distribution_12m_per_share"] / price, 2)
                            if fact.get("diluted_eps_fiscal_year", 0) > 0:
                                fact["price_to_earnings_fy"] = round(
                                    price / fact["diluted_eps_fiscal_year"], 2)
                except (BrokerError, KeyError, TypeError, ValueError):
                    pass  # Yahoo's dated quote remains visible; account data is never requested.
        self.market_research = {"refreshed_at": datetime.now(timezone.utc).isoformat(),
                                "facts": facts,
                                "note": "Free public quotes are indicative, not guaranteed execution prices. "
                                        "SEC earnings are filed historical figures. Missing fields are shown only "
                                        "when the provider did not supply them; an unavailable valuation does not "
                                        "invalidate a price-based risk review."}
        self.settings.log("market_research_refresh", "Refreshed dated public research facts",
                          {"symbols": symbols, "quote_issues": [symbol for symbol in symbols
                           if not facts[symbol].get("quote_fresh")]})
        return self.market_research_status()

    def manual_holdings_risk(self, *, refresh: bool = False):
        """Approximate private exposure from local closes; never a trade ticket."""
        config = self.settings.get()
        holdings = self.settings.manual_holdings()
        if refresh and holdings:
            self.refresh_market_research()
        cash = config["manual_cash"]
        totals: dict[str, Decimal] = {}
        for lot in holdings:
            totals[lot["symbol"]] = totals.get(lot["symbol"], Decimal(0)) + Decimal(lot["quantity"])
        rows = []
        missing = []
        current_day = datetime.now(ZoneInfo("America/New_York")).date()
        for symbol, shares in sorted(totals.items()):
            public_fact = self.market_research.get("facts", {}).get(symbol, {})
            if public_fact.get("quote_fresh") and _positive(public_fact.get("price")):
                price = Decimal(str(public_fact["price"]))
                value = shares * price
                rows.append({"symbol": symbol, "shares": str(shares),
                             "as_of": public_fact["quote_as_of"], "adjusted_close": None,
                             "reference_price": float(price),
                             "price_kind": public_fact.get("price_kind", "dated public quote"),
                             "price_provider": public_fact.get("quote_provider", "public research"),
                             "estimated_value": float(value), "stale": False})
                continue
            bars = self.market.get(symbol)
            if refresh and (not bars or (current_day - date.fromisoformat(bars[-1].date)).days > 4):
                try:
                    bars = fetch_yahoo(symbol)
                    self.market.put(symbol, bars, "Yahoo Finance chart, dividend-adjusted")
                except ValueError:
                    pass
            if not bars:
                missing.append(symbol)
                continue
            latest = bars[-1]
            age = (current_day - date.fromisoformat(latest.date)).days
            if age < 0 or age > 4:
                missing.append(symbol)
            value = shares * Decimal(str(latest.close))
            rows.append({"symbol": symbol, "shares": str(shares), "as_of": latest.date,
                         "adjusted_close": latest.close, "estimated_value": float(value),
                         "reference_price": latest.close, "price_kind": "dividend-adjusted daily close",
                         "price_provider": (self.market.source(symbol) or ["cached history"])[0],
                         "stale": age < 0 or age > 4})
        total_value = sum((Decimal(str(row["estimated_value"])) for row in rows), Decimal(0))
        equity = total_value + Decimal(str(cash or 0))
        complete = bool(config["manual_portfolio_complete"])
        complete_estimate = bool(holdings and cash is not None and complete and not missing and equity > 0)
        for row in rows:
            row["weight"] = row["estimated_value"] / float(equity) if complete_estimate else None
            row["over_position_limit"] = (row["weight"] is not None and
                                          row["weight"] > config["risk"]["max_position"])
        reasons = []
        if not holdings:
            reasons.append("Enter your stock holdings")
        if cash is None:
            reasons.append("Enter available cash, including zero")
        if not complete:
            reasons.append("Confirm that this manual list includes every position")
        if missing:
            reasons.append("Fresh daily history is missing for " + ", ".join(missing))
        return {"positions": rows, "cash": cash, "estimated_equity": float(equity) if complete_estimate else None,
                "complete_estimate": complete_estimate, "reasons": reasons,
                "max_position": config["risk"]["max_position"],
                "note": "Uses a dated public quote when research was refreshed; otherwise cached dividend-adjusted daily closes. Values are approximate and not executable prices. No stock strategy is admitted for broker or Fidelity entry sizing."}

    def compare_stock_watchlist(self):
        settings = self.settings.get()
        watchlist = settings["stock_watchlist"]
        if not watchlist:
            raise ValueError("Add at least one ticker before comparing stocks")
        symbols = list(dict.fromkeys(("SPY", "QQQ", *watchlist)))
        histories = self._scenario_histories(symbols)
        report = run_scenarios(histories, watchlist[0], max_weight=settings["risk"]["max_position"],
                               risk_per_trade=settings["risk"]["risk_per_trade"])
        report["watchlist"] = watchlist
        report["data_provider"] = {name: self.market.source(name)[0] for name in symbols}
        report["data_age_days"] = (date.today() - date.fromisoformat(report["as_of"])).days
        report["risk_first_ranking"] = sorted(
            watchlist,
            key=lambda name: (report["options"][name]["tenth_percentile"],
                              -report["options"][name]["loss_frequency"],
                              report["options"][name]["median_return"]), reverse=True)
        report["risk_first_choice"] = max(
            ["cash", *watchlist],
            key=lambda name: (report["options"][name]["tenth_percentile"],
                              -report["options"][name]["loss_frequency"],
                              report["options"][name]["median_return"]))
        report["ranking_note"] = (
            "Ranked by the better bad-tail outcome, then fewer loss paths, then historical median. "
            "All symbols share the same dates and sampled episodes. A user-selected set can still "
            "have survivorship bias, so this is exploratory research, not an admitted trade rule.")
        self.stock_comparison = report
        self.settings.log("stock_comparison", "Compared public market scenarios",
                          {"symbols": watchlist, "as_of": report["as_of"],
                           "paths": report["paths"]})
        return self.stock_research_status()

    def prepare_ollama_share(self, sections: list[str], *, include_preview: bool = True):
        self.quick_view_status()
        allowed = {"results", "scenario", "feeds", "stocks", "lessons", "market", "portfolio"}
        if (not isinstance(sections, list) or not sections or len(sections) > len(allowed) or
            any(not isinstance(section, str) or section not in allowed for section in sections) or
            len(set(sections)) != len(sections)):
            raise ValueError("Choose valid research, market, portfolio, feed, or lesson sections to share")
        context = {"prepared_at": datetime.now(timezone.utc).isoformat(),
                   "section_names": sections}
        if any(section in sections for section in ("market", "portfolio", "stocks")):
            desired = (set(self.settings.get()["stock_watchlist"])
                       if "market" in sections or "stocks" in sections else set())
            if "portfolio" in sections:
                desired.update(item["symbol"] for item in self.settings.manual_holdings())
                if self.quick_view_report.get("focus_symbol"):
                    desired.add(self.quick_view_report["focus_symbol"])
            prior = self.market_research
            refreshed = prior.get("refreshed_at")
            expired = (not refreshed or datetime.now(timezone.utc) -
                       datetime.fromisoformat(refreshed) > timedelta(minutes=10))
            if desired and (expired or set(prior.get("facts", {})) != desired or
                            any(not fact.get("quote_fresh") for fact in prior.get("facts", {}).values())):
                self.refresh_market_research(sorted(desired))
        public_facts = self.market_research.get("facts", {})
        if "market" in sections:
            watchlist = self.settings.get()["stock_watchlist"]
            if not watchlist:
                raise ValueError("Add public research tickers before previewing market facts")
            context["market"] = {"refreshed_at": self.market_research["refreshed_at"],
                                 "facts": {symbol: public_facts.get(symbol) for symbol in watchlist},
                                 "note": self.market_research["note"]}
        if "results" in sections:
            research = self.research()
            results = {}
            for name, item in research.get("results", {}).items():
                later = item.get("test") or {}
                results[name] = {"paper_enabled": item.get("paper_enabled"),
                                 "reason": item.get("reason"),
                                 "later_total_return": later.get("total_return"),
                                 "later_sharpe": later.get("sharpe"),
                                 "later_max_drawdown": later.get("max_drawdown")}
            paper = self.paper_summary()
            context["results"] = {
                "research_generated_at": research.get("generated_at"),
                "research_provider": research.get("provider"), "strategies": results,
                "metric_definitions": METRIC_GLOSSARY,
                "historical_simulation": {key: paper.get(key) for key in
                                     ("start", "end", "total_return", "sharpe", "sortino",
                                      "max_drawdown", "underperformed_spy", "benchmark", "model")}}
        if "scenario" in sections:
            if not self.scenario_report:
                raise ValueError("Run a local scenario test before sharing its results")
            context["scenario"] = self.scenario_report
        if "stocks" in sections:
            watchlist = self.settings.get()["stock_watchlist"]
            report = self.stock_comparison
            if not report or report.get("watchlist") != watchlist:
                raise ValueError("Compare your stock list before sharing it with Ollama")
            context["stocks"] = {
                "as_of": report["as_of"], "historical_start": report["historical_start"],
                "data_provider": report["data_provider"],
                "current_regime": report["current_regime"],
                "paths": report["paths"], "horizon_sessions": report["horizon_sessions"],
                "risk_first_ranking": report["risk_first_ranking"],
                "risk_first_choice": report["risk_first_choice"],
                "ranking_note": report["ranking_note"],
                "metric_definitions": METRIC_GLOSSARY,
                "scenarios": {symbol: report["options"].get(symbol) for symbol in watchlist},
                "recent_daily_closes": {symbol: report["recent_daily_closes"].get(symbol, [])[-21:]
                                        for symbol in watchlist},
                "dated_market_facts": {symbol: public_facts.get(symbol) for symbol in watchlist},
                "note": "Only public price history and hypothetical scenarios are included. No owned shares, purchase dates, broker positions, account balances, or order details are included. User-selected surviving companies can bias historical comparisons; rankings are not validated stock signals or order instructions."}
        if "portfolio" in sections:
            holdings = self.settings.manual_holdings()
            if not holdings:
                raise ValueError("Enter manual holdings in Positions before previewing a private portfolio")
            config = self.settings.get()
            actions = self._research_actions(public_facts)
            values = {item["symbol"] for item in holdings}
            complete = (config["manual_portfolio_complete"] and config["manual_cash"] is not None and
                        all(public_facts.get(symbol, {}).get("quote_fresh") for symbol in values))
            estimated = (float(Decimal(str(config["manual_cash"])) + sum(
                (Decimal(item["quantity"]) * Decimal(str(public_facts[item["symbol"]]["price"]))
                 for item in holdings), Decimal(0))) if complete else None)
            focus_symbol = self.quick_view_report.get("focus_symbol")
            context["portfolio"] = {
                "manual_lots": [{key: item[key] for key in ("symbol", "quantity", "acquired_on")}
                                for item in holdings],
                "available_cash": config["manual_cash"],
                "list_confirmed_complete": config["manual_portfolio_complete"],
                "estimated_equity": estimated,
                "risk_limits": config["risk"], "direction": config["direction"],
                "asset_toggles": config["assets"], "strategy_toggles": config["strategies"],
                "dated_market_facts": {symbol: public_facts.get(symbol) for symbol in
                                       (values | ({focus_symbol} if focus_symbol else set()))},
                "deterministic_action_review": [card for card in actions if card["symbol"] in values],
                "note": "User-entered lots and cash, not a verified broker account. This private data is shared with local Ollama only after reviewing this exact preview and confirming one use. No order is placed. Do not infer cost basis from acquisition date."}
            if (self.quick_view_report and
                self.quick_view_report.get("market_refreshed_at") == self.market_research.get("refreshed_at")):
                context["portfolio"]["requested_amount_review"] = self.quick_view_report
        if "feeds" in sections:
            ids = self.settings.get()["ai_sources"]
            if not ids:
                raise ValueError("Enable at least one source before sharing feed headlines")
            if self.feeds.due(ids):
                self.refresh_feeds()
            context["feeds"] = self.feeds.model_context(ids)
        if "lessons" in sections:
            notes = self.paper_detail()["decision_notes"]
            saved = self.settings.model_research_notes()
            if not notes and not saved:
                raise ValueError("Run a historical paper replay before sharing decision notes")
            context["lessons"] = {
                "historical_paper": [{key: note.get(key) for key in
                                      ("symbol", "date", "kind", "explanation", "review", "lesson")}
                                     for note in notes[-20:]],
                "saved_model_notes": [{"created_at": note["created_at"], "note": note["note"]}
                                      for note in saved[:10]],
                "caution": "Saved model notes are hypotheses to test, not learned trading rules. Review this snapshot for anything you typed into an earlier question."}
        share_id = uuid4().hex
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
        with self.ollama_lock:
            self.ollama_prepared = {"id": share_id, "context": context,
                                    "expires_at": expires_at}
        response = {"id": share_id, "expires_at": expires_at.isoformat(),
                    "sections": sections,
                    "note": "Data is staged only for the current explicit Ask action; nothing has been sent yet."}
        if include_preview:
            response["preview"] = context
        return response

    def ask_ollama(self, model: str, question: str, share_id: str | None = None):
        if not isinstance(model, str) or not isinstance(question, str) or not question.strip() or len(question) > 2000:
            raise ValueError("Choose a local model and enter a question of at most 2,000 characters")
        if not self.ollama.local_only_enabled():
            raise ValueError("Enable Ollama local-only mode and restart Ollama before asking")
        with self.ollama_lock:
            if self.ollama_job["status"] == "working":
                raise ValueError("Wait for the current Ollama answer before asking another question")
            context = {}
            if share_id is not None:
                prepared = self.ollama_prepared
                if (not isinstance(share_id, str) or not prepared or prepared["id"] != share_id or
                    datetime.now(timezone.utc) >= prepared["expires_at"]):
                    raise ValueError("Click Ask again to refresh the selected data")
                context = prepared["context"]
                self.ollama_prepared = None  # one-time, explicit consent
            job_id = uuid4().hex
            self.ollama_job = {"id": job_id, "model": model, "status": "working"}
        self.settings.log("ollama_question", "Asked local read-only model",
                          {"model": model, "shared_sections": context.get("section_names", [])})

        def answer_in_background():
            try:
                answer = self.ollama.chat(model, question, context)
                result = {"id": job_id, "model": model, "status": "done", "answer": answer,
                          "sections": context.get("section_names", [])}
            except Exception as error:
                result = {"id": job_id, "model": model, "status": "error",
                          "error": str(error) if isinstance(error, ValueError) else
                                   "The local model could not complete the answer"}
            with self.ollama_lock:
                if self.ollama_job.get("id") == job_id:
                    self.ollama_job = result

        Thread(target=answer_in_background, daemon=True).start()
        return {"id": job_id, "status": "working"}

    def paper_detail(self):
        saved = self.paper.load("historical-dual")
        if not saved:
            published = self.reports / "paper_detail.json"
            if published.is_file():
                return {**json.loads(published.read_text()), "bundled_report": True}
            return {"fills": [], "equity_curve": [], "decision_notes": []}
        _, account = saved
        comparisons = account.comparison_curves or benchmark_curves(
            account, {symbol: self.market.get(symbol) for symbol in ("SPY", "QQQ")})
        return {"fills": [asdict(fill) for fill in account.fills],
                "decision_notes": historical_decision_notes(account.fills),
                "equity_curve": account.equity_curve,
                "comparison_curves": comparisons,
                "positions": {symbol: asdict(position) for symbol, position in account.positions.items()},
                "cash": account.cash, "halted": account.halted}

    def _alpaca_iex_histories(self, symbols: list[str]):
        adapter = AlpacaAdapter(paper=True, audit=self.audit, secrets=self.broker_secrets)
        histories = {symbol: adapter.historical_iex_bars(symbol) for symbol in symbols}
        for symbol, bars in histories.items():
            self.market.put(symbol, bars, "Alpaca IEX daily, all adjustments (single exchange)")
        return histories

    def _market_histories(self, symbols: list[str], *, refresh: bool = False,
                          require_current: bool = False):
        if require_current:
            now = datetime.now(ZoneInfo("America/New_York"))
            completed_today = (now.hour * 60 + now.minute) >= 16 * 60 + 15
            expected = now.date() if completed_today else now.date() - timedelta(days=1)
            while expected.weekday() > 4:
                expected -= timedelta(days=1)
            for symbol in symbols:
                bars = self.market.get(symbol)
                source = self.market.source(symbol)
                cached_incomplete = False
                if source and bars:
                    fetched = datetime.fromisoformat(source[1]).astimezone(ZoneInfo("America/New_York"))
                    cached_incomplete = (fetched.date().isoformat() == bars[-1].date and
                                         fetched.hour * 60 + fetched.minute < 16 * 60 + 15 and
                                         bars[-1].date <= expected.isoformat())
                if not bars or bars[-1].date < expected.isoformat() or cached_incomplete:
                    refresh = True
                    break
        sources = [self.market.source(symbol) for symbol in symbols]
        if (len({source[0] for source in sources if source}) > 1 and
            any(source and source[0].startswith("Alpaca IEX") for source in sources)):
            histories = self._alpaca_iex_histories(symbols)
        elif refresh and all(source and source[0].startswith("Alpaca IEX") for source in sources):
            histories = self._alpaca_iex_histories(symbols)
        else:
            try:
                histories = load_universe(self.market, symbols, refresh=refresh)
            except ValueError as error:
                if not str(error).startswith("Yahoo"):
                    raise
                self.settings.log("market_fallback", "Yahoo daily history unavailable; trying free Alpaca IEX",
                                  {"symbols": symbols})
                try:
                    histories = self._alpaca_iex_histories(symbols)
                except BrokerError as broker_error:
                    raise ValueError(
                        f"{error}. Alpaca fallback also failed: {broker_error}. "
                        "Check the paper key ID, secret, and connection in Brokers, then retry.") from None
        if len({self.market.source(symbol)[0] for symbol in symbols}) > 1:
            histories = self._alpaca_iex_histories(symbols)
        if require_current and not completed_today:
            today = now.date().isoformat()
            histories = {symbol: [bar for bar in bars if bar.date < today]
                         for symbol, bars in histories.items()}
        return histories

    def refresh_research(self):
        with self.lock:
            load_universe(self.market, ["SPY", "QQQ", "AAPL", "MSFT", "JPM", "JNJ", "PG"], refresh=True)
            markdown, artifact = generate(self.market)
            (self.reports / "backtests.md").write_text(markdown)
            (self.reports / "backtests.json").write_text(json.dumps(artifact, indent=2, allow_nan=False))
            self.settings.paper_admitted = {name for name, item in artifact["results"].items()
                                            if item.get("paper_enabled")}
            for name, enabled in self.settings.get()["strategies"].items():
                if enabled and name not in self.settings.paper_admitted:
                    self.settings.update("strategies." + name, False)
            self.settings.log("research_run", "User refreshed adjusted histories and fixed-period report",
                              {"through": artifact["shared_dates"][1]})
            return artifact

    def replay(self, confirm_reset: bool, strategy_name: str = "dual_momentum"):
        with self.lock:
            old = self.paper.load("historical-dual")
            if old and not confirm_reset:
                raise ValueError("This replaces the historical paper account. Confirm a reset in the app.")
            strategies = {"dual_momentum": DualMomentum, "etf_trend": ETFTrend}
            config = self.settings.get()
            if not isinstance(strategy_name, str) or strategy_name not in strategies or (
                    strategy_name not in self.settings.paper_admitted or not config["strategies"].get(strategy_name)):
                raise ValueError("Enable the selected historical paper strategy in Strategies first")
            config["risk"]["leverage_enabled"] = False
            histories = self._market_histories(["SPY", "QQQ"])
            account, report, events = run_historical_paper(histories, strategy=strategies[strategy_name](),
                                                            config=RiskConfig(**config["risk"]))
            previous = self.paper_summary()
            report["run_at"] = datetime.now(timezone.utc).isoformat()
            report["same_data_as_previous"] = bool(
                old and previous.get("end") == report["end"] and previous.get("strategy") == strategy_name and
                previous.get("data_provider") == (self.market.source("SPY") or [None])[0] and
                abs(float(previous.get("ending_equity", 0)) - report["ending_equity"]) < 0.000001)
            report["data_provider"] = self.market.source("SPY")[0]
            if report["data_provider"].startswith("Alpaca IEX"):
                report["model"] += " IEX is one exchange, so its prices and volume may differ from the full US market."
            if old:
                events.insert(0, ("reset", report["start"], {"prior_epoch": old[0],
                                                           "prior_ending_cash": old[1].cash}))
            self.paper.commit_batch("historical-dual", account, events, reset=bool(old))
            (self.reports / "paper_run.json").write_text(json.dumps(report, indent=2, allow_nan=False))
            self.settings.log("historical_replay", "Ran separately from forward-paper gate",
                              {"end": report["end"], "ending_equity": report["ending_equity"]})
            return report

    def manual_fidelity_signal(self):
        histories = self._market_histories(["SPY", "QQQ"], require_current=True)
        from .data import align
        dates, bars = align(histories)
        index = len(dates) - 1
        target = DualMomentum().target(bars, index, {}, {})
        return {"as_of": dates[-1], "target": target,
                "status": "manual — place this yourself in Fidelity, the agent did not place it",
                "reason": "Positive trailing 252-session return and stronger of SPY or QQQ",
                "executable": False,
                "risk_note": "Research target only. No account-specific quantity or current Fidelity quote has passed the risk engine; do not treat this as an executable order ticket.",
                "historical_only": (date.today() - date.fromisoformat(dates[-1])).days > 4}

    def broker_snapshot(self):
        config = self.settings.get()
        name, mode = config["broker"], config["mode"]
        if name == "alpaca":
            adapter = AlpacaAdapter(paper=mode == "paper", audit=self.audit, secrets=self.broker_secrets)
            return {"broker": name, "mode": mode, "account": adapter.account(),
                    "positions": adapter.positions(), "orders": adapter.orders()}
        if name == "ibkr":
            adapter = self._ibkr(config)
            return {"broker": name, "mode": "paper", "account": adapter.account(),
                    "positions": adapter.positions(), "orders": adapter.orders()}
        snapshot = FidelityReadOnlyAdapter(self.audit, secrets=self.broker_secrets).snapshot()
        # A separate dated public day change avoids implying the cached Fidelity
        # share price and account value were updated by the public data feed.
        tickers = list(dict.fromkeys(row["symbol"] for row in snapshot["positions"]
                                    if row["kind"] != "cash" and row.get("day_change_pct") is None
                                    and row["currency"] == "USD" and TICKER.fullmatch(row["symbol"])))[:20]
        if tickers:
            with ThreadPoolExecutor(max_workers=5) as pool:
                facts = dict(zip(tickers, pool.map(self.market_research_provider.quote, tickers)))
            for row in snapshot["positions"]:
                fact = facts.get(row["symbol"], {})
                if row["kind"] != "cash" and row.get("day_change_pct") is None and fact.get("day_change_pct") is not None:
                    row.update(day_change_pct=fact["day_change_pct"], day_change_as_of=fact["quote_as_of"],
                               day_change_source=fact["quote_provider"])
        return snapshot

    def _ibkr(self, config: dict):
        if config["mode"] != "paper" or not config["ibkr_paper_account_id"]:
            raise ValueError("In Brokers, enter the IBKR paper DU account and sign into the local Gateway")
        return IBKRPaperAdapter(self.audit, config["ibkr_paper_account_id"],
                                certificate=self.data_dir / "ibkr-gateway.pem")

    def _alpaca(self, mode):
        return AlpacaAdapter(paper=mode == "paper", audit=self.audit, secrets=self.broker_secrets)

    def _alpaca_entry_context(self, mode: str, fixed_order: dict | None = None, *, strategy="dual_momentum"):
        return self._entry_context("alpaca", mode, fixed_order, strategy)

    def _entry_context(self, broker: str, mode: str, fixed_order: dict | None, strategy_name: str):
        config = self.settings.get()
        if config["mode"] != mode or config["broker"] != broker:
            raise ValueError("Select the account and mode shown on the proposal")
        strategies = {"dual_momentum": DualMomentum, "etf_trend": ETFTrend}
        if (not config["assets"]["etfs"] or strategy_name not in strategies or
            not config["strategies"].get(strategy_name) or strategy_name not in self.settings.paper_admitted):
            raise ValueError("Enable an admitted ETF strategy in Strategies and Risk & controls")
        if mode == "live":
            reasons = self.settings.gate_status()["reasons"]
            if reasons:
                raise ValueError("Live gate locked. " + " ".join(reasons))
            if broker != "alpaca" or not config["live_etfs_enabled"] or strategy_name != "dual_momentum":
                raise ValueError("Enable live ETFs in Risk & controls. The live route supports Alpaca dual momentum only.")
        halt = self.settings.halt_status()
        if halt["halted"]:
            raise ValueError("Risk halt. " + halt["reason"])
        now = datetime.now(ZoneInfo("America/New_York"))
        minute = now.hour * 60 + now.minute - (9 * 60 + 30)
        if now.weekday() > 4 or minute < 15 or minute >= 390:
            raise ValueError("New entries require an open US trading session after 9:45 a.m. Eastern")
        adapter = self._alpaca(mode) if broker == "alpaca" else self._ibkr(config)
        previous_session = None
        if broker == "alpaca":
            try:
                clock = adapter.clock()
                stamp = datetime.fromisoformat(clock["timestamp"].replace("Z", "+00:00"))
                open_now = clock["is_open"] is True and stamp.tzinfo and abs(now - stamp) <= timedelta(minutes=2)
            except (KeyError, TypeError, ValueError, AttributeError):
                open_now = False
            if not open_now:
                raise ValueError("Alpaca does not report an open US trading session with a current clock")
            session_dates = [row["date"] for row in adapter.calendar((now.date() - timedelta(days=7)).isoformat(),
                                                                     now.date().isoformat())
                             if row.get("date") and row["date"] < now.date().isoformat()]
            if not session_dates:
                raise ValueError("Alpaca could not confirm the previous US session")
            previous_session = max(session_dates)
        histories = self._market_histories(["SPY", "QQQ"], require_current=True)
        from .data import align
        dates, bars = align(histories)
        index = len(dates) - 1
        day = now.date().isoformat()
        if not 0 < (now.date() - date.fromisoformat(dates[-1])).days <= 4:
            raise ValueError("A recent completed daily history is required. Refresh research data.")
        if previous_session and dates[-1] != previous_session:
            raise ValueError(f"The daily history is stale. The most recent completed session was {previous_session}.")
        rule = strategies[strategy_name]()
        target = rule.target(bars, index, {}, {})
        if not target:
            raise ValueError("The selected rule targets cash. There is no entry proposal.")
        symbol = max(target, key=target.get)
        conid = None
        if broker == "ibkr":
            conid, exchange = adapter.contract(symbol)
            if not adapter.trading_window(symbol, conid, exchange, now):
                raise ValueError("IBKR does not report an open regular session for this ETF")
            quote = adapter.executable_quote(conid)
        else:
            quote = adapter.latest_iex_quote(symbol).get("quote") or {}
        bid, ask = broker_number(quote.get("bp")), broker_number(quote.get("ap"))
        try:
            stamp = quote["t"]
            quoted_at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if not quoted_at.tzinfo or abs(datetime.now(timezone.utc) - quoted_at) > timedelta(minutes=5):
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError):
            raise ValueError("Broker quote is missing a current timestamp. Wait for a fresh quote before proposing an order.") from None
        if bid is None or ask is None or not 0 < bid <= ask:
            raise ValueError("The broker did not provide an executable bid and ask")
        account = adapter.account()
        if account.get("trading_blocked") or account.get("account_blocked"):
            raise ValueError("The broker account currently blocks trading. Check its status in Brokers.")
        scope = "ibkr:paper" if broker == "ibkr" else f"alpaca:{mode}"
        equity, cash, risk_state = self._observe_broker_equity(mode, account, broker)
        if fixed_order and fixed_order.get("account_id") not in (None, account["id"]):
            raise ValueError("The connected account changed. Generate a new proposal.")
        positions = adapter.positions()
        if not isinstance(positions, list):
            raise ValueError("The broker did not provide a complete positions snapshot")
        holding_values = {}
        for position in positions:
            value = broker_number(position.get("market_value"))
            held_symbol = position.get("symbol")
            if value is None or not held_symbol:
                raise ValueError("A broker position is missing its ticker or value")
            holding_values[held_symbol] = holding_values.get(held_symbol, 0) + abs(value)
        if any(holding_values.get(ticker) for ticker in ("SPY", "QQQ")) or (
                conid and any(str(row.get("conid")) == str(conid) for row in positions)):
            raise ValueError("An ETF strategy position is already open. Review its exit orders at the broker.")
        active = adapter.open_orders() if broker == "alpaca" else adapter.orders()
        if not isinstance(active, list):
            raise ValueError("The broker did not provide a complete order snapshot")
        if broker == "alpaca" and active or broker == "ibkr" and any(
            normalized_ibkr_status(row) not in {"filled", "canceled", "rejected", "expired"} for row in active):
            raise ValueError("The broker has a working order. Review it before adding exposure.")
        portfolio = Portfolio(equity, cash, sum(holding_values.values()), holding_values)
        mid = (bid + ask) / 2
        volatility = atr(bars[symbol], index)
        allowance = max(mid * 0.0003, 0.05 * volatility)
        limit = fixed_order["limit"] if fixed_order else round(mid + allowance, 2)
        stop = fixed_order["stop"] if fixed_order else round(limit - 2 * volatility, 2)
        target_price = fixed_order["target"] if fixed_order else round(limit + 2 * (limit - stop), 2)
        intent = TradeIntent(symbol, "etf", "long", limit, volatility, stop, limit, bid, ask,
                             int(mean(bar.volume for bar in bars[symbol][index-19:index+1])),
                             minutes_after_open=minute)
        def record_admission(kind, reason, details):
            self.settings.log(kind, reason, {**details, "mode": mode, "broker": broker})

        decision = assess_and_record(intent, portfolio, RiskConfig(**config["risk"]), risk_state, day, record_admission)
        self.settings.save_risk_state("paper" if scope == "alpaca:paper" else mode if broker == "alpaca" else scope,
                                      risk_state)
        if not decision.allowed:
            raise ValueError("Risk engine blocked entry. " + "; ".join(decision.reasons))
        if mode == "live":
            from math import floor as whole_units
            allocation = config["live_capital"]
            available_loss = equity - (risk_state.absolute_loss_floor or equity)
            units = min(decision.units,
                        whole_units(allocation * config["risk"]["max_position"] / limit),
                        whole_units(allocation * config["risk"]["risk_per_trade"] / (limit - stop)),
                        whole_units(available_loss / (limit - stop)))
            if units < 1:
                raise ValueError("Configured live capital or remaining loss budget does not permit one share")
            decision = type(decision)(True, units, (), units * (limit - stop),
                                      decision.sizing_reason + ". Capped by your live capital and remaining loss budget.")
        if strategy_name == "dual_momentum":
            momentum = bars[symbol][index].close / bars[symbol][index - 252].close - 1
            peer = "QQQ" if symbol == "SPY" else "SPY"
            peer_momentum = bars[peer][index].close / bars[peer][index - 252].close - 1
            reason = f"{symbol} had positive 252-session momentum of {momentum:.1%}, compared with {peer} at {peer_momentum:.1%}."
        else:
            reason = f"{symbol} closed above its previous 120-session closing high."
        explanation = f"{reason} The risk engine allowed {decision.units} shares with a stop based on recent price swings."
        return adapter, config, {"symbol": symbol, "mode": mode, "broker": broker, "account_id": account["id"],
                                 "conid": conid, "units": decision.units, "limit": limit, "stop": stop,
                                 "target": target_price, "risk_dollars": decision.risk_dollars,
                                 "sizing": decision.sizing_reason, "signal_date": dates[-1], "quote_time": stamp,
                                 "mid_price": mid, "strategy": strategy_name, "reason": reason,
                                 "explanation": explanation}, decision

    def propose_alpaca_order(self, strategy="dual_momentum"):
        return self.propose_order(strategy, broker="alpaca")

    def propose_order(self, strategy="dual_momentum", *, broker=None):
        if not isinstance(strategy, str):
            raise ValueError("Choose an ETF strategy")
        with self.lock:
            config = self.settings.get()
            mode, selected = config["mode"], config["broker"]
            broker = broker or selected
            if broker == "fidelity":
                raise ValueError("Fidelity is manual. Use Show manual Fidelity signal.")
            if self.settings.has_unresolved_order(None, mode):
                raise ValueError("An earlier entry order is unresolved. Discard an unsent proposal or sync the broker first.")
            if broker == "alpaca" and strategy == "dual_momentum":
                _, config, proposal, _ = self._alpaca_entry_context(mode)
            else:
                _, config, proposal, _ = self._entry_context(broker, mode, None, strategy)
            now = datetime.now(timezone.utc)
            proposal_id = "growthdesk-" + uuid4().hex
            self.settings.put_proposal(proposal_id, now.isoformat(),
                                       (now + timedelta(minutes=10)).isoformat(), mode, proposal)
            if broker == "alpaca" and config[f"{mode}_approval"]["etfs"] == "auto":
                return self.approve_order(proposal_id, auto=True)
            return {"id": proposal_id, "status": "pending manual approval", "proposal": proposal}

    def approve_alpaca_order(self, proposal_id: str, *, auto=False):
        return self.approve_order(proposal_id, auto=auto)

    def approve_order(self, proposal_id: str, *, auto=False):
        with self.lock:
            proposal = self.settings.claim_proposal(proposal_id)
            mode = proposal["mode"]
            broker = proposal.get("broker", "alpaca")
            strategy = proposal["strategy"]
            try:
                if broker == "alpaca" and strategy == "dual_momentum":
                    adapter, config, fresh, decision = self._alpaca_entry_context(mode, fixed_order=proposal)
                else:
                    adapter, config, fresh, decision = self._entry_context(broker, mode, proposal, strategy)
                if (fresh["symbol"] != proposal["symbol"] or fresh["signal_date"] != proposal["signal_date"] or
                    fresh.get("conid") != proposal.get("conid")):
                    raise ValueError("The signal changed. Generate a new proposal.")
                if abs(fresh["mid_price"] / proposal["mid_price"] - 1) > 0.0025:
                    raise ValueError("Quote moved more than 0.25%. Generate a new proposal.")
                if decision.units < proposal["units"]:
                    raise ValueError("The risk budget changed. Generate a new proposal to review the new size.")
                if auto and (broker != "alpaca" or config[f"{mode}_approval"]["etfs"] != "auto"):
                    raise ValueError("This order requires manual approval")
                order = {key: proposal[key] for key in ("symbol", "units", "limit", "stop", "target")}
                if broker == "ibkr":
                    result = adapter.submit_bracket(**order, conid=proposal["conid"], client_id=proposal_id,
                                                    risk=decision, approved=not auto)
                else:
                    result = adapter.submit_long_bracket(**order, client_id=proposal_id, risk=decision,
                                                         approved=not auto, gate=self.settings.evidence(config),
                                                         auto=auto, trade_type="etfs")
                self.settings.finish_proposal(proposal_id, "submitted",
                                              {"broker_id": result.get("id"), "leg_ids": result.get("leg_ids"),
                                               "message": "Broker accepted order", "approval": "auto" if auto else "manual"})
                return {"id": proposal_id, "status": "submitted", "broker_order_id": result.get("id")}
            except (ValueError, BrokerError) as error:
                status = "unknown" if isinstance(error, OrderUncertain) else "rejected" if isinstance(error, OrderRejected) else "blocked"
                self.settings.finish_proposal(proposal_id, status, {"message": str(error)})
                raise
            except Exception:
                self.settings.finish_proposal(proposal_id, "unknown", {"message": "Unexpected submission response. Check the broker before trying again."})
                raise

    def _observe_broker_equity(self, mode: str, account: dict, broker="alpaca"):
        config = self.settings.get()
        equity, cash = broker_number(account.get("equity")), broker_number(account.get("cash"))
        if equity is None or cash is None:
            raise ValueError("The broker did not supply a valid equity and cash snapshot")
        scope = f"{broker}:{mode}"
        self.settings.bind_account(scope, account.get("id"))
        day = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
        risk_key = "ibkr:paper" if broker == "ibkr" else mode
        previous = broker_number(account.get("last_equity"))
        previous = previous if previous is not None and previous > 0 else equity
        floor = equity - config["max_acceptable_loss"] if mode == "live" and config["max_acceptable_loss"] else None
        state = self.settings.risk_state(risk_key, day, equity, previous, floor)
        was_halted, blocked_today = state.halted, state.blocked_today
        state.observe(day, equity, RiskConfig(**config["risk"]))
        self.settings.save_risk_state(risk_key, state)
        if state.blocked_today and not blocked_today:
            self.settings.log("daily_loss_halt", "Daily loss cap reached", {"broker": broker, "mode": mode, "date": day})
        if mode == "live" and ((state.halted and not was_halted) or (state.blocked_today and not blocked_today)):
            self.settings.record_risk_breach(day, "etfs", state.halt_reason or "Daily loss cap reached")
        return equity, cash, state

    def _reconcile_orders(self, adapter, mode: str, broker: str, orders: list[dict]) -> None:
        proposals = {row["id"]: row for row in self.settings.proposals() if row["mode"] == mode and
                     row["proposal"].get("broker", "alpaca") == broker}
        if broker == "ibkr":
            by_broker_id = {str((row["response"] or {}).get("broker_id")): key for key, row in proposals.items()
                            if (row["response"] or {}).get("broker_id")}
        for order in orders:
            if broker == "alpaca":
                client_id, status = order.get("client_order_id"), order.get("status")
                broker_id, filled_at = order.get("id"), order.get("filled_at")
                filled = broker_number(order.get("filled_qty")) or 0
                price = broker_number(order.get("filled_avg_price"))
            else:
                broker_id = str(order.get("orderId", ""))
                client_id = order.get("order_ref") or by_broker_id.get(broker_id)
                status = normalized_ibkr_status(order)
                filled = broker_number(order.get("filledQuantity")) or 0
                price = broker_number(order.get("avgPrice"))
                filled_at = None
            if client_id not in proposals:
                continue
            if broker == "alpaca" and status == "filled" and filled > 0 and broker_id and filled_at:
                day = datetime.fromisoformat(filled_at.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York")).date().isoformat()
                if mode == "paper":
                    self.settings.record_forward_fill(broker_id, day, "etfs", client_id=client_id)
                else:
                    self.settings.record_live_manual_fill(client_id, day, "etfs")
            self.settings.resolve_broker_order(client_id, status, filled, price)

    def review_unknown(self, proposal_id: str, reviewed: bool):
        if not reviewed:
            raise ValueError("Check the exact order at the broker before resolving it")
        with self.lock:
            row = next((row for row in self.settings.proposals() if row["id"] == proposal_id), None)
            if not row or row["status"] not in ("unknown", "submitting"):
                raise ValueError("This proposal no longer has an uncertain submission")
            proposal, mode = row["proposal"], row["mode"]
            config = self.settings.get()
            broker = proposal.get("broker", "alpaca")
            if config["mode"] != mode or config["broker"] != broker:
                raise ValueError("Select the broker and mode shown on the proposal before resolving it")
            if datetime.now(timezone.utc) - datetime.fromisoformat(row["expires_at"]) < timedelta(minutes=5):
                raise ValueError("Wait at least five minutes after the proposal expired before recording that no order exists")
            adapter = self._alpaca(mode) if broker == "alpaca" else self._ibkr(config)
            account = adapter.account()
            if proposal.get("account_id") not in (None, account.get("id")):
                raise ValueError("Reconnect the account shown on this proposal")
            if broker == "alpaca":
                try:
                    order = adapter.get_order_by_client_id(proposal_id)
                except OrderNotFound:
                    order = None
                if order:
                    self._reconcile_orders(adapter, mode, broker, [order])
                    return {"message": "Found the order at Alpaca and updated its status"}
                working = adapter.open_orders()
            else:
                orders = adapter.orders()
                order = next((item for item in orders if item.get("order_ref") == proposal_id), None)
                if order:
                    self._reconcile_orders(adapter, mode, broker, [order])
                    return {"message": "Found the order at IBKR and updated its status"}
                working = [item for item in orders if normalized_ibkr_status(item) not in ("canceled", "filled", "rejected", "expired")]
            positions = adapter.positions()
            if working or any(item.get("symbol") in ("SPY", "QQQ") or
                              proposal.get("conid") and item.get("conid") == proposal["conid"] for item in positions):
                raise ValueError("The broker still reports a working order or matching position. Keep the entry blocked and review it at the broker.")
            self.settings.finish_uncertain(proposal_id)
            return {"message": "Recorded your review and the broker check. The uncertain ticket was closed locally."}

    def sync_ibkr_paper(self):
        with self.lock:
            adapter = self._ibkr(self.settings.get())
            equity, _, state = self._observe_broker_equity("paper", adapter.account(), "ibkr")
            self._reconcile_orders(adapter, "paper", "ibkr", adapter.orders())
            return {"equity": equity, "risk": self.settings.halt_status(), "daily_halt": state.blocked_today,
                    "forward_gate": self.settings.gate_status(),
                    "mark_message": "IBKR paper account and orders synced. The live gate uses Alpaca paper evidence."}

    def sync_alpaca_paper(self):
        with self.lock:
            adapter = self._alpaca("paper")
            account = adapter.account()
            equity, _, state = self._observe_broker_equity("paper", account)
            self._reconcile_orders(adapter, "paper", "alpaca", adapter.orders())
            now = datetime.now(ZoneInfo("America/New_York"))
            day = now.date().isoformat()
            latest = None
            message = "Paper account synced. Completed-session equity is saved after the market closes."
            if self.settings.forward_summary().get("date") != day and now.weekday() < 5:
                session = next((item for item in adapter.calendar(day, day) if item.get("date") == day), None)
                if session:
                    end = datetime.fromisoformat(day + "T" + session["close"]).replace(tzinfo=now.tzinfo)
                    if end + timedelta(minutes=15) <= now:
                        histories = self._market_histories(["SPY", "QQQ"], refresh=True)
                        if all(histories[symbol][-1].date == day for symbol in ("SPY", "QQQ")):
                            closing_equity = adapter.daily_equity(day)
                            self.settings.record_forward_mark(day, closing_equity, histories["SPY"][-1].close,
                                                              histories["QQQ"][-1].close)
                            latest, message = day, "Recorded today's completed-session paper equity"
                        else:
                            message = "Account synced. Today's SPY and QQQ closes are not available yet."
            return {"equity": equity, "paper_date": latest, "mark_recorded": bool(latest), "mark_message": message,
                    "daily_halt": state.blocked_today, "forward_gate": self.settings.gate_status(),
                    "risk": self.settings.halt_status()}

    def sync_paper(self):
        if self.settings.get()["broker"] == "ibkr":
            return self.sync_ibkr_paper()
        if self.settings.get()["broker"] == "fidelity":
            raise ValueError("Choose Alpaca or IBKR in Brokers to sync a paper account")
        return self.sync_alpaca_paper()

    def sync_alpaca_live(self):
        with self.lock:
            adapter = self._alpaca("live")
            equity, _, state = self._observe_broker_equity("live", adapter.account())
            self._reconcile_orders(adapter, "live", "alpaca", adapter.orders())
            return {"equity": equity, "daily_halt": state.blocked_today,
                    "risk": self.settings.halt_status(), "forward_gate": self.settings.gate_status()}

    def resume_after_review(self, acknowledged: bool):
        if not acknowledged:
            raise ValueError("Review the broker account before re-enabling entries")
        with self.lock:
            config = self.settings.get()
            mode, broker = config["mode"], config["broker"]
            if broker == "fidelity":
                raise ValueError("Switch to the paper or live account that caused the halt")
            adapter = self._ibkr(config) if broker == "ibkr" else self._alpaca(mode)
            equity, _, _ = self._observe_broker_equity(mode, adapter.account(), broker)
            return self.settings.review_and_resume("ibkr:paper" if broker == "ibkr" else mode, equity, acknowledged)


def normalized_ibkr_status(row):
    status = str(row.get("status", "")).replace(" ", "").lower()
    if status in ("filled", "rejected", "expired"):
        return status
    if status in ("cancelled", "canceled", "apicancelled"):
        return "canceled"
    if (broker_number(row.get("filledQuantity")) or 0) > 0:
        return "partially_filled"
    return "submitted"


class Handler(BaseHTTPRequestHandler):
    service: Service
    token: str

    def _authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        return compare_digest(header.encode(), ("Bearer " + self.token).encode())

    def _send(self, status: int, payload, content_type="application/json"):
        body = (json.dumps(payload, allow_nan=False, default=json_timestamp).encode() if content_type == "application/json"
                else payload.encode())
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _dispatch(self, method: str):
        if not self._authorized():
            self._send(401, {"error": "Unauthorized local client"})
            return
        path = urlsplit(self.path).path
        try:
            if method == "GET":
                routes = {
                    "/status": self.service.status,
                    "/settings": self.service.settings.get,
                    "/gate": self.service.settings.gate_status,
                    "/monitor/summary": self.service.settings.forward_summary,
                    "/monitor/status": self.service.monitor.snapshot,
                    "/risk/status": self.service.settings.halt_status,
                    "/research": self.service.research,
                    "/paper": self.service.paper_summary,
                    "/paper/detail": self.service.paper_detail,
                    "/ollama/status": self.service.ollama_status,
                    "/ollama/result": self.service.ollama_result,
                    "/ollama/notes": lambda: {"notes": self.service.settings.model_research_notes()},
                    "/broker/keys-status": lambda: {"available": self.service.broker_secrets.available()},
                    "/feeds": self.service.feeds_status,
                    "/scenario": self.service.scenario_status,
                    "/stocks": self.service.stock_research_status,
                    "/market-research": self.service.market_research_status,
                    "/market-research/quick": self.service.quick_view_status,
                    "/holdings/manual": lambda: {"holdings": self.service.settings.manual_holdings()},
                    "/holdings/manual/risk": self.service.manual_holdings_risk,
                    "/orders": lambda: {"orders": self.service.settings.proposals()},
                    "/orders/check": self.service.order_check,
                    "/fidelity/signal": self.service.manual_fidelity_signal,
                    "/fidelity/account": lambda: FidelityReadOnlyAdapter(self.service.audit, secrets=self.service.broker_secrets).account(),
                    "/fidelity/positions": lambda: FidelityReadOnlyAdapter(self.service.audit, secrets=self.service.broker_secrets).positions(),
                    "/fidelity/balances": lambda: FidelityReadOnlyAdapter(self.service.audit, secrets=self.service.broker_secrets).balances(),
                    "/fidelity/transactions": lambda: FidelityReadOnlyAdapter(self.service.audit, secrets=self.service.broker_secrets).transactions(),
                }
                if path == "/events.csv":
                    self._send(200, self.service.settings.export_events(), "text/csv")
                elif path == "/broker/events.csv":
                    self._send(200, self.service.audit.export_csv(), "text/csv")
                elif path == "/paper/events.csv":
                    output = io.StringIO()
                    writer = csv.writer(output)
                    writer.writerow(["epoch", "recorded_at", "event_date", "kind", "details"])
                    for event in self.service.paper.events("historical-dual"):
                        writer.writerow([event["epoch"], event["recorded_at"], event["event_date"],
                                         event["kind"], json.dumps(event["details"], sort_keys=True)])
                    self._send(200, output.getvalue(), "text/csv")
                elif path in routes:
                    self._send(200, routes[path]())
                else:
                    self._send(404, {"error": "Unknown local route"})
                return
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                self._send(415, {"error": "Send application/json"})
                return
            size = int(self.headers.get("Content-Length", "0"))
            if size < 0 or size > 64_000:
                self._send(413, {"error": "Request is too large"})
                return
            body = json.loads(self.rfile.read(size)) if size else {}
            if not isinstance(body, dict):
                raise ValueError("The local request needs a JSON object")
            if path == "/settings":
                with self.service.lock:
                    key = body.get("path", "")
                    if not isinstance(key, str):
                        raise ValueError("Choose a valid setting")
                    applied, reason, config = self.service.settings.update(key, body.get("value"))
                if applied and key == "monitor_enabled" and config["monitor_enabled"]:
                    self.service.monitor.wake.set()
                self._send(200 if applied else 409,
                           {"applied": applied, "reason": reason, "error": None if applied else reason, "settings": config,
                            "gate": self.service.settings.gate_status()})
            elif path == "/research/refresh":
                self._send(200, self.service.refresh_research())
            elif path == "/paper/replay":
                self._send(200, self.service.replay(body.get("confirm_reset") is True, body.get("strategy", "dual_momentum")))
            elif path == "/paper/sync":
                self._send(200, self.service.sync_paper())
            elif path == "/monitor/check":
                self._send(200, self.service.monitor.check())
            elif path == "/broker/keys":
                self._send(200, self.service.load_broker_secrets(body.get("values")))
            elif path == "/broker/check-paper":
                self._send(200, self.service.paper_connection_status())
            elif path == "/feeds/refresh":
                self._send(200, self.service.refresh_feeds())
            elif path == "/scenario/run":
                self._send(200, self.service.run_scenario(body.get("symbol")))
            elif path == "/stocks/compare":
                self._send(200, self.service.compare_stock_watchlist())
            elif path == "/market-research/refresh":
                self._send(200, self.service.refresh_market_research())
            elif path == "/market-research/quick":
                self._send(200, self.service.assess_quick_view(body.get("amount"), body.get("focus_symbol")))
            elif path == "/holdings/manual/add":
                self._send(200, {"holding": self.service.settings.add_manual_holding(
                    body.get("symbol"), body.get("quantity"), body.get("acquired_on"))})
            elif path == "/holdings/manual/remove":
                self.service.settings.remove_manual_holding(body.get("id"))
                self._send(200, {"removed": True})
            elif path == "/holdings/manual/refresh-risk":
                self._send(200, self.service.manual_holdings_risk(refresh=True))
            elif path == "/ollama/prepare":
                self._send(200, self.service.prepare_ollama_share(
                    body.get("sections"), include_preview=body.get("include_preview") is not False))
            elif path == "/ollama/notes/save":
                self._send(200, self.service.save_ollama_note())
            elif path == "/ollama/ask":
                self._send(200, self.service.ask_ollama(body.get("model"), body.get("question"),
                                                        body.get("share_id")))
            elif path == "/ollama/configure-local-only":
                self._send(200, self.service.configure_ollama_local_only())
            elif path == "/paper/forward-report/view":
                self._send(200, self.service.settings.forward_report(mark_viewed=True))
            elif path == "/broker/snapshot":
                self._send(200, self.service.broker_snapshot())
            elif path == "/live/sync":
                self._send(200, self.service.sync_alpaca_live())
            elif path == "/risk/review-resume":
                self._send(200, self.service.resume_after_review(body.get("acknowledged") is True))
            elif path == "/orders/propose":
                self._send(200, self.service.propose_order(body.get("strategy", "dual_momentum")))
            elif path == "/orders/approve":
                self._send(200, self.service.approve_order(body.get("id", "")))
            elif path == "/orders/discard":
                self._send(200, self.service.settings.discard_proposal(body.get("id", "")))
            elif path == "/orders/review-unknown":
                self._send(200, self.service.review_unknown(body.get("id", ""), body.get("reviewed") is True))
            elif path == "/fidelity/connect":
                self._send(200, {"url": FidelityReadOnlyAdapter(self.service.audit, secrets=self.service.broker_secrets).connection_url()})
            else:
                self._send(404, {"error": "Unknown local route"})
        except (ValueError, BrokerError) as error:
            self.service.settings.log("service_error", str(error), {"route": path})
            self._send(409, {"error": str(error)})
        except Exception as error:
            self.service.settings.log("service_error", type(error).__name__, {"route": path})
            self._send(503, {"error": f"Local service failed ({type(error).__name__}); check Journal diagnostics"})

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def log_message(self, format, *args):
        # Access tokens, request bodies, and broker data are never written to stdout.
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=app_data_dir())
    parser.add_argument("--report-dir", type=Path, default=Path(__file__).parents[1] / "reports")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--advisor-data-dir", type=Path)
    parser.add_argument("--parent-pid", type=int)
    args = parser.parse_args()
    token = os.environ.get("GROWTHDESK_LOCAL_TOKEN", "")
    if len(token) < 32:
        raise SystemExit("A long local client token is required")
    if args.parent_pid and args.parent_pid != os.getppid():
        raise SystemExit("The native launcher is no longer running")
    os.umask(0o077)
    args.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (args.data_dir / "service.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another GrowthDesk window owns these files. Quit that copy and click Retry.") from None
        advisor, service, server = None, None, None
        try:
            upgrade = stop_legacy(args.data_dir, args.advisor_data_dir) if args.ready_file else ""
            service = Service(args.data_dir, args.report_dir, Path(__file__).parents[1] / "tests")
            handler = type("GrowthDeskHandler", (Handler,), {"service": service, "token": token})
            server = HTTPServer(("127.0.0.1", args.port), handler)
            if args.advisor_data_dir:
                from .embedded import EmbeddedAdvisor
                advisor = EmbeddedAdvisor(args.advisor_data_dir, token)
            if args.ready_file:
                ready = {"port": server.server_port, "advisor_port": advisor.port if advisor else None,
                         "version": service.status()["version"], "upgrade": upgrade}
                temporary = args.ready_file.with_suffix(".tmp")
                temporary.write_text(json.dumps(ready))
                temporary.replace(args.ready_file)
            stopped = Event()

            def watch_launcher():
                while not stopped.wait(1):
                    if os.getppid() != args.parent_pid:
                        server.shutdown()
                        return

            if args.parent_pid:
                Thread(target=watch_launcher, daemon=True).start()
            signal.signal(signal.SIGTERM, lambda *_: Thread(target=server.shutdown, daemon=True).start())
            try:
                print(f"GrowthDesk service on 127.0.0.1:{server.server_port}", flush=True)
                server.serve_forever()
            finally:
                stopped.set()
        except RuntimeError as error:
            raise SystemExit(str(error)) from None
        finally:
            if advisor:
                advisor.close()
            if server:
                server.server_close()
            if service:
                service.close()


def json_timestamp(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError("Unsupported value in local API result")


if __name__ == "__main__":
    main()
