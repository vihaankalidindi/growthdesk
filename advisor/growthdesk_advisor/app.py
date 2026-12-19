"""Localhost dashboard with private holdings and read-only market research."""
from __future__ import annotations

from decimal import Decimal
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from contextlib import asynccontextmanager
from hmac import compare_digest
from secrets import token_hex
import csv
import io
import os
import re
import sys
import asyncio
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field, field_validator

from .store import DuplicateTicker, PortfolioStore
from .analysis import analyze
from .market import MarketDataError, MarketProvider, make_provider
from .advisor import AdviceUnavailable, LocalModel, OllamaModel, candidates_for, fingerprint, render_pick, run_id
from .refresh import refresh_due
from .monitor import Monitor
from .notify import ConfiguredNotifier, Notifier
from .learning import learned_profile
from .benchmark import compare_static, refresh_spy
from .digest import generate_digest, generate_digest_if_due

STATIC = Path(__file__).parent / "index.html"
ICON = Path(__file__).parent / "app-icon.png"
if not ICON.exists():
    ICON = Path(__file__).parents[2] / "Assets/AppIcon.png"
TICKER = re.compile(r"[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,4})?")


def default_db_path() -> Path:
    configured = os.environ.get("GROWTHDESK_ADVISOR_DATA_DIR")
    if configured:
        return Path(configured).expanduser() / "portfolio.sqlite"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/GrowthDeskAdvisor/portfolio.sqlite"
    return Path.home() / ".local/share/GrowthDeskAdvisor/portfolio.sqlite"


