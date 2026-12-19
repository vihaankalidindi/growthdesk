"""Broker boundaries. Fidelity access is read-only through an approved aggregator."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from math import isfinite
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo
import csv
import io
import json
import sqlite3
import subprocess
import ssl
import sys
import time
from threading import RLock
from .gate import GateEvidence, auto_gate, live_gate
from .data import Bar
from .net import NoRedirect, connection_problem, open_https
from .risk import RiskDecision


class BrokerError(RuntimeError):
    pass


class OrderRejected(BrokerError):
    """The broker returned a definitive rejection."""


class OrderUncertain(BrokerError):
    """A submission may exist. Further submissions are blocked until reconciliation."""


class OrderNotFound(BrokerError):
    """The account's client-order-ID lookup explicitly returned no match."""


class KeychainSecrets:
    """Read API keys from the macOS login Keychain. Passwords are never requested."""
    def get(self, service: str) -> str:
        if sys.platform != "darwin":
            raise BrokerError("Broker API keys are available only through macOS Keychain")
        try:
            result = subprocess.run(
                ["/usr/bin/security", "find-generic-password", "-a", "GrowthDesk",
                 "-s", service, "-w"], capture_output=True, check=True, timeout=5,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            raise BrokerError(f"Add {service} to macOS Keychain before connecting") from None
        return result.stdout.decode().strip()


class BrokerSecrets:
    """Keys handed to the local service by its native Keychain-owning Mac app."""

    SERVICES = frozenset({
        "GrowthDesk.AlpacaPaper.Key", "GrowthDesk.AlpacaPaper.Secret",
        "GrowthDesk.AlpacaLive.Key", "GrowthDesk.AlpacaLive.Secret",
        "GrowthDesk.SnapTrade.ClientId", "GrowthDesk.SnapTrade.ConsumerKey",
    })

    def __init__(self, fallback=None):
        self.fallback = fallback or KeychainSecrets()
        self.lock = RLock()
        self.values: dict[str, str] = {}
        self.received_from_app = False

    def replace(self, values: dict) -> list[str]:
        if (not isinstance(values, dict) or
            any(service not in self.SERVICES or not isinstance(secret, str) or
                not secret.strip() or len(secret) > 1024 for service, secret in values.items())):
            raise BrokerError("Invalid Keychain handoff; save keys in the Brokers page")
        with self.lock:
            self.values = {service: secret.strip() for service, secret in values.items()}
            self.received_from_app = True
            return sorted(self.values)

    def available(self) -> list[str]:
        with self.lock:
            return sorted(self.values)

    def get(self, service: str) -> str:
        with self.lock:
            if service in self.values:
                return self.values[service]
            if self.received_from_app:
                raise BrokerError(f"Save {service} in GrowthDesk Brokers before connecting")
        return self.fallback.get(service)


class BrokerAudit:
    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("""CREATE TABLE IF NOT EXISTS broker_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT, recorded_at TEXT NOT NULL, broker TEXT NOT NULL,
            method TEXT NOT NULL, path TEXT NOT NULL, outcome TEXT NOT NULL, detail TEXT NOT NULL)""")

    def record(self, broker: str, method: str, path: str, outcome: str, detail: str):
        safe_path = path.split("?")[0]
        with self.db:
            self.db.execute("INSERT INTO broker_calls (recorded_at,broker,method,path,outcome,detail) VALUES (?,?,?,?,?,?)",
                            (datetime.now(timezone.utc).isoformat(), broker, method, safe_path,
                             outcome, detail[:500]))

    def close(self):
        self.db.close()

    def export_csv(self) -> str:
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["recorded_at", "broker", "method", "path", "outcome", "detail"])
        writer.writerows(self.db.execute(
            "SELECT recorded_at,broker,method,path,outcome,detail FROM broker_calls ORDER BY id"))
        return output.getvalue()


class BrokerAdapter(ABC):
    @abstractmethod
    def account(self) -> dict: ...

    @abstractmethod
    def positions(self) -> list[dict]: ...

    @abstractmethod
    def orders(self) -> list[dict]: ...


