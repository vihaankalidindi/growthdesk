"""Verify that the self-contained service starts and answers authenticated requests."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import Request, urlopen


def main() -> None:
    service = Path(sys.argv[1]).resolve()
    reports = Path(sys.argv[2]).resolve()
    token = "growthdesk-package-smoke-token-1234567890"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with TemporaryDirectory(prefix="growthdesk-smoke-") as temp:
        environment = os.environ.copy()
        environment["GROWTHDESK_LOCAL_TOKEN"] = token
        process = subprocess.Popen(
            [str(service), "--data-dir", str(Path(temp) / "data"),
             "--report-dir", str(reports), "--port", str(port)],
            env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True,
        )
        try:
            request = Request(f"http://127.0.0.1:{port}/status",
                              headers={"Authorization": f"Bearer {token}"})
            deadline = monotonic() + 20
            while monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"Packaged service exited: {process.stderr.read()}")
                try:
                    with urlopen(request, timeout=1) as response:
                        status = json.load(response)
                    if status.get("service") != "GrowthDesk" or not status.get("risk_tests_passed"):
                        raise RuntimeError(f"Unexpected service status: {status}")
                    print("Packaged service started; risk tests passed")
                    return
                except URLError:
                    sleep(0.25)
            raise RuntimeError("Packaged service did not answer within 20 seconds")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()
