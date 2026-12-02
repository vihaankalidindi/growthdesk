"""Broker boundaries. Fidelity access is read-only through an approved aggregator."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import isfinite
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
import csv
import io
import json
import sqlite3
import subprocess
import sys
import time
from threading import RLock
from .gate import GateEvidence, auto_gate, live_gate
from .data import Bar
from .net import connection_problem, open_https
from .risk import RiskDecision


class BrokerError(RuntimeError):
    pass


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
            with open_https(request, timeout=10) as response:
                raw = response.read(2_000_000)
                return response.status, json.loads(raw) if raw else {}
        except HTTPError as error:
            return error.code, {}

    def _request(self, method: str, base: str, path: str, payload: dict | None = None):
        # GET retries are bounded. POST orders are never retried blindly.
        max_attempts = 3 if method == "GET" else 1
        for attempt in range(max_attempts):
            try:
                status, result = self.transport(method, base + path, self._headers(), payload)
                self.audit.record(self.name, method, path, str(status),
                                  "response received" if status < 400 else "broker rejected request")
                if status < 400:
                    return result
                if status in (401, 403):
                    raise BrokerError(f"{self.name} keys were rejected by Alpaca (HTTP {status}); verify the paper/live key pair in Brokers")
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
                   "limit_price": f"{limit:.2f}", "time_in_force": "day",
                   "order_class": "bracket", "take_profit": {"limit_price": f"{target:.2f}"},
                   "stop_loss": {"stop_price": f"{stop:.2f}"}, "client_order_id": client_id}
        try:
            result = self._request("POST", self.base, "/v2/orders", payload)
            if not isinstance(result, dict) or not result.get("id"):
                raise BrokerError("Broker did not confirm the submitted order ID")
            return result
        except BrokerError:
            # A timed-out POST may have reached Alpaca. Reconcile by id before any user retry.
            try:
                return self.get_order_by_client_id(client_id)
            except BrokerError:
                raise BrokerError("Order status unknown. Check Alpaca by client order ID before retrying") from None


class IBKRPaperAdapter(BrokerAdapter):
    """IBKR Client Portal Gateway paper session. User authenticates in the Gateway."""
    BASE = "https://127.0.0.1:5000/v1/api"

    def __init__(self, audit: BrokerAudit, account_id: str, transport=None):
        if not account_id.startswith("DU") or not account_id[2:].isdigit():
            raise BrokerError("Select an IBKR paper account beginning with DU")
        self.audit = audit
        self.account_id = account_id
        self.transport = transport or self._http

    @staticmethod
    def _http(method: str, url: str, payload: dict | None):
        body = json.dumps(payload).encode() if payload else None
        request = Request(url, data=body, method=method,
                          headers={"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=10) as response:
                data = response.read(2_000_000)
                return response.status, json.loads(data) if data else {}
        except HTTPError as error:
            return error.code, {}

    def _request(self, method: str, path: str, payload: dict | None = None):
        try:
            status, result = self.transport(method, self.BASE + path, payload)
        except (OSError, URLError, TimeoutError, ValueError, TypeError) as error:
            self.audit.record("ibkr_paper", method, path, "transport_error", type(error).__name__)
            raise BrokerError("IBKR paper Gateway unavailable or its certificate is untrusted") from None
        self.audit.record("ibkr_paper", method, path, str(status),
                          "response received" if status < 400 else "request rejected")
        if status >= 400:
            raise BrokerError(f"IBKR paper Gateway returned HTTP {status}")
        return result

    def account(self) -> dict:
        accounts = self._request("GET", "/portfolio/accounts")
        match = next((item for item in accounts if item.get("accountId") == self.account_id), None)
        if not match:
            raise BrokerError("Selected IBKR paper account is absent from the Gateway session")
        return match

    def positions(self) -> list[dict]:
        self.account()
        return self._request("GET", f"/portfolio/{self.account_id}/positions/0")

    def orders(self) -> list[dict]:
        self.account()
        result = self._request("GET", "/iserver/account/orders")
        return result.get("orders", [])

    def submit_bracket(self, *, conid: int, symbol: str, units: int, limit: float,
                       stop: float, target: float, client_id: str,
                       risk: RiskDecision, approved: bool):
        if not approved or not risk.allowed or units < 1 or units > risk.units:
            raise BrokerError("Manual approval and a valid risk decision are required")
        if conid <= 0 or not (0 < stop < limit < target) or not client_id:
            raise BrokerError("IBKR paper bracket needs valid entry, stop, target and contract")
        self.account()
        common = {"acctId": self.account_id, "conid": conid, "listingExchange": "SMART",
                  "outsideRTH": False, "tif": "DAY", "quantity": units}
        payload = {"orders": [
            {**common, "cOID": client_id, "orderType": "LMT", "price": round(limit, 2),
             "side": "BUY", "ticker": symbol},
            {**common, "parentId": client_id, "orderType": "STP", "price": round(stop, 2),
             "side": "SELL"},
            {**common, "parentId": client_id, "orderType": "LMT", "price": round(target, 2),
             "side": "SELL"},
        ]}
        result = self._request("POST", f"/iserver/account/{self.account_id}/orders", payload)
        if isinstance(result, list) and any(item.get("id") and item.get("message") for item in result):
            raise BrokerError("IBKR requires order confirmation in its Gateway; no automatic confirmation was sent")
        return result


class FidelityReadOnlyAdapter(BrokerAdapter):
    """SnapTrade Personal only; there is intentionally no order method."""
    def __init__(self, audit: BrokerAudit, secrets=None):
        self.audit = audit
        self.secrets = secrets or KeychainSecrets()

    def _client(self):
        try:
            from snaptrade_client import SnapTrade, SnapTradeAuth
        except ImportError:
            raise BrokerError("Install the optional SnapTrade Personal SDK for Fidelity read-only data") from None
        return SnapTrade(auth=SnapTradeAuth.personal_api_key(
            client_id=self.secrets.get("GrowthDesk.SnapTrade.ClientId"),
            consumer_key=self.secrets.get("GrowthDesk.SnapTrade.ConsumerKey")))

    def connection_url(self) -> str:
        try:
            result = self._client().authentication.login_snap_trade_user()
            url = result.body["redirectURI"]
            if not url.startswith("https://"):
                raise BrokerError("SnapTrade returned an invalid connection URL")
            self.audit.record("fidelity_snaptrade", "POST", "/snapTrade/login", "ok", "connection portal")
            return url
        except BrokerError:
            raise
        except Exception as error:
            self.audit.record("fidelity_snaptrade", "POST", "/snapTrade/login", "error", type(error).__name__)
            raise BrokerError("Could not start the approved SnapTrade connection") from None

    def _accounts(self):
        try:
            client = self._client()
            connections = client.connections.list_brokerage_authorizations().body
            fidelity_ids = {connection["id"] for connection in connections
                            if not connection.get("disabled") and
                            "FIDELITY" in connection.get("brokerage", {}).get("slug", "").upper()}
            self.audit.record("fidelity_snaptrade", "GET", "/authorizations", "ok", "connection list")
            items = client.account_information.list_all_user_accounts().body["results"]
            self.audit.record("fidelity_snaptrade", "GET", "/accounts/all", "ok", "account list")
            return [item for item in items if item.get("kind") == "investment" and
                    item.get("connection_id") in fidelity_ids]
        except BrokerError:
            raise
        except Exception as error:
            self.audit.record("fidelity_snaptrade", "GET", "/accounts/all", "error", type(error).__name__)
            raise BrokerError("Could not read the approved Fidelity connection") from None

    def account(self) -> dict:
        return {"accounts": self._accounts(), "read_only": True}

    def positions(self) -> list[dict]:
        client = self._client()
        output = []
        for account in self._accounts():
            try:
                response = client.account_information.get_all_account_positions(account_id=account["id"])
                output.append({"account_id": account["id"], "positions": response.body})
                self.audit.record("fidelity_snaptrade", "GET", "/accounts/positions", "ok", "positions")
            except Exception as error:
                self.audit.record("fidelity_snaptrade", "GET", "/accounts/positions", "error", type(error).__name__)
                raise BrokerError("Could not read Fidelity positions through SnapTrade") from None
        return output

    def orders(self) -> list[dict]:
        client = self._client()
        output = []
        for account in self._accounts():
            try:
                response = client.account_information.get_all_account_orders(account_id=account["id"])
                output.append({"account_id": account["id"], "orders": response.body})
                self.audit.record("fidelity_snaptrade", "GET", "/accounts/orders/all", "ok", "orders")
            except Exception as error:
                self.audit.record("fidelity_snaptrade", "GET", "/accounts/orders/all", "error", type(error).__name__)
                raise BrokerError("Could not read Fidelity order history through SnapTrade") from None
        return output

    def balances(self) -> list[dict]:
        client = self._client()
        output = []
        for account in self._accounts():
            try:
                response = client.account_information.get_user_account_balance(account_id=account["id"])
                output.append({"account_id": account["id"], "balances": response.body})
                self.audit.record("fidelity_snaptrade", "GET", "/accounts/balances", "ok", "balances")
            except Exception as error:
                self.audit.record("fidelity_snaptrade", "GET", "/accounts/balances", "error", type(error).__name__)
                raise BrokerError("Could not read Fidelity balances through SnapTrade") from None
        return output

    def transactions(self) -> list[dict]:
        client = self._client()
        output = []
        for account in self._accounts():
            try:
                response = client.account_information.get_account_transactions(account_id=account["id"])
                output.append({"account_id": account["id"], "transactions": response.body})
                self.audit.record("fidelity_snaptrade", "GET", "/accounts/transactions", "ok", "transactions")
            except Exception as error:
                self.audit.record("fidelity_snaptrade", "GET", "/accounts/transactions", "error", type(error).__name__)
                raise BrokerError("Could not read Fidelity transactions through SnapTrade") from None
        return output