class AlpacaAdapter(BrokerAdapter):
    PAPER_BASE = "https://paper-api.alpaca.markets"
    LIVE_BASE = "https://api.alpaca.markets"
    DATA_BASE = "https://data.alpaca.markets"

    def __init__(self, *, paper: bool, audit: BrokerAudit, secrets=None, transport=None):
        self.paper = paper
        self.audit = audit
        self.secrets = secrets or KeychainSecrets()
        self.transport = transport or self._http
        self.name = "alpaca_paper" if paper else "alpaca_live"
        self.base = self.PAPER_BASE if paper else self.LIVE_BASE

    def _headers(self) -> dict[str, str]:
        suffix = "Paper" if self.paper else "Live"
        return {
            "APCA-API-KEY-ID": self.secrets.get(f"GrowthDesk.Alpaca{suffix}.Key"),
            "APCA-API-SECRET-KEY": self.secrets.get(f"GrowthDesk.Alpaca{suffix}.Secret"),
            "Content-Type": "application/json",
        }

    @staticmethod
    def _http(method: str, url: str, headers: dict, payload: dict | None) -> tuple[int, dict | list]:
        body = json.dumps(payload).encode() if payload is not None else None
        request = Request(url, data=body, headers=headers, method=method)
        try:
            with open_https(request, timeout=8, redirects=False) as response:
                raw = response.read(2_000_000)
                return response.status, json.loads(raw) if raw else {}
        except HTTPError as error:
            with error:
                return error.code, {}

    def _request(self, method: str, base: str, path: str, payload: dict | None = None):
        # GET retries are bounded. POST orders are never retried blindly.
        max_attempts = 3 if method == "GET" else 1
        for attempt in range(max_attempts):
            try:
                headers = self._headers()
            except BrokerError:
                self.audit.record(self.name, method, path, "keys_missing", "Check Keychain in Brokers")
                raise
            try:
                status, result = self.transport(method, base + path, headers, payload)
                self.audit.record(self.name, method, path, str(status),
                                  "response received" if status < 400 else "broker rejected request")
                if 200 <= status < 300:
                    return result
                if status in (401, 403):
                    raise BrokerError(f"{self.name} keys were rejected by Alpaca (HTTP {status}); verify the paper/live key pair in Brokers")
                if status == 404 and path.startswith("/v2/orders:by_client_order_id?"):
                    raise OrderNotFound("Alpaca has no order for this client ID")
                if method == "POST" and status in (400, 422):
                    # Duplicate client IDs can be returned as validation errors. Look up
                    # the ID before deciding whether a submission already exists.
                    raise OrderRejected(f"Alpaca rejected the order (HTTP {status}); check the ticket in Alpaca")
                if status not in (429, 500, 502, 503, 504) or attempt + 1 == max_attempts:
                    raise BrokerError(f"{self.name} returned HTTP {status}")
            except (OSError, URLError, TimeoutError, ValueError, TypeError) as error:
                problem = connection_problem(error)
                self.audit.record(self.name, method, path, "transport_error", problem)
                if attempt + 1 == max_attempts:
                    target = "Alpaca market data" if base == self.DATA_BASE else "Alpaca account API"
                    raise BrokerError(f"{target} is unreachable ({problem}); check Mac network access and broker status") from None
            if method == "GET":
                time.sleep(0.2 * (attempt + 1))
        raise BrokerError("Broker request failed")

    def account(self) -> dict:
        return self._request("GET", self.base, "/v2/account")

    def positions(self) -> list[dict]:
        return self._request("GET", self.base, "/v2/positions")

    def orders(self) -> list[dict]:
        return self._request("GET", self.base, "/v2/orders?status=all&limit=100")

    def open_orders(self) -> list[dict]:
        return self._request("GET", self.base, "/v2/orders?status=open&limit=100")

    def clock(self) -> dict:
        return self._request("GET", self.base, "/v2/clock")

    def calendar(self, start: str, end: str) -> list[dict]:
        return self._request("GET", self.base, "/v2/calendar?" + urlencode({"start": start, "end": end}))

    def daily_equity(self, day: str) -> float:
        result = self._request("GET", self.base,
                               "/v2/account/portfolio/history?period=1W&timeframe=1D&intraday_reporting=market_hours")
        try:
            eastern = ZoneInfo("America/New_York")
            marks = {datetime.fromtimestamp(stamp, eastern).date().isoformat(): broker_number(value)
                     for stamp, value in zip(result["timestamp"], result["equity"], strict=True)}
            equity = marks.get(day)
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            equity = None
        if equity is None or equity <= 0:
            raise BrokerError("Alpaca has not published completed-session paper equity for that date")
        return equity

    def latest_iex_quote(self, symbol: str) -> dict:
        return self._request("GET", self.DATA_BASE,
                             f"/v2/stocks/{quote(symbol)}/quotes/latest?feed=iex")

    def historical_iex_bars(self, symbol: str) -> list[Bar]:
        """Free, adjusted IEX daily bars; omit today's bar until it is complete."""
        now = datetime.now(ZoneInfo("America/New_York"))
        params = {"timeframe": "1Day", "start": "2016-01-01",
                  "end": (now.astimezone(timezone.utc) - timedelta(minutes=15)).isoformat(),
                  "adjustment": "all", "feed": "iex", "sort": "asc", "limit": 10000}
        bars = []
        for _ in range(5):
            path = f"/v2/stocks/{quote(symbol)}/bars?{urlencode(params)}"
            result = self._request("GET", self.DATA_BASE, path)
            if not isinstance(result, dict) or not isinstance(result.get("bars"), list):
                raise BrokerError(f"Alpaca IEX returned no daily bars for {symbol}")
            for item in result["bars"]:
                try:
                    day = datetime.fromisoformat(item["t"].replace("Z", "+00:00")).date().isoformat()
                    values = [float(item[key]) for key in ("o", "h", "l", "c")]
                    volume = int(item["v"])
                except (KeyError, TypeError, ValueError, AttributeError):
                    raise BrokerError(f"Alpaca IEX returned malformed daily bars for {symbol}") from None
                if (day >= now.date().isoformat() and
                    now.hour * 60 + now.minute < 16 * 60 + 15):
                    continue
                if not all(isfinite(value) and value > 0 for value in values) or volume < 0:
                    raise BrokerError(f"Alpaca IEX returned invalid daily bars for {symbol}")
                bars.append(Bar(day, *values, volume))
            token = result.get("next_page_token")
            if not token:
                break
            params["page_token"] = token
        else:
            raise BrokerError(f"Alpaca IEX history for {symbol} exceeded the page limit")
        if len(bars) < 300 or any(left.date >= right.date for left, right in zip(bars, bars[1:])):
            raise BrokerError(f"Alpaca IEX needs at least 300 ordered daily bars for {symbol}")
        return bars

    def get_order_by_client_id(self, client_id: str) -> dict:
        result = self._request("GET", self.base,
                               f"/v2/orders:by_client_order_id?client_order_id={quote(client_id)}")
        if not isinstance(result, dict) or not result.get("id"):
            raise BrokerError("Broker did not confirm the order ID")
        return result

    def submit_long_bracket(self, *, symbol: str, units: int, limit: float,
                            stop: float, target: float, client_id: str,
                            risk: RiskDecision, approved: bool,
                            gate: GateEvidence | None = None, auto: bool = False,
                            trade_type: str = "etfs") -> dict:
        if not risk.allowed or units < 1 or units > risk.units:
            raise BrokerError("Risk approval does not cover this order")
        if not (0 < stop < limit < target):
            raise BrokerError("Bracket needs a valid entry, stop and target")
        if not self.paper:
            if gate is None:
                raise BrokerError("Live gate evidence is missing")
            reasons = auto_gate(gate, trade_type) if auto else live_gate(gate)
            if reasons:
                raise BrokerError("Live trading locked: " + " ".join(reasons))
            if not approved and not auto:
                raise BrokerError("This live order needs manual approval")
        elif not approved and not auto:
            raise BrokerError("This paper order needs manual approval")
        payload = {"symbol": symbol, "qty": str(units), "side": "buy", "type": "limit",
                   "limit_price": f"{limit:.2f}", "time_in_force": "gtc",
                   "order_class": "bracket", "take_profit": {"limit_price": f"{target:.2f}"},
                   "stop_loss": {"stop_price": f"{stop:.2f}"}, "client_order_id": client_id}
        try:
            result = self._request("POST", self.base, "/v2/orders", payload)
            if not isinstance(result, dict) or not result.get("id"):
                raise BrokerError("Broker did not confirm the submitted order ID")
            return result
        except BrokerError as error:
            # A timed-out POST may have reached Alpaca. Reconcile by id before any user retry.
            try:
                return self.get_order_by_client_id(client_id)
            except BrokerError:
                if isinstance(error, OrderRejected):
                    raise error from None
                raise OrderUncertain("Order status unknown. Check Alpaca by client order ID before retrying") from None


