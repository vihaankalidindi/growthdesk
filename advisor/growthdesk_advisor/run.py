"""Start the private GrowthDesk advisor dashboard on loopback only."""
from __future__ import annotations

from pathlib import Path
from threading import Thread
import json
import argparse
import time
import webbrowser
import subprocess
import sys
from urllib.request import urlopen

from dotenv import load_dotenv
import uvicorn

from .app import create_app


def _advisor_running(url: str) -> bool:
    """A second Finder launch should open the already-running local dashboard."""
    try:
        with urlopen(f"{url}/api/state", timeout=1) as response:
            state = json.load(response)
        return (state.get("app_name") == "GrowthDesk" and state.get("phase") == 5
                and state.get("build_id") == "advisor-1.0.0-alpha.1-market3")
    except (OSError, ValueError, TypeError):
        return False


def _open_dashboard(url: str) -> None:
    if sys.platform == "darwin":
        try:
            subprocess.run(["/usr/bin/open", url], check=True, timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except (OSError, subprocess.SubprocessError):
            pass
    webbrowser.open(url)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the private GrowthDesk Advisor dashboard")
    parser.add_argument("--open", action="store_true", help="open the dashboard when it is ready")
    args = parser.parse_args()
    root = Path(__file__).parents[1]
    load_dotenv(root / ".env")
    config_path = root / "config.json"
    config = json.loads(config_path.read_text()) if config_path.exists() else {"port": 8766}
    port = config.get("port", 8766)
    if not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 65535:
        raise SystemExit("config.json must contain a port between 1024 and 65535")
    url = f"http://127.0.0.1:{port}"
    if args.open and _advisor_running(url):
        _open_dashboard(url)
        return
    try:
        app = create_app(market_provider=config.get("market_provider", "nasdaq"),
                         ollama_port=config.get("ollama_port", 11434),
                         background_scheduler=True)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                          access_log=False, log_level="warning"))
    if args.open:
        def open_when_ready() -> None:
            for _ in range(300):
                if server.started:
                    _open_dashboard(url)
                    return
                if server.should_exit:
                    return
                time.sleep(0.1)

        Thread(target=open_when_ready, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
