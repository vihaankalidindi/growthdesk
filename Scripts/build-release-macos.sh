#!/bin/bash
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "A macOS runner is required to package GrowthDesk." >&2
    exit 1
fi

project_dir="$(cd "$(dirname "$0")/.." && pwd)"
cd "$project_dir"
version="$(cat "$project_dir/VERSION")"

# PyInstaller carries CPython and the local backend inside the downloadable app.
python3 -m PyInstaller --noconfirm --clean --onedir \
    --name GrowthDeskService --paths backend \
    --add-data "$project_dir/backend/tests:tests" \
    --collect-all snaptrade_client \
    --collect-data certifi \
    --distpath "$project_dir/.release-build/dist" \
    --workpath "$project_dir/.release-build/work" \
    --specpath "$project_dir/.release-build" \
    Scripts/service_entry.py

python3 Scripts/smoke-packaged-service.py \
    "$project_dir/.release-build/dist/GrowthDeskService/GrowthDeskService" \
    "$project_dir/backend/reports"

GROWTHDESK_SERVICE_DIR="$project_dir/.release-build/dist/GrowthDeskService" \
    bash Scripts/build-macos.sh

app_dir="$project_dir/dist/GrowthDesk.app"
codesign --force --deep --sign - "$app_dir"
codesign --verify --deep --strict "$app_dir"
ditto -c -k --sequesterRsrc --keepParent "$app_dir" \
    "$project_dir/dist/GrowthDesk-Apple-Silicon.zip"
pkg_dir="$project_dir/dist/GrowthDesk-Apple-Silicon.pkg"
rm -f "$pkg_dir"
pkgbuild --component "$app_dir" --install-location /Applications \
    --identifier com.growthdesk.local --version "$version" "$pkg_dir"
rm -rf "$project_dir/.release-build/package-check"
pkgutil --expand "$pkg_dir" "$project_dir/.release-build/package-check"
test -f "$project_dir/.release-build/package-check/PackageInfo"
echo "Packaged $pkg_dir and $project_dir/dist/GrowthDesk-Apple-Silicon.zip"