class IBKRPaperAdapter(BrokerAdapter):
    """Official Client Portal Gateway. Every account operation targets a verified DU account."""
    BASE = "https://localhost:5000/v1/api"

    def __init__(self, audit: BrokerAudit, account_id: str, transport=None, *,
                 certificate: Path | None = None):
        if not isinstance(account_id, str) or not account_id.startswith("DU") or not account_id[2:].isascii() or not account_id[2:].isdigit():
            raise BrokerError("Select an IBKR paper account beginning with DU")
        self.audit = audit
        self.account_id = account_id
        self.certificate = certificate
        self.transport = transport or self._http
        self._checked_at = 0.0

    def _http(self, method: str, url: str, payload: dict | None):
        body = json.dumps(payload).encode() if payload is not None else None
        request = Request(url, data=body, method=method,
                          headers={"Content-Type": "application/json"})
        context = ssl.create_default_context()
        if self.certificate and self.certificate.is_file():
            context.load_verify_locations(cafile=str(self.certificate))
        opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler(context=context))
        try:
            with opener.open(request, timeout=6) as response:
                data = response.read(2_000_000)
                return response.status, json.loads(data) if data else {}
        except HTTPError as error:
            with error:
                return error.code, {}

    def _request(self, method: str, path: str, payload: dict | None = None):
        for attempt in range(2 if method == "GET" else 1):
            try:
                status, result = self.transport(method, self.BASE + path, payload)
            except (OSError, ValueError, TypeError) as error:
                problem = connection_problem(error)
                self.audit.record("ibkr_paper", method, path, "transport_error", problem)
                if method == "GET" and attempt == 0:
                    continue
                raise BrokerError(f"IBKR paper Gateway could not be reached ({problem}). Open the Gateway and check its local certificate in Brokers.") from None
            self.audit.record("ibkr_paper", method, path, str(status),
                              "response received" if 200 <= status < 300 else "request rejected")
            if status in (401, 403):
                raise BrokerError("Sign into the IBKR paper Gateway and select your DU account")
            if 200 <= status < 300:
                return result
            if status in (429, 500, 502, 503, 504) and method == "GET" and attempt == 0:
                time.sleep(1)
                continue
            raise BrokerError(f"IBKR paper Gateway returned HTTP {status}")
        raise BrokerError("IBKR Gateway did not respond")

    def _check_account(self) -> None:
        if self._checked_at and time.monotonic() - self._checked_at < 5:
            return
        payload = self._request("GET", "/iserver/accounts")
        if not isinstance(payload, dict) or self.account_id not in (payload.get("accounts") or []):
            raise BrokerError("The selected DU account is absent from the signed-in IBKR paper session")
        self._checked_at = time.monotonic()

    def account(self) -> dict:
        self._check_account()
        result = self._request("GET", f"/portfolio/{self.account_id}/summary")
        try:
            equity, cash = result["netliquidation"], result["totalcashvalue"]
            if equity["currency"] != "USD" or cash["currency"] != "USD":
                raise ValueError("Expected USD")
            return {"id": self.account_id, "equity": float(equity["amount"]),
                    "cash": float(cash["amount"])}
        except (KeyError, TypeError, ValueError):
            raise BrokerError("IBKR did not provide a USD equity and cash snapshot") from None

    def positions(self) -> list[dict]:
        self._check_account()
        output = []
        for page in range(5):
            rows = self._request("GET", f"/portfolio/{self.account_id}/positions/{page}")
            if not isinstance(rows, list):
                raise BrokerError("IBKR did not provide a valid positions list")
            for row in rows:
                if row.get("acctId", self.account_id) != self.account_id or row.get("currency") != "USD":
                    raise BrokerError("Check the IBKR paper account and position currency before using Orders")
                output.append({"symbol": row.get("contractDesc"), "qty": row.get("position"),
                               "market_value": row.get("mktValue"), "avg_entry_price": row.get("avgCost"),
                               "current_price": row.get("mktPrice"), "conid": row.get("conid")})
            if len(rows) < 100:
                return output
        raise BrokerError("IBKR returned too many positions to check safely")

    def orders(self) -> list[dict]:
        self._check_account()
        result = self._request("GET", "/iserver/account/orders")
        rows = result.get("orders") if isinstance(result, dict) else None
        if not isinstance(rows, list):
            raise BrokerError("IBKR did not provide a valid order status snapshot")
        # An unlabeled active order is kept visible and blocks another entry.
        return [item for item in rows if (item.get("acct") or item.get("account")) in (None, self.account_id)]

    def contract(self, symbol: str) -> tuple[int, str]:
        result = self._request("GET", "/trsrv/stocks?" + urlencode({"symbols": symbol}))
        try:
            contracts = {int(contract["conid"]): contract["exchange"]
                         for instrument in result[symbol] if instrument.get("assetClass") == "STK"
                         for contract in instrument["contracts"] if contract.get("isUS") is True}
        except (KeyError, ValueError, TypeError):
            contracts = {}
        if len(contracts) != 1:
            raise BrokerError(f"IBKR did not identify one US contract for {symbol}")
        return next(iter(contracts.items()))

    def trading_window(self, symbol: str, conid: int, exchange: str, now: datetime) -> bool:
        params = {"assetClass": "STK", "symbol": symbol, "conid": conid,
                  "exchange": exchange, "exchangeFilter": exchange}
        result = self._request("GET", "/trsrv/secdef/schedule?" + urlencode(params))
        if not isinstance(result, list):
            return False
        for venue in result:
            if venue.get("exchange") != exchange or venue.get("timezone") != "America/New_York":
                continue
            schedules = {str(row.get("tradingScheduleDate")): row for row in venue.get("schedules", [])}
            # Explicit days (including holidays) take precedence over the weekly template.
            date_key = now.strftime("%Y%m%d")
            weekday_key = f"200001{((now.weekday() + 2) % 7) + 1:02d}"
            today = schedules.get(date_key, schedules.get(weekday_key, {}))
            for session in today.get("sessions", []):
                if session.get("prop") != "LIQUID":
                    continue
                try:
                    start = datetime.strptime(str(session["openingTime"]), "%H%M").time()
                    end = datetime.strptime(str(session["closingTime"]), "%H%M").time()
                except (KeyError, ValueError):
                    continue
                opening = now.replace(hour=start.hour, minute=start.minute, second=0, microsecond=0)
                if opening + timedelta(minutes=15) <= now and now.time() < end:
                    return True
        return False

    def executable_quote(self, conid: int) -> dict:
        self._check_account()
        path = "/iserver/marketdata/snapshot?" + urlencode({"conids": conid, "fields": "84,86,6509"})
        for attempt in range(3):
            result = self._request("GET", path)
            row = next((item for item in result if str(item.get("conid")) == str(conid)), {})                 if isinstance(result, list) else {}
            if row.get("84") and row.get("86") and row.get("_updated"):
                if not str(row.get("6509", "")).startswith("R"):
                    raise BrokerError("IBKR is returning delayed quotes. A current bid and ask are required for a paper proposal.")
                try:
                    stamp = datetime.fromtimestamp(int(row["_updated"]) / 1000, timezone.utc)
                    return {"bp": float(row["84"]), "ap": float(row["86"]), "t": stamp.isoformat()}
                except (TypeError, ValueError, OverflowError):
                    break
            if attempt < 2:
                time.sleep(0.4)
        raise BrokerError("IBKR did not supply a priced and timestamped bid and ask for this ETF")

    def submit_bracket(self, *, conid: int, symbol: str, units: int, limit: float,
                       stop: float, target: float, client_id: str,
                       risk: RiskDecision, approved: bool):
        if not approved or not risk.allowed or units < 1 or units > risk.units:
            raise BrokerError("Manual approval and a valid risk decision are required")
        if conid <= 0 or not (0 < stop < limit < target) or not client_id:
            raise BrokerError("IBKR paper bracket needs a valid entry, stop, target and contract")
        self._check_account()
        common = {"acctId": self.account_id, "conid": conid, "listingExchange": "SMART",
                  "outsideRTH": False, "tif": "GTC", "quantity": units}
        payload = {"orders": [
            {**common, "cOID": client_id, "orderType": "LMT", "price": round(limit, 2),
             "side": "BUY", "ticker": symbol},
            {**common, "parentId": client_id, "orderType": "STP", "price": round(stop, 2),
             "side": "SELL"},
            {**common, "parentId": client_id, "orderType": "LMT", "price": round(target, 2),
             "side": "SELL"},
        ]}
        try:
            result = self._request("POST", f"/iserver/account/{self.account_id}/orders", payload)
        except BrokerError as error:
            raise OrderUncertain(f"IBKR did not confirm the order. Check the Gateway before retrying. {error}") from None
        if isinstance(result, dict) and result.get("error"):
            raise OrderRejected("IBKR rejected the bracket. Open your IBKR paper account to see the broker response.")
        if isinstance(result, list) and any(row.get("id") and row.get("message") for row in result):
            raise OrderUncertain("IBKR requested an additional confirmation. GrowthDesk did not confirm it. Review the order in IBKR before generating another.")
        if not isinstance(result, list) or len(result) != 3 or not all(row.get("order_id") for row in result):
            raise OrderUncertain("IBKR did not confirm all three bracket legs. Check the paper account before retrying.")
        parent = next((row for row in result if row.get("local_order_id") == client_id), result[0])
        return {"id": str(parent["order_id"]), "leg_ids": [str(row["order_id"]) for row in result]}