class ProfileInput(BaseModel):
    risk_comfort: Literal["low", "medium", "high"]
    horizon_years: int = Field(ge=1, le=50)
    growth_goal: str = Field(min_length=2, max_length=80)
    max_position_pct: Decimal = Field(ge=1, le=100)
    max_sector_pct: Decimal = Field(ge=1, le=100)

    @field_validator("growth_goal")
    @classmethod
    def nonblank_goal(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 2:
            raise ValueError("Enter a growth goal")
        return value

    def stored(self) -> dict:
        return {**self.model_dump(exclude={"max_position_pct", "max_sector_pct"}),
                "max_position_pct": str(self.max_position_pct),
                "max_sector_pct": str(self.max_sector_pct)}


class HoldingInput(BaseModel):
    ticker: str
    shares: Decimal
    cost_basis: Decimal | None = None

    @field_validator("ticker")
    @classmethod
    def valid_ticker(cls, value: str) -> str:
        value = value.strip().upper()
        if not TICKER.fullmatch(value):
            raise ValueError("Enter a stock ticker such as AAPL or BRK.B")
        return value

    @field_validator("shares")
    @classmethod
    def valid_shares(cls, value: Decimal) -> Decimal:
        if not value.is_finite() or not 0 < value <= 1_000_000_000 or value.as_tuple().exponent < -8:
            raise ValueError("Shares must be positive with at most eight decimal places")
        return value

    @field_validator("cost_basis")
    @classmethod
    def valid_cost(cls, value: Decimal | None) -> Decimal | None:
        if value is not None and (not value.is_finite() or not 0 < value <= 1_000_000_000):
            raise ValueError("Average cost per share must be positive")
        return value

    def stored(self) -> dict:
        return {"ticker": self.ticker, "shares": str(self.shares),
                "cost_basis": str(self.cost_basis) if self.cost_basis is not None else None}


class CSVInput(BaseModel):
    csv_text: str = Field(min_length=1, max_length=262_144)


class AdvisorSettingsInput(BaseModel):
    model: str | None = Field(default=None, max_length=120)
    share_enabled: bool = False

    @field_validator("model")
    @classmethod
    def valid_model(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        if any(ord(character) < 32 for character in value):
            raise ValueError("Invalid model name")
        return value


class PortfolioMetaInput(BaseModel):
    cash_balance: Decimal = Field(ge=0, le=1_000_000_000)
    complete: bool = False

    @field_validator("cash_balance")
    @classmethod
    def finite_cash(cls, value: Decimal) -> Decimal:
        if not value.is_finite() or value.as_tuple().exponent < -2:
            raise ValueError("Cash must be a nonnegative dollar amount with at most two decimal places")
        return value


class MonitorSettingsInput(BaseModel):
    enabled: bool = False
    channel: Literal["local", "ntfy", "email"] = "local"
    timezone: str = Field(min_length=1, max_length=80)
    quiet_start: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    quiet_end: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    max_per_day: int = Field(ge=1, le=5)
    cooldown_hours: int = Field(ge=1, le=168)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Choose a valid time zone such as America/Chicago") from None
        return value


class DecisionInput(BaseModel):
    run_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    response: Literal["done", "dismiss", "remind"]
    reason: Literal["taxes", "risk", "cash", "research", "prefer_sector", "other"] | None = None


class ResetInput(BaseModel):
    confirm: bool


def parse_csv(value: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(value.lstrip("\ufeff"), newline=""))
    names = {name.strip().lower(): name for name in (reader.fieldnames or []) if name}
    ticker_col = names.get("ticker") or names.get("symbol")
    shares_col = names.get("shares") or names.get("quantity")
    cost_col = names.get("cost_basis") or names.get("average_cost")
    if not ticker_col or not shares_col:
        raise HTTPException(422, "CSV needs ticker and shares columns. Average cost is optional.")
    rows = []
    for number, raw in enumerate(reader, 2):
        if number > 501:
            raise HTTPException(422, "Import at most 500 holdings at a time")
        try:
            entry = HoldingInput(ticker=raw[ticker_col] or "", shares=raw[shares_col] or "",
                                 cost_basis=(raw.get(cost_col) or None) if cost_col else None)
        except (ValueError, KeyError):
            raise HTTPException(422, f"CSV row {number} has an invalid ticker, shares, or average cost") from None
        rows.append(entry.stored())
    if not rows:
        raise HTTPException(422, "CSV contains no holdings")
    return rows


def create_app(db_path: Path | None = None, *, allowed_hosts: set[str] | None = None,
               provider: MarketProvider | None = None, market_provider: str = "nasdaq",
               advisor_model: LocalModel | None = None, ollama_port: int = 11434,
               notifier: Notifier | None = None, background_scheduler: bool = False,
               local_token: str | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(active_app: FastAPI):
        scheduler = None
        if background_scheduler:
            from apscheduler.schedulers.asyncio import AsyncIOScheduler
            scheduler = AsyncIOScheduler(timezone="UTC")
            scheduler.add_job(active_app.state.monitor.run_once, "interval", minutes=5,
                              next_run_time=datetime.now(timezone.utc), id="growthdesk-monitor",
                              max_instances=1, coalesce=True)
            scheduler.add_job(generate_digest_if_due, "interval", hours=6,
                              args=[active_app.state.store], next_run_time=datetime.now(timezone.utc),
                              id="growthdesk-weekly-digest", max_instances=1, coalesce=True)
            scheduler.start()
            active_app.state.scheduler_running = True
        try:
            yield
        finally:
            if scheduler:
                scheduler.shutdown(wait=False)
            active_app.state.scheduler_running = False

    app = FastAPI(title="GrowthDesk Advisor", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.store = PortfolioStore(db_path or default_db_path())
    app.state.provider = provider or make_provider(market_provider)
    app.state.advisor_model = advisor_model or OllamaModel(ollama_port)
    app.state.monitor = Monitor(app.state.store, app.state.provider, notifier or ConfiguredNotifier())
    app.state.scheduler_running = False
    app.state.advisor_lock = asyncio.Lock()
    app.state.csrf = token_hex(32)
    hosts = allowed_hosts or {"localhost", "127.0.0.1"}

    @app.middleware("http")
    async def local_host_only(request: Request, call_next):
        if request.url.hostname not in hosts:
            return JSONResponse({"detail": "GrowthDesk is available on localhost only"}, status_code=400)
        first_load = False
        if local_token is not None:
            first_load = (request.method == "GET" and request.url.path == "/" and compare_digest(
                request.headers.get("Authorization", "").encode(), ("Bearer " + local_token).encode()))
            has_cookie = compare_digest(request.cookies.get("growthdesk_advisor", "").encode(), local_token.encode())
            if not first_load and not has_cookie:
                return JSONResponse({"detail": "Open Portfolio Advisor inside GrowthDesk"}, status_code=401)
        response = await call_next(request)
        if first_load:
            response.set_cookie("growthdesk_advisor", local_token, httponly=True, samesite="strict")
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        return response

    async def store(request: Request) -> PortfolioStore:
        return request.app.state.store

    async def mutation(request: Request, x_csrf_token: str | None = Header(default=None)):
        if not x_csrf_token or not compare_digest(x_csrf_token, request.app.state.csrf):
            raise HTTPException(403, "Refresh GrowthDesk and try again")

    @app.get("/", response_class=HTMLResponse)
    async def home(request: Request):
        return STATIC.read_text().replace("__CSRF_TOKEN__", request.app.state.csrf)

    @app.get("/assets/app-icon.png")
    async def app_icon():
        return Response(ICON.read_bytes(), media_type="image/png")

    @app.get("/api/state")
    async def state(db: PortfolioStore = Depends(store)):
        holdings = db.holdings()
        profile = db.profile()
        portfolio_meta = db.portfolio_meta()
        market = db.market_cache()
        settings = db.advisor_settings()
        result = analyze(holdings, market, profile, cash_balance=portfolio_meta["cash_balance"])
        saved = db.advisor_result()
        current_fingerprint = fingerprint(holdings, profile, market, settings, portfolio_meta)
        saved_age = datetime.now(timezone.utc) - datetime.fromisoformat(saved["created_at"]) if saved else None
        advisor = saved["payload"] if saved and saved["fingerprint"] == current_fingerprint \
            and saved_age < timedelta(hours=24) else None
        advisor_status = "ready" if advisor else "expired" if saved and saved_age >= timedelta(hours=24) \
            else "outdated" if saved else "not_requested"
        active_run_id = run_id(saved) if advisor else None
        decisions = db.decisions()
        learning = learned_profile(decisions, profile["risk_comfort"] if profile else None)
        benchmark = compare_static(holdings, portfolio_meta["cash_balance"], market)
        summary = db.summary()
        summary["portfolio_value"] = result["portfolio_value"]
        summary["top_pick"] = advisor["top_pick"] if advisor else None
        summary["health"] = ("Setup in progress" if not profile or not holdings else
                             "Checks incomplete" if not result["complete"] else
                             "Review limits" if any(signal["severity"] == "warning" for signal in result["signals"]) else
                             "Sector check incomplete" if not result["sector_complete"] else
                             "Prices delayed" if result["delayed_tickers"] else "Within saved limits")
        return {"app_name": "GrowthDesk", "phase": 5,
                "build_id": "growthdesk-advisor-1.0.0", "profile": profile,
                "holdings": holdings, "portfolio_meta": portfolio_meta,
                "summary": summary, "analysis": result,
                "advisor_settings": settings, "advisor": advisor, "advisor_status": advisor_status,
                "advisor_run_id": active_run_id,
                "current_decision": db.decision_for(active_run_id) if active_run_id else None,
                "decisions": decisions[:20], "learning": learning,
                "benchmark": benchmark, "weekly_digest": db.weekly_digest(),
                "monitor_settings": db.monitor_settings(), "monitor_status": db.monitor_status(),
                "monitor_process_running": app.state.scheduler_running,
                "market_provider": app.state.provider.name,
                "message": "Guide only. Suggestions can lose money and are never placed as trades."}

    @app.get("/api/advisor/models")
    async def advisor_models():
        try:
            return {"models": await app.state.advisor_model.models(), "error": None}
        except AdviceUnavailable as error:
            return {"models": [], "error": str(error)}

    @app.put("/api/portfolio/meta", dependencies=[Depends(mutation)])
    async def portfolio_meta(value: PortfolioMetaInput, db: PortfolioStore = Depends(store)):
        return {"portfolio_meta": db.save_portfolio_meta(str(value.cash_balance), value.complete)}

    @app.put("/api/advisor/settings", dependencies=[Depends(mutation)])
    async def advisor_settings(value: AdvisorSettingsInput, db: PortfolioStore = Depends(store)):
        return {"settings": db.save_advisor_settings(value.model, value.share_enabled)}

    @app.put("/api/monitor/settings", dependencies=[Depends(mutation)])
    async def monitor_settings(value: MonitorSettingsInput, db: PortfolioStore = Depends(store)):
        return {"settings": db.save_monitor_settings(value.model_dump())}

    @app.post("/api/monitor/check", dependencies=[Depends(mutation)])
    async def check_monitor():
        return await app.state.monitor.run_once()

    @app.post("/api/benchmark/refresh", dependencies=[Depends(mutation)])
    async def refresh_benchmark(db: PortfolioStore = Depends(store)):
        try:
            return await refresh_spy(db, app.state.provider)
        except MarketDataError as error:
            raise HTTPException(503, str(error)) from None

    @app.post("/api/digest/generate", dependencies=[Depends(mutation)])
    async def weekly_digest(db: PortfolioStore = Depends(store)):
        try:
            return {"digest": generate_digest(db)}
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @app.post("/api/advisor/decision", dependencies=[Depends(mutation)])
    async def advisor_decision(value: DecisionInput, db: PortfolioStore = Depends(store)):
        saved = db.advisor_result()
        if not saved or run_id(saved) != value.run_id:
            raise HTTPException(409, "This Top Pick has changed. Check your holdings again.")
        if datetime.now(timezone.utc) - datetime.fromisoformat(saved["created_at"]) >= timedelta(hours=24):
            raise HTTPException(409, "This Top Pick is more than 24 hours old. Check again before responding.")
        holdings = db.holdings()
        market = db.market_cache()
        if saved["fingerprint"] != fingerprint(holdings, db.profile(), market,
                                               db.advisor_settings(), db.portfolio_meta()):
            raise HTTPException(409, "This Top Pick is outdated. Check your holdings again.")
        pick = saved["payload"]["top_pick"]
        ticker = pick.get("ticker")
        sector = pick["evidence"].get("sector") or (
            ((market.get(ticker) or {}).get("payload") or {}).get("sector") if ticker else None)
        suggested_value = None
        if pick["action"] == "trim":
            suggested_value = str(Decimal(pick["size_shares"]) * Decimal(pick["evidence"]["share_price"]))
        now = datetime.now(timezone.utc)
        decision = db.save_decision({"run_id": value.run_id, "choice_action": pick["action"],
                                     "choice_kind": pick["kind"], "ticker": ticker, "sector": sector,
                                     "suggested_value": suggested_value, "response": value.response,
                                     "reason": value.reason, "recorded_at": now.isoformat(),
                                     "remind_at": (now + timedelta(days=1)).isoformat()
                                     if value.response == "remind" else None})
        return {"decision": decision,
                "message": "Recorded as your report, not a verified trade." if value.response == "done" else
                           "Reminder requested after 24 hours at the next eligible market-hour check; Monitoring must be on." if value.response == "remind" else
                           "Dismissed. Your choice will shape future ordering."}

    @app.post("/api/learning/reset", dependencies=[Depends(mutation)])
    async def reset_learning(value: ResetInput, db: PortfolioStore = Depends(store)):
        if not value.confirm:
            raise HTTPException(422, "Confirm before clearing decision history")
        db.reset_decisions()
        return {"reset": True}

    @app.post("/api/advisor/generate", dependencies=[Depends(mutation)])
    async def generate_advice(db: PortfolioStore = Depends(store)):
        if app.state.advisor_lock.locked():
            raise HTTPException(409, "A Top Pick check is already running.")
        async with app.state.advisor_lock:
            holdings = db.holdings()
            profile = db.profile()
            portfolio_meta = db.portfolio_meta()
            market = db.market_cache()
            settings = db.advisor_settings()
            analysis = analyze(holdings, market, profile, cash_balance=portfolio_meta["cash_balance"])
            start_fingerprint = fingerprint(holdings, profile, market, settings, portfolio_meta)
            learning = learned_profile(db.decisions(), profile["risk_comfort"] if profile else None)
            try:
                candidates = candidates_for(holdings, analysis, profile,
                                            portfolio_confirmed=portfolio_meta["complete"],
                                            learning=learning)
            except AdviceUnavailable as error:
                raise HTTPException(422, str(error)) from None
            selected = candidates[0]
            focus = []
            source = "rules only"
            ai_status = "Portfolio data was not shared with Ollama."
            if settings["share_enabled"] and settings["model"]:
                try:
                    selected_id, focus = await app.state.advisor_model.choose(
                        settings["model"], candidates, {**profile, "_learning": learning})
                    selected = next(item for item in candidates if item["id"] == selected_id)
                    source = "local Ollama model, bounded by rules"
                    ai_status = "The local model selected from supported choices; all wording uses checked data."
                except (AdviceUnavailable, StopIteration) as error:
                    ai_status = str(error) if isinstance(error, AdviceUnavailable) else "The local model returned an invalid choice."
            elif settings["share_enabled"]:
                ai_status = "Select an eligible local model to include it. Rules-only result shown."
            ordered = [selected] + [item for item in candidates if item["id"] != selected["id"]]
            payload = {"top_pick": render_pick(ordered[0], focus),
                       "runner_ups": [render_pick(item) for item in ordered[1:3]],
                       "source": source, "ai_status": ai_status,
                       "created_at": datetime.now(timezone.utc).isoformat(),
                       "disclaimer": "Informational only. No profit is guaranteed; every trade can lose money."}
            current_fingerprint = fingerprint(db.holdings(), db.profile(), db.market_cache(),
                                              db.advisor_settings(), db.portfolio_meta())
            if current_fingerprint != start_fingerprint:
                raise HTTPException(409, "Your holdings, data or sharing setting changed during the check. Run it again.")
            db.save_advisor_result(start_fingerprint, payload)
            return {"advisor": payload}

    @app.post("/api/market/refresh", dependencies=[Depends(mutation)])
    async def refresh_market(db: PortfolioStore = Depends(store)):
        return await refresh_due(db, app.state.provider, force=True)

    @app.post("/api/profile", dependencies=[Depends(mutation)])
    async def save_profile(value: ProfileInput, db: PortfolioStore = Depends(store)):
        return {"profile": db.save_profile(value.stored())}

    @app.post("/api/holdings", dependencies=[Depends(mutation)])
    async def add_holding(value: HoldingInput, db: PortfolioStore = Depends(store)):
        try:
            return {"holding": db.add_holding(value.stored())}
        except DuplicateTicker as error:
            raise HTTPException(409, str(error)) from None

    @app.put("/api/holdings/{holding_id}", dependencies=[Depends(mutation)])
    async def edit_holding(holding_id: int, value: HoldingInput, db: PortfolioStore = Depends(store)):
        try:
            result = db.update_holding(holding_id, value.stored())
        except DuplicateTicker as error:
            raise HTTPException(409, str(error)) from None
        if result is None:
            raise HTTPException(404, "Holding not found")
        return {"holding": result}

    @app.delete("/api/holdings/{holding_id}", dependencies=[Depends(mutation)])
    async def delete_holding(holding_id: int, db: PortfolioStore = Depends(store)):
        if not db.delete_holding(holding_id):
            raise HTTPException(404, "Holding not found")
        return {"deleted": True}

    @app.post("/api/holdings/import", dependencies=[Depends(mutation)])
    async def import_holdings(value: CSVInput, db: PortfolioStore = Depends(store)):
        rows = parse_csv(value.csv_text)
        try:
            return {"imported": db.import_holdings(rows)}
        except DuplicateTicker as error:
            raise HTTPException(409, str(error)) from None

    return app
