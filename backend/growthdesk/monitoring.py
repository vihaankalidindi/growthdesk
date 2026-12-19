"""Background broker reconciliation and local alerts while the app is open."""
from datetime import datetime, timezone
from threading import Event, Lock, Thread
from zoneinfo import ZoneInfo

from .brokers import BrokerError


class Monitoring:
    def __init__(self, service):
        self.service = service
        self.stop = Event()
        self.wake = Event()
        self.lock = Lock()
        self.status = {}
        self.thread = Thread(target=self._loop, name="GrowthDesk monitor", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        self.thread.join(timeout=2)

    def _loop(self):
        while not self.stop.is_set():
            self.wake.wait(60)
            self.wake.clear()
            if self.stop.is_set():
                return
            if self.service.settings.get()["monitor_enabled"]:
                self.check()

    def snapshot(self):
        return {**self.status, "enabled": self.service.settings.get()["monitor_enabled"],
                "events": self.service.settings.monitor_events()}

    def check(self):
        with self.lock:
            settings = self.service.settings
            config = settings.get()
            keys = set(self.service.broker_secrets.available())
            now = datetime.now(timezone.utc)
            day = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
            routes = {}
            if {"GrowthDesk.AlpacaPaper.Key", "GrowthDesk.AlpacaPaper.Secret"} <= keys or config["broker"] == "alpaca":
                routes["Alpaca paper"] = self.service.sync_alpaca_paper
            if config["broker"] == "ibkr":
                routes["IBKR paper"] = self.service.sync_ibkr_paper
            if config["mode"] == "live" or config["live_enabled_by_user"] or settings.has_unresolved_order(None, "live"):
                routes["Alpaca live"] = self.service.sync_alpaca_live
            outcomes = {}
            for name, sync in routes.items():
                if self.stop.is_set():
                    break
                try:
                    result = sync()
                    outcomes[name] = result.get("mark_message", "Account and orders checked")
                    if result.get("daily_halt"):
                        settings.monitor_event(f"daily-limit:{name}:{day}", "Daily loss limit reached",
                                               f"{name} is blocked for new entries for the rest of the session.")
                    if name == "Alpaca paper" and result.get("mark_recorded"):
                        self._reports(day)
                except (BrokerError, ValueError) as error:
                    outcomes[name] = str(error)
                    settings.monitor_event(f"broker:{name}:{day}:{error}", f"{name} check needs attention", str(error))
                except Exception as error:
                    outcomes[name] = "The check failed. Open Journal for the error type."
                    settings.log("monitor_error", type(error).__name__, {"broker": name})
                    settings.monitor_event(f"broker:{name}:{day}:unexpected", f"{name} check failed", outcomes[name])
            if self.stop.is_set():
                return self.status
            halt = settings.halt_status()
            if halt["halted"]:
                settings.monitor_event(f"drawdown:{halt['since']}", "Trading halted", halt["reason"])
            for row in settings.proposals():
                if row["status"] in ("partially_filled", "unknown", "submitting"):
                    settings.monitor_event(f"order:{row['id']}:{row['status']}", "Check a working order",
                                           "Confirm the filled quantity and protective stop at your broker before adding exposure.")
            self.status = {"checked_at": now.isoformat(), "accounts": outcomes,
                           "message": "Broker checks complete" if outcomes else "Select a paper broker to monitor in Brokers"}
            return self.snapshot()

    def _reports(self, day):
        settings = self.service.settings
        summary = settings.forward_summary()
        if "equity" not in summary:
            return
        change = summary.get("daily_return")
        daily = f"Alpaca paper equity ${summary['equity']:,.2f}."
        if change is not None:
            daily += f" Change since the prior saved session {change:+.2%}."
        settings.monitor_event(f"daily:{day}", "Paper daily summary", daily)
        if datetime.fromisoformat(day).weekday() == 4:
            weekly = (f"Alpaca paper {summary['week_return']:+.2%}, SPY {summary['spy_week_return']:+.2%} "
                      f"since {summary['week_start']}. {summary['week_fills']} completed entries in this period.")
            if summary["underperformed_spy_week"]:
                weekly += " Paper underperformed SPY."
            settings.monitor_event(f"weekly:{day}", "Paper weekly report", weekly)
