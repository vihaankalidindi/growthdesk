"""Check the frozen Mac app before distributing it."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
import json
import os
import subprocess
import sys
import time


def main() -> None:
    executable = Path(sys.argv[1])
    if not executable.is_file():
        raise SystemExit(f"Missing packaged executable: {executable}")
    with TemporaryDirectory() as data_dir:
        env = {**os.environ, "GROWTHDESK_ADVISOR_DATA_DIR": data_dir,
               "GROWTHDESK_ADVISOR_NO_OPEN": "1"}
        process = subprocess.Popen([str(executable)], env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(120):
                if process.poll() is not None:
                    raise RuntimeError(f"Packaged app exited before startup: {process.returncode}")
                try:
                    with urlopen("http://127.0.0.1:8766/api/state", timeout=1) as response:
                        state = json.load(response)
                    if state.get("app_name") == "GrowthDesk" and state.get("phase") == 5:
                        break
                except (OSError, ValueError):
                    time.sleep(0.25)
            else:
                raise RuntimeError("Packaged advisor did not become ready")
            with urlopen("http://127.0.0.1:8766/", timeout=3) as response:
                if b"GrowthDesk" not in response.read():
                    raise RuntimeError("Packaged dashboard is missing")
            with urlopen("http://127.0.0.1:8766/assets/app-icon.png", timeout=3) as response:
                if response.read(8) != b"\x89PNG\r\n\x1a\n":
                    raise RuntimeError("Packaged app icon is missing")
            print("Packaged advisor started, served its dashboard, and served its icon")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


if __name__ == "__main__":
    main()