class FidelityReadOnlyAdapter(BrokerAdapter):
    """SnapTrade Personal read-only endpoints. There is no order submission method."""
    def __init__(self, audit: BrokerAudit, secrets=None):
        self.audit = audit
        self.secrets = secrets or KeychainSecrets()

    def _client(self):
        try:
            from snaptrade_client import SnapTrade, SnapTradeAuth
            from snaptrade_client.configuration import Configuration
        except ImportError:
            raise BrokerError("This source run needs the SnapTrade SDK. The Mac installer includes it.") from None
        auth = SnapTradeAuth.personal_api_key(
            client_id=self.secrets.get("GrowthDesk.SnapTrade.ClientId"),
            consumer_key=self.secrets.get("GrowthDesk.SnapTrade.ConsumerKey"))
        configuration = Configuration(auth=auth)
        configuration.retries = 0
        return SnapTrade(auth=auth, configuration=configuration)

    def _read(self, path, call, *, method="GET", **values):
        for attempt in range(2 if method == "GET" else 1):
            try:
                result = call(timeout=7, **values).body
                self.audit.record("fidelity_snaptrade", method, path, "ok", "response received")
                return result
            except Exception as error:
                status = getattr(error, "status", None)
                self.audit.record("fidelity_snaptrade", method, path, str(status or "error"), type(error).__name__)
                if status in (401, 403):
                    raise BrokerError("SnapTrade rejected the Personal API key or read permission. Check the key pair and Fidelity connection in Brokers.") from None
                if status == 429:
                    raise BrokerError("SnapTrade is limiting requests. Wait a minute before reloading Fidelity.") from None
                if method == "GET" and attempt == 0 and (status in (500, 502, 503, 504) or isinstance(error, OSError)):
                    time.sleep(0.4)
                    continue
                raise BrokerError(f"Could not read Fidelity through SnapTrade ({path}). Check the connection in Brokers.") from None

    def connection_url(self) -> str:
        result = self._read("/snapTrade/login", self._client().authentication.login_snap_trade_user,
                            method="POST", broker="FIDELITY", connection_type="read")
        url = result.get("redirectURI", "") if isinstance(result, dict) else ""
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or
            not (parsed.hostname == "snaptrade.com" or parsed.hostname.endswith(".snaptrade.com"))):
            raise BrokerError("SnapTrade did not return a recognized connection portal")
        return url

    def _accounts(self, client):
        connections = self._read("/authorizations", client.connections.list_brokerage_authorizations)
        if not isinstance(connections, list):
            raise BrokerError("SnapTrade did not return a connection list")
        fidelity_ids = {connection["id"] for connection in connections if connection.get("id") and
                        not connection.get("disabled") and connection.get("type", "read") == "read" and
                        "FIDELITY" in (connection.get("brokerage") or {}).get("slug", "").upper()}
        result = self._read("/accounts/all", client.account_information.list_all_user_accounts)
        if not isinstance(result, dict) or not isinstance(result.get("results"), list):
            raise BrokerError("SnapTrade did not return an account list")
        items = [item for item in result["results"] if item.get("id") and item.get("kind") == "investment"
                 and item.get("connection_id") in fidelity_ids and item.get("status") not in ("closed", "archived")]
        if not items:
            raise BrokerError("No active Fidelity read-only account was found. Connect or repair it in the SnapTrade portal.")
        return items

    def account(self) -> dict:
        return {"accounts": self._accounts(self._client()), "read_only": True}

    def _per_account(self, name: str, endpoint: str, method_name: str) -> list[dict]:
        client = self._client()
        method = getattr(client.account_information, method_name)
        return [{"account_id": account["id"], name: self._read(endpoint, method, account_id=account["id"])}
                for account in self._accounts(client)]

    def positions(self) -> list[dict]:
        return self._per_account("positions", "/accounts/positions/all", "get_all_account_positions")

    def orders(self) -> list[dict]:
        return self._per_account("orders", "/accounts/orders/all", "get_all_account_orders")

    def balances(self) -> list[dict]:
        return self._per_account("balances", "/accounts/balances", "get_user_account_balance")

    def transactions(self) -> list[dict]:
        return self._per_account("transactions", "/accounts/transactions", "get_account_transactions")

    def snapshot(self) -> dict:
        client = self._client()
        accounts = self._accounts(client)
        holdings = []
        for account in accounts:
            result = self._read("/accounts/positions/all", client.account_information.get_all_account_positions,
                                account_id=account["id"])
            if not isinstance(result, dict) or not isinstance(result.get("results"), list):
                raise BrokerError("SnapTrade did not return a position list")
            total = account.get("net_value") or {}
            stamp = (result.get("data_freshness") or {}).get("as_of")
            for row in result["results"]:
                holdings.append(fidelity_position(row, account, total, stamp))
        return {"broker": "fidelity", "mode": "manual read-only", "account": {"accounts": accounts},
                "positions": holdings, "orders": []}


