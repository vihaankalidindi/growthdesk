#!/bin/bash
# Double-click from Finder. The first run installs only this advisor's Python packages.
set -euo pipefail
umask 077
cd "$(dirname "$0")"

supported_python() {
    "$1" -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 15) else 1)' >/dev/null 2>&1
}

chosen_python=""
for candidate in python3.13 /opt/homebrew/bin/python3.13 /usr/local/bin/python3.13 \
                 python3.12 python3.14 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && supported_python "$candidate"; then
        chosen_python="$candidate"
        break
    fi
done

if [ -z "$chosen_python" ]; then
    echo "GrowthDesk Advisor needs Python 3.11 through 3.14."
    echo "On a Mac with Homebrew, run: brew install python@3.13"
    echo "Then double-click this file again."
    read -r -p "Press Return to close this window..." _ || true
    exit 1
fi

if [ ! -x .venv/bin/python ] || ! supported_python .venv/bin/python; then
    echo "Preparing GrowthDesk Advisor with $chosen_python..."
    "$chosen_python" -m venv --clear .venv
fi

requirements_hash="$(shasum -a 256 requirements.txt | awk '{print $1}')"
installed_hash="$(cat .venv/.growthdesk-requirements.sha256 2>/dev/null || true)"
if [ "$requirements_hash" != "$installed_hash" ] || \
   ! .venv/bin/python -c 'import fastapi, pydantic, uvicorn, dotenv, httpx, apscheduler' >/dev/null 2>&1; then
    echo "Installing GrowthDesk Advisor packages. Internet access is needed on the first run..."
    .venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt
    printf '%s\n' "$requirements_hash" > .venv/.growthdesk-requirements.sha256
fi

port="$(.venv/bin/python -c 'import json,pathlib; path=pathlib.Path("config.json"); print(json.loads(path.read_text()).get("port",8766) if path.exists() else 8766)')"
url="http://127.0.0.1:$port"
if /usr/bin/curl -fsS --max-time 2 "$url/api/state" 2>/dev/null | /usr/bin/grep -q '"app_name":"GrowthDesk"'; then
    echo "GrowthDesk Advisor is already running. Opening it now."
    /usr/bin/open "$url"
    exit 0
fi

echo "Starting GrowthDesk Advisor at $url"
echo "Keep this window open while using the app. Press Control-C here to stop it."
exec .venv/bin/python -m growthdesk_advisor.run --open
