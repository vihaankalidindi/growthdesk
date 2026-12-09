#!/bin/bash
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "GrowthDesk Advisor installers must be built on macOS." >&2
    exit 1
fi

project_dir="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$project_dir"
version="$(cat advisor/VERSION)"
if [[ ! "$version" =~ ^1\.0\.0-alpha\.[0-9]+$ ]]; then
    echo "Advisor VERSION must use the 1.0.0-alpha.N format." >&2
    exit 1
fi

build_dir="$project_dir/.advisor-release-build"
dist_dir="$project_dir/dist"
app_dir="$build_dir/dist/GrowthDesk Advisor.app"
mkdir -p "$build_dir"
cp "$project_dir/Assets/AppIcon.png" "$build_dir/app-icon.png"
icon_tmp="$(mktemp -d "${TMPDIR:-/tmp}/GrowthDeskAdvisorIcon.XXXXXX")"
trap 'rm -rf "$icon_tmp"' EXIT
iconset="$icon_tmp/AppIcon.iconset"
mkdir -p "$iconset" "$dist_dir"
for item in '16 icon_16x16.png' '32 icon_16x16@2x.png' \
            '32 icon_32x32.png' '64 icon_32x32@2x.png' \
            '128 icon_128x128.png' '256 icon_128x128@2x.png' \
            '256 icon_256x256.png' '512 icon_256x256@2x.png' \
            '512 icon_512x512.png' '1024 icon_512x512@2x.png'; do
    read -r size name <<< "$item"
    sips -s format png -z "$size" "$size" "$project_dir/Assets/AppIcon.png" \
        --out "$iconset/$name" >/dev/null
done
iconutil -c icns -o "$icon_tmp/AppIcon.icns" "$iconset"

python3 -m PyInstaller --noconfirm --clean --windowed --onedir \
    --name 'GrowthDesk Advisor' \
    --osx-bundle-identifier com.growthdesk.advisor \
    --icon "$icon_tmp/AppIcon.icns" \
    --paths "$project_dir/advisor" \
    --add-data "$project_dir/advisor/growthdesk_advisor/index.html:growthdesk_advisor" \
    --add-data "$build_dir/app-icon.png:growthdesk_advisor" \
    --collect-all uvicorn --collect-all apscheduler --collect-data certifi \
    --distpath "$build_dir/dist" --workpath "$build_dir/work" \
    --specpath "$build_dir" advisor/Scripts/service_entry.py

python3 - "$app_dir/Contents/Info.plist" <<'PY'
import plistlib
import sys
from pathlib import Path
path = Path(sys.argv[1])
with path.open('rb') as source:
    info = plistlib.load(source)
info['CFBundleName'] = 'GrowthDesk Advisor'
info['CFBundleDisplayName'] = 'GrowthDesk Advisor'
info['CFBundleShortVersionString'] = '1.0.0'
info['CFBundleVersion'] = '1.0.0'
info['LSMinimumSystemVersion'] = '12.0'
with path.open('wb') as target:
    plistlib.dump(info, target)
PY

# Finder activates an already-running app instead of launching its executable
# again. A native window handles that activation and opens the browser every time.
mv "$app_dir/Contents/MacOS/GrowthDesk Advisor" \
   "$app_dir/Contents/MacOS/GrowthDesk Advisor Service"
swiftc -O -target arm64-apple-macos12.0 -framework AppKit \
    -o "$app_dir/Contents/MacOS/GrowthDesk Advisor" \
    advisor/Scripts/AdvisorLauncher.swift

codesign --force --deep --sign - "$app_dir"
codesign --verify --deep --strict "$app_dir"
python3 advisor/Scripts/smoke-packaged-advisor.py \
    "$app_dir/Contents/MacOS/GrowthDesk Advisor Service"

zip_path="$dist_dir/GrowthDesk-Advisor-Apple-Silicon-$version.zip"
pkg_path="$dist_dir/GrowthDesk-Advisor-Apple-Silicon-$version.pkg"
rm -f "$zip_path"
ditto -c -k --sequesterRsrc --keepParent "$app_dir" "$zip_path"
rm -f "$pkg_path"
pkgbuild --component "$app_dir" --install-location /Applications \
    --identifier com.growthdesk.advisor --version 1.0.0 "$pkg_path"
rm -rf "$build_dir/package-check"
pkgutil --expand "$pkg_path" "$build_dir/package-check"
test -f "$build_dir/package-check/PackageInfo"
echo "Packaged $pkg_path and $zip_path"
