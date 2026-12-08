#!/bin/bash
# Install or remove a per-user LaunchAgent so the local service survives closing the browser.
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Run this script on macOS." >&2
  exit 1
fi

advisor_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
venv_python="${advisor_dir}/.venv/bin/python"
agent_label="com.growthdesk.advisor"
agent_file="${HOME}/Library/LaunchAgents/${agent_label}.plist"
agent_target="gui/$(id -u)/${agent_label}"

if [[ "${1:-}" == "--remove" ]]; then
  launchctl bootout "${agent_target}" >/dev/null 2>&1 || true
  rm -f "${agent_file}"
  echo "GrowthDesk background service removed. Your portfolio database remains on this Mac."
  exit 0
fi
if [[ $# -ne 0 ]]; then
  echo "Usage: bash Scripts/monitor-macos.sh [--remove]" >&2
  exit 2
fi
if [[ ! -x "${venv_python}" ]]; then
  echo "Set up advisor/.venv with the README commands first." >&2
  exit 1
fi

launchctl bootout "${agent_target}" >/dev/null 2>&1 || true
"${venv_python}" - "${advisor_dir}" "${agent_file}" <<'PY'
from pathlib import Path
import json
import os
import plistlib
import socket
import sys

root, target = Path(sys.argv[1]), Path(sys.argv[2])
config_path = root / "config.json"
config = json.loads(config_path.read_text()) if config_path.exists() else {}
port = config.get("port", 8766)
if not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 65535:
    raise SystemExit("config.json must contain a valid port")
with socket.socket() as probe:
    probe.settimeout(0.5)
    if probe.connect_ex(("127.0.0.1", port)) == 0:
        raise SystemExit("The GrowthDesk port is already in use. Stop the Terminal service, then run this script again.")
logs = Path.home() / "Library/Logs/GrowthDeskAdvisor"
logs.mkdir(parents=True, exist_ok=True, mode=0o700)
for name in ("service.out.log", "service.err.log"):
    (logs / name).touch(mode=0o600, exist_ok=True)
target.parent.mkdir(parents=True, exist_ok=True)
value = {"Label": "com.growthdesk.advisor",
         "ProgramArguments": [str(root / ".venv/bin/python"), "-m", "growthdesk_advisor.run"],
         "WorkingDirectory": str(root),
         "EnvironmentVariables": {"PYTHONPATH": str(root)},
         "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 30,
         "StandardOutPath": str(logs / "service.out.log"),
         "StandardErrorPath": str(logs / "service.err.log")}
target.write_bytes(plistlib.dumps(value))
target.chmod(0o600)
PY
launchctl bootstrap "gui/$(id -u)" "${agent_file}"
echo "GrowthDesk now runs after login. Open the localhost port in advisor/config.json (default: http://127.0.0.1:8766)."
