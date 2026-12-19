"""Release the retired launchers' listeners before opening their local databases."""
import os
from pathlib import Path
import signal
import subprocess
import sys
from time import monotonic, sleep


def _output(command):
    return subprocess.run(command, capture_output=True, text=True, timeout=3).stdout.strip()


def _listeners(port):
    return {int(line) for line in _output(["/usr/sbin/lsof", "-nP", "-a", f"-iTCP:{port}",
                                          "-sTCP:LISTEN", "-t"]).splitlines() if line.isdecimal()}


def _is_legacy(pid, port, data_dir):
    record = _output(["/bin/ps", "-p", str(pid), "-o", "uid=", "-o", "command="])
    parts = record.split(maxsplit=1)
    if len(parts) != 2 or parts[0] != str(os.getuid()):
        return False
    command = parts[1]
    applications = (Path("/Applications"), Path.home() / "Applications")
    if port == 8765:
        service = "GrowthDesk.app/Contents/Resources/Service/GrowthDeskService"
        module = " -m growthdesk.server --data-dir " + str(data_dir)
        return (module in command or any(command.startswith(str(root / service) + " ") for root in applications))
    service = "GrowthDesk Advisor.app/Contents/MacOS/GrowthDesk Advisor"
    for root in applications:
        path = str(root / service)
        if command == path or command == path + " Service" or command.startswith(path + " -psn_"):
            return True
    return " -m growthdesk_advisor.run" in command


def stop_legacy(data_dir, advisor_dir) -> str:
    if sys.platform != "darwin" or data_dir != Path.home() / "Library/Application Support/GrowthDesk":
        return ""
    retired = []
    for port in (8765, 8766):
        if port == 8766 and advisor_dir != Path.home() / "Library/Application Support/GrowthDeskAdvisor":
            continue
        listeners = _listeners(port)
        legacy = {pid for pid in listeners if _is_legacy(pid, port, data_dir)}
        if port == 8766 and legacy:
            # The documented source LaunchAgent used this exact label. Boot it out
            # before terminating an orphan so KeepAlive can't restart it mid-upgrade.
            target = f"gui/{os.getuid()}/com.growthdesk.advisor"
            _output(["/bin/launchctl", "bootout", target])
            _output(["/bin/launchctl", "disable", target])
        for pid in legacy:
            if _is_legacy(pid, port, data_dir):
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        if legacy:
            deadline = monotonic() + 5
            while legacy.intersection(_listeners(port)) and monotonic() < deadline:
                sleep(0.2)
            if legacy.intersection(_listeners(port)):
                raise RuntimeError("An older GrowthDesk service is still running. Quit the old GrowthDesk app, then click Retry.")
            retired.append("Trading" if port == 8765 else "Advisor")
        elif listeners:
            retired.append("occupied legacy port " + str(port))
    if retired:
        return "Upgrade check completed. GrowthDesk is using its own private connection. Detected " + ", ".join(retired) + "."
    return ""
