"""Launch the Mac app, exercise its views, and check that its child exits."""
import json
import os
from pathlib import Path
import plistlib
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


def wait_file(path, process, logfile, seconds=75):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"GrowthDesk exited ({process.returncode}): {logfile.read_text()[-3000:]}")
        if path.exists():
            return json.loads(path.read_text())
        sleep(0.2)
    raise RuntimeError(f"Missing {path.name}: {logfile.read_text()[-3000:]}")


def require_auth(port, path):
    try:
        with urlopen(f"http://127.0.0.1:{port}{path}", timeout=2):
            raise RuntimeError(f"{path} accepted a request without local authorization")
    except HTTPError as error:
        with error:
            if error.code != 401:
                raise


def check_app(app: Path):
    metadata = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    binary = app / "Contents/MacOS" / metadata["CFBundleExecutable"]
    if metadata["CFBundleShortVersionString"] != Path("VERSION").read_text().strip():
        raise RuntimeError("App and release version differ")
    with TemporaryDirectory(prefix="growthdesk-launch-") as directory, socket.socket() as legacy:
        # Occupy the retired port before opening the real distributed app.
        legacy.bind(("127.0.0.1", 8765))
        legacy.listen()
        root = Path(directory)
        logfile = root / "native.log"
        environment = {**os.environ, "GROWTHDESK_MAC_SMOKE_DIR": directory}
        with logfile.open("w") as output:
            process = subprocess.Popen([str(binary)], env=environment, stdout=output, stderr=output)
        try:
            ready = wait_file(root / "ready.json", process, logfile)
            assert ready["port"] not in (8765, 8766)
            require_auth(ready["port"], "/status")
            require_auth(ready["advisor_port"], "/")
            window = wait_file(root / "window.json", process, logfile)
            assert len(set(window["screens"])) == 12, window
            assert window["advisor_refresh"] and window["responsive_window"], window
            print("Native first launch, all 12 screens at both window sizes, Advisor refresh, and local authorization passed", flush=True)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        deadline = monotonic() + 10
        for port in (ready["port"], ready["advisor_port"]):
            while monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                        sleep(0.15)
                except OSError:
                    break
            else:
                raise RuntimeError("A child service survived after the native app stopped")
        print("Old port was bypassed. Both private listeners stopped with the app.", flush=True)


if __name__ == "__main__":
    check_app(Path(sys.argv[1]).resolve())
