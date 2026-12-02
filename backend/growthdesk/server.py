"""Token-protected localhost service for the native macOS client."""
from __future__ import annotations

import argparse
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
from urllib.parse import urlsplit
import json
import os
import unittest
from .brokers import AlpacaAdapter, BrokerAudit, BrokerError, BrokerSecrets, FidelityReadOnlyAdapter, IBKRPaperAdapter
from .data import MarketStore, app_data_dir, fetch_yahoo, load_universe
from .paper import PaperJournal
from .paper_replay import run_historical_paper, atr
from .ollama import OllamaLocal
from .feeds import FeedCache
from .research import generate
from .scenarios import run_scenarios
from .settings import SettingsStore
from .strategies import DualMomentum
from .risk import RiskConfig, TradeIntent, Portfolio, assess


class Service:
    def __init__(self, data_dir: Path, report_dir: Path, tests_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        report_dir.mkdir(parents=True, exist_ok=True)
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
        self.feeds = FeedCache(data_dir / "feeds.json")
        self.feed_last_error = ""
        self.feed_refresh_lock = RLock()
        self.feed_stop = Event()
        self.feed_thread = Thread(target=self._feed_loop, daemon=True)
        self.feed_thread.start()

    def close(self):
        self.feed_stop.set()
        self.feed_thread.join(timeout=2)
        self.settings.close()
        self.audit.close()
        self.paper.close()
        self.market.close()

    def status(self):
        source = self.market.source("SPY")
        return {"service": "GrowthDesk", "mode": self.settings.get()["mode"],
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

    def ollama_status(self):
        return self.ollama.status()

    def configure_ollama_local_only(self):
        result = self.ollama.configure_local_only()
        self.settings.log("ollama_local_only", "Enabled Ollama local-only configuration", {})
        return result

    def ollama_result(self):
        with self.ollama_lock:
            return dict(self.ollama_job)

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
        report = run_scenarios(histories, symbol)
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

    def prepare_ollama_share(self, sections: list[str]):
        allowed = {"results", "scenario", "feeds"}
        if (not isinstance(sections, list) or not sections or len(sections) > 3 or
            any(not isinstance(section, str) or section not in allowed for section in sections) or
            len(set(sections)) != len(sections)):
            raise ValueError("Choose the results, scenario, or feed sections to share")
        context = {"prepared_at": datetime.now(timezone.utc).isoformat(),
                   "section_names": sections}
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
                "historical_paper": {key: paper.get(key) for key in
                                     ("start", "end", "total_return", "sharpe", "sortino",
                                      "max_drawdown", "underperformed_spy", "benchmark", "model")},
                "forward_paper": self.settings.forward_summary(),
                "live_gate": self.settings.gate_status(),
                "risk_halt": self.settings.halt_status()}
        if "scenario" in sections:
            if not self.scenario_report:
                raise ValueError("Run a local scenario test before sharing its results")
            context["scenario"] = self.scenario_report
        if "feeds" in sections:
            ids = self.settings.get()["ai_sources"]
            if not ids:
                raise ValueError("Enable at least one source before sharing feed headlines")
            context["feeds"] = self.feeds.model_context(ids)
        share_id = uuid4().hex
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
        with self.ollama_lock:
            self.ollama_prepared = {"id": share_id, "context": context,
                                    "expires_at": expires_at}
        return {"id": share_id, "expires_at": expires_at.isoformat(),
                "sections": sections, "preview": context,
                "note": "Nothing has been sent to Ollama. Review this snapshot and confirm one use."}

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
                    raise ValueError("Preview the selected data again before sharing it")
                context = prepared["context"]
                self.ollama_prepared = None  # one-time, explicit consent
            job_id = uuid4().hex
            self.ollama_job = {"id": job_id, "model": model, "status": "working"}
        self.settings.log("ollama_question", "Asked local read-only model",
                          {"model": model, "shared_sections": context.get("section_names", [])})

        def answer_in_background():
            try:
                answer = self.ollama.chat(model, question, context)
                result = {"id": job_id, "model": model, "status": "done", "answer": answer}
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
            return {"fills": [], "equity_curve": []}
        _, account = saved
        first_date = account.equity_curve[0][0]
        dates = [day for day, _ in account.equity_curve]
        comparisons = {}
        for symbol in ("SPY", "QQQ"):
            lookup = {bar.date: bar.close for bar in self.market.get(symbol)}
            if len(dates) > 1 and all(day in lookup for day in dates):
                entry = lookup[dates[1]]
                comparisons[symbol] = [[day, account.starting_cash if index == 0 else
                                        account.starting_cash / 1.001 * lookup[day] / entry]
                                       for index, day in enumerate(dates)]
        return {"fills": [asdict(fill) for fill in account.fills],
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

    def replay(self, confirm_reset: bool):
        with self.lock:
            old = self.paper.load("historical-dual")
            if old and not confirm_reset:
                raise ValueError("This replaces the historical paper account. Confirm a reset in the app.")
            histories = self._market_histories(["SPY", "QQQ"])
            account, report, events = run_historical_paper(histories)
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
            if mode != "paper" or not config["ibkr_paper_account_id"]:
                raise ValueError("Set an IBKR paper DU account before reading the Gateway")
            adapter = IBKRPaperAdapter(self.audit, config["ibkr_paper_account_id"])
            return {"broker": name, "mode": "paper", "account": adapter.account(),
                    "positions": adapter.positions(), "orders": adapter.orders()}
        adapter = FidelityReadOnlyAdapter(self.audit, secrets=self.broker_secrets)
        holdings = []
        for group in adapter.positions():
            payload = group["positions"]
            records = payload.get("results", []) if isinstance(payload, dict) else payload
            for row in records:
                instrument = row.get("symbol", {})
                symbol = instrument.get("symbol", "unknown") if isinstance(instrument, dict) else str(instrument)
                holdings.append({"symbol": symbol, "qty": str(row.get("units", row.get("quantity", "—"))),
                                 "market_value": str(row.get("market_value", "—")),
                                 "account_id": group["account_id"]})
        return {"broker": "fidelity", "mode": "manual read-only", "account": adapter.account(),
                "positions": holdings, "orders": []}

    def _alpaca_entry_context(self, mode: str, fixed_order: dict | None = None):
        config = self.settings.get()
        if config["mode"] != mode or config["broker"] != "alpaca":
            raise ValueError("Select the matching Alpaca account mode before proposing an order")
        if (not config["assets"]["etfs"] or not config["strategies"]["dual_momentum"] or
            "dual_momentum" not in self.settings.paper_admitted):
            raise ValueError("ETF and dual momentum must be enabled and admitted by the current research report")
        if mode == "live":
            reasons = self.settings.gate_status()["reasons"]
            if reasons:
                raise ValueError("Live gate locked: " + " ".join(reasons))
        new_york = datetime.now(ZoneInfo("America/New_York"))
        minute = new_york.hour * 60 + new_york.minute - (9 * 60 + 30)
        if new_york.weekday() > 4 or minute < 15 or minute >= 390:
            raise ValueError("New entries require an open US trading session after 9:45 a.m. Eastern")
        histories = self._market_histories(["SPY", "QQQ"], require_current=True)
        from .data import align
        dates, bars = align(histories)
        index = len(dates) - 1
        last_date = date.fromisoformat(dates[-1])
        if (new_york.date() - last_date).days > 4:
            raise ValueError("Adjusted daily history is stale; refresh research data")
        target = DualMomentum().target(bars, index, {}, {})
        if not target:
            raise ValueError("Dual momentum currently targets cash; no entry is proposed")
        symbol = next(iter(target))
        adapter = AlpacaAdapter(paper=mode == "paper", audit=self.audit, secrets=self.broker_secrets)
        quote_payload = adapter.latest_iex_quote(symbol)
        quote = quote_payload.get("quote") or {}
        bid, ask = float(quote.get("bp") or 0), float(quote.get("ap") or 0)
        stamp = quote.get("t") or ""
        try:
            quoted_at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("The free IEX quote has no valid timestamp") from None
        if quoted_at.tzinfo is None:
            raise ValueError("The free IEX quote has no timezone")
        if abs(datetime.now(timezone.utc) - quoted_at) > timedelta(minutes=5):
            raise ValueError("IEX quote is stale; wait for a current quote")
        account = adapter.account()
        positions = adapter.positions()
        if any(position.get("symbol") in ("SPY", "QQQ") for position in positions):
            raise ValueError("An ETF strategy position is already open; review its broker bracket before a new entry")
        equity = float(account["equity"])
        cash = float(account["cash"])
        holding_values = {position["symbol"]: abs(float(position["market_value"]))
                          for position in positions}
        portfolio = Portfolio(equity, cash, sum(holding_values.values()), holding_values)
        mid = (bid + ask) / 2
        volatility = atr(bars[symbol], index)
        allowance = max(mid * 0.0003, 0.05 * volatility)
        limit = fixed_order["limit"] if fixed_order else round(mid + allowance, 2)
        stop = fixed_order["stop"] if fixed_order else round(limit - 2 * volatility, 2)
        target_price = fixed_order["target"] if fixed_order else round(limit + 2 * (limit - stop), 2)
        day = new_york.date().isoformat()
        floor = None
        if mode == "live":
            floor = equity - config["max_acceptable_loss"]
        risk_state = self.settings.risk_state(mode, day, equity, float(account.get("last_equity", equity)), floor)
        # Size against the worst allowed entry price, not the quote midpoint.
        intent = TradeIntent(symbol, "etf", "long", limit, volatility, stop, limit, bid, ask,
                             int(mean(bar.volume for bar in bars[symbol][index-19:index+1])),
                             minutes_after_open=minute)
        decision = assess(intent, portfolio, RiskConfig(**config["risk"]), risk_state, day)
        self.settings.save_risk_state(mode, risk_state)
        self.settings.log("risk_decision", "Approved" if decision.allowed else "; ".join(decision.reasons),
                          {"symbol": symbol, "mode": mode, "units": decision.units})
        if not decision.allowed:
            raise ValueError("Risk engine blocked entry: " + "; ".join(decision.reasons))
        if mode == "live":
            from math import floor as floor_units
            allocation = config["live_capital"]
            units = min(decision.units,
                        floor_units(allocation * config["risk"]["max_position"] / limit),
                        floor_units(allocation * config["risk"]["risk_per_trade"] / (limit - stop)))
            if units < 1:
                raise ValueError("Configured live capital does not permit one share within risk limits")
            decision = type(decision)(True, units, (), units * (limit - stop),
                                      decision.sizing_reason + "; capped by configured live capital")
        return adapter, config, {"symbol": symbol, "mode": mode, "units": decision.units,
                                 "limit": limit, "stop": stop, "target": target_price,
                                 "risk_dollars": decision.risk_dollars,
                                 "sizing": decision.sizing_reason,
                                 "signal_date": dates[-1], "quote_time": stamp, "mid_price": mid,
                                 "strategy": "dual_momentum",
                                 "reason": "Positive 252-session momentum; strongest of SPY and QQQ"}, decision

    def propose_alpaca_order(self):
        with self.lock:
            mode = self.settings.get()["mode"]
            adapter, config, proposal, decision = self._alpaca_entry_context(mode)
            if self.settings.has_unresolved_order(None, mode):
                raise ValueError("An earlier entry order is unresolved; reconcile it before using more risk budget")
            now = datetime.now(timezone.utc)
            proposal_id = "growthdesk-" + uuid4().hex
            self.settings.put_proposal(proposal_id, now.isoformat(),
                                       (now + timedelta(minutes=10)).isoformat(), mode, proposal)
            if config["paper_approval" if mode == "paper" else "live_approval"]["etfs"] == "auto":
                return self.approve_alpaca_order(proposal_id, auto=True)
            return {"id": proposal_id, "status": "pending manual approval", "proposal": proposal}

    def approve_alpaca_order(self, proposal_id: str, *, auto: bool = False):
        with self.lock:
            proposal = self.settings.claim_proposal(proposal_id)
            mode = proposal["mode"]
            try:
                adapter, config, fresh, decision = self._alpaca_entry_context(mode, fixed_order=proposal)
                if fresh["symbol"] != proposal["symbol"] or fresh["signal_date"] != proposal["signal_date"]:
                    raise ValueError("The signal changed; proposal blocked")
                if abs(fresh["mid_price"] / proposal["mid_price"] - 1) > 0.0025:
                    raise ValueError("Quote moved more than 0.25%; generate a new proposal")
                units = min(proposal["units"], decision.units)
                if units < 1:
                    raise ValueError("Risk budget no longer permits an entry")
                result = adapter.submit_long_bracket(
                    symbol=proposal["symbol"], units=units, limit=proposal["limit"],
                    stop=proposal["stop"], target=proposal["target"], client_id=proposal_id,
                    risk=decision, approved=not auto, gate=self.settings.evidence(config),
                    auto=auto, trade_type="etfs")
                self.settings.finish_proposal(proposal_id, "submitted",
                                              {"broker_id": result.get("id"), "message": "Broker accepted order",
                                               "approval": "auto" if auto else "manual"})
                return {"id": proposal_id, "status": "submitted", "broker_order_id": result.get("id")}
            except Exception as error:
                status = "unknown" if isinstance(error, BrokerError) else "blocked"
                self.settings.finish_proposal(proposal_id, status, {"message": str(error)})
                raise

    def sync_alpaca_paper(self):
        adapter = AlpacaAdapter(paper=True, audit=self.audit, secrets=self.broker_secrets)
        account = adapter.account()
        orders = adapter.orders()
        histories = self._market_histories(["SPY"], refresh=True)
        latest = histories["SPY"][-1]
        equity = float(account["equity"])
        local_now = datetime.now(ZoneInfo("America/New_York"))
        latest_day = date.fromisoformat(latest.date)
        age = (local_now.date() - latest_day).days
        mark_ready = (0 <= age <= 4 and
                      (age > 0 or (local_now.hour * 60 + local_now.minute) >= 16 * 60 + 15))
        mark_equity = (equity if age == 0 else float(account.get("last_equity", equity)))
        with self.lock:
            self._observe_broker_equity("paper", account)
            if mark_ready:
                self.settings.record_forward_mark(latest.date, mark_equity, latest.close)
            for order in orders:
                if (order.get("client_order_id", "").startswith("growthdesk-") and
                    order.get("status") == "filled"):
                    self.settings.record_forward_fill(order["id"],
                                                      order.get("filled_at", latest.date)[:10], "etfs",
                                                      client_id=order["client_order_id"])
                if order.get("client_order_id", "").startswith("growthdesk-"):
                    self.settings.resolve_broker_order(order["client_order_id"], order.get("status", ""))
        return {"equity": equity, "paper_date": latest.date, "mark_recorded": mark_ready,
                "mark_message": ("Recorded completed-session paper equity" if mark_ready else
                                 "No completed fresh SPY session is available for a forward mark yet"),
                "forward_gate": self.settings.gate_status(), "risk": self.settings.halt_status()}

    def _observe_broker_equity(self, mode: str, account: dict) -> None:
        config = self.settings.get()
        equity = float(account["equity"])
        previous_close = float(account.get("last_equity", equity))
        day = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
        floor = equity - config["max_acceptable_loss"] if mode == "live" and config["max_acceptable_loss"] else None
        state = self.settings.risk_state(mode, day, equity, previous_close, floor)
        was_halted, was_blocked = state.halted, state.blocked_today
        state.observe(day, equity, RiskConfig(**config["risk"]))
        self.settings.save_risk_state(mode, state)
        if mode == "live" and ((state.halted and not was_halted) or
                               (state.blocked_today and not was_blocked)):
            self.settings.record_risk_breach(day, "etfs", state.halt_reason or "Daily loss cap reached")

    def sync_alpaca_live(self):
        adapter = AlpacaAdapter(paper=False, audit=self.audit, secrets=self.broker_secrets)
        account = adapter.account()
        orders = adapter.orders()
        with self.lock:
            self._observe_broker_equity("live", account)
            for order in orders:
                client_id = order.get("client_order_id", "")
                if not client_id.startswith("growthdesk-"):
                    continue
                if order.get("status") == "filled":
                    self.settings.record_live_manual_fill(client_id,
                                                          order.get("filled_at", "")[:10], "etfs")
                self.settings.resolve_broker_order(client_id, order.get("status", ""))
        return {"equity": float(account["equity"]), "risk": self.settings.halt_status(),
                "forward_gate": self.settings.gate_status()}

    def resume_after_review(self, acknowledged: bool):
        if not acknowledged:
            raise ValueError("Review the broker account before re-enabling entries")
        mode = self.settings.get()["mode"]
        account = AlpacaAdapter(paper=mode == "paper", audit=self.audit,
                                secrets=self.broker_secrets).account()
        return self.settings.review_and_resume(mode, float(account["equity"]), acknowledged)


class Handler(BaseHTTPRequestHandler):
    service: Service
    token: str

    def _authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        return compare_digest(header, "Bearer " + self.token)

    def _send(self, status: int, payload, content_type="application/json"):
        body = (json.dumps(payload, allow_nan=False).encode() if content_type == "application/json"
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
                    "/risk/status": self.service.settings.halt_status,
                    "/research": self.service.research,
                    "/paper": self.service.paper_summary,
                    "/paper/detail": self.service.paper_detail,
                    "/ollama/status": self.service.ollama_status,
                    "/ollama/result": self.service.ollama_result,
                    "/broker/keys-status": lambda: {"available": self.service.broker_secrets.available()},
                    "/feeds": self.service.feeds_status,
                    "/scenario": self.service.scenario_status,
                    "/orders": lambda: {"orders": self.service.settings.proposals()},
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
            if path == "/settings":
                applied, reason, config = self.service.settings.update(body.get("path", ""), body.get("value"))
                self._send(200 if applied else 409,
                           {"applied": applied, "reason": reason, "settings": config,
                            "gate": self.service.settings.gate_status()})
            elif path == "/research/refresh":
                self._send(200, self.service.refresh_research())
            elif path == "/paper/replay":
                self._send(200, self.service.replay(body.get("confirm_reset") is True))
            elif path == "/paper/sync":
                self._send(200, self.service.sync_alpaca_paper())
            elif path == "/broker/keys":
                self._send(200, self.service.load_broker_secrets(body.get("values")))
            elif path == "/broker/check-paper":
                self._send(200, self.service.paper_connection_status())
            elif path == "/feeds/refresh":
                self._send(200, self.service.refresh_feeds())
            elif path == "/scenario/run":
                self._send(200, self.service.run_scenario(body.get("symbol")))
            elif path == "/ollama/prepare":
                self._send(200, self.service.prepare_ollama_share(body.get("sections")))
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
                self._send(200, self.service.propose_alpaca_order())
            elif path == "/orders/approve":
                self._send(200, self.service.approve_alpaca_order(body.get("id", "")))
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
    args = parser.parse_args()
    token = os.environ.get("GROWTHDESK_LOCAL_TOKEN", "")
    if len(token) < 32:
        raise SystemExit("A long local client token is required")
    service = Service(args.data_dir, args.report_dir, Path(__file__).parents[1] / "tests")
    handler = type("GrowthDeskHandler", (Handler,), {"service": service, "token": token})
    # Requests are serialized so the SQLite-backed stores cannot interleave writes.
    server = HTTPServer(("127.0.0.1", args.port), handler)
    try:
        print(f"GrowthDesk service on 127.0.0.1:{args.port}", flush=True)
        server.serve_forever()
    finally:
        server.server_close()
        service.close()


if __name__ == "__main__":
    main()