def broker_number(value) -> float | None:
    try:
        number = float(value)
        return number if not isinstance(value, bool) and isfinite(number) else None
    except (TypeError, ValueError):
        return None


def fidelity_position(row: dict, account: dict, total: dict, stamp) -> dict:
    instrument = row.get("instrument") or row.get("symbol") or {}
    if isinstance(instrument, dict) and isinstance(instrument.get("symbol"), dict):
        instrument = instrument["symbol"]
    kind = instrument.get("kind") if isinstance(instrument, dict) else None
    symbol = (instrument.get("symbol") or instrument.get("raw_symbol")) if isinstance(instrument, dict) else instrument
    quantity = broker_number(row.get("units"))
    cash = symbol == "SPAXX" or kind == "cash" or row.get("cash_equivalent") is True
    price = broker_number(row.get("price"))
    basis = broker_number(row.get("cost_basis", row.get("average_purchase_price")))
    value = broker_number(row.get("market_value"))
    if value is None and quantity is not None:
        if price is not None and kind != "option":
            value = quantity * price
        elif kind == "cash" and instrument.get("code") == "USD":
            value = quantity
    currency = row.get("currency") or (instrument.get("currency") if isinstance(instrument, dict) else None)
    if isinstance(currency, dict):
        currency = currency.get("code")
    denominator = broker_number(total.get("amount"))
    weight = (value / denominator if not cash and value is not None and denominator and
              currency and currency == total.get("currency") else None)
    pnl = broker_number(row.get("open_pnl"))
    if pnl is None and not cash and value is not None and basis is not None and quantity is not None:
        pnl = value - quantity * basis
    cost = abs(quantity * basis) if quantity is not None and basis is not None else 0
    return {"symbol": symbol or (instrument.get("code") if kind == "cash" else "Unavailable"),
            "kind": "cash" if cash else kind, "qty": row.get("units"), "price": None if cash else price,
            "avg_entry_price": None if cash else basis, "market_value": value, "weight": weight,
            "unrealized_pl": None if cash else pnl,
            "unrealized_plpc": pnl / cost if pnl is not None and cost and not cash else None,
            "day_change_pct": None if cash else broker_number(row.get("day_change_percent")),
            "currency": currency, "as_of": stamp, "account_id": account["id"],
            "account_name": account.get("display_name") or account.get("masked_account_number")}
