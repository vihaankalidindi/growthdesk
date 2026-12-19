#!/bin/bash
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "Build GrowthDesk.app on macOS 14 or later with Xcode Command Line Tools installed." >&2
    exit 1
fi

# Recent macOS SDKs require SwiftUI macro plugins supplied with full Xcode.
# Select it for this build even when Command Line Tools is the system default.
if [[ -z "${DEVELOPER_DIR:-}" && -d /Applications/Xcode.app/Contents/Developer ]]; then
    export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
fi
selected_developer_dir="${DEVELOPER_DIR:-$(xcode-select -p 2>/dev/null || true)}"
if [[ -z "$selected_developer_dir" || "$selected_developer_dir" == *CommandLineTools* ]]; then
    echo "Full Xcode is required for this SwiftUI build. Install Xcode from the Mac App Store, open it once, then rerun this script." >&2
    exit 1
fi
if ! xcodebuild -version >/dev/null 2>&1; then
    echo "Open Xcode once to finish installation and accept its license, then rerun this script." >&2
    exit 1
fi

project_dir="$(cd "$(dirname "$0")/.." && pwd)"
cd "$project_dir"
version="$(cat "$project_dir/VERSION")"
if [[ ! "$version" =~ ^[1-9][0-9]*\.[0-9]+\.[0-9]+$ ]]; then
    echo "VERSION must be a release version such as 1.0.0." >&2
    exit 1
fi
python_bin=""
for candidate in "${GROWTHDESK_PYTHON:-}" "$(command -v python3 || true)" \
    /usr/local/bin/python3 /opt/homebrew/bin/python3 \
    /Library/Frameworks/Python.framework/Versions/Current/bin/python3; do
    if [[ -n "$candidate" && -x "$candidate" ]] &&
        "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
        python_bin="$candidate"
        break
    fi
done
if [[ -z "$python_bin" ]]; then
    echo "Python 3.11 or newer was not found. Install the macOS package from https://www.python.org/downloads/macos/ and rerun this script." >&2
    exit 1
fi
PYTHONPATH="$project_dir/backend" "$python_bin" -m unittest discover -s "$project_dir/backend/tests" -q
swift build -c release --product GrowthDesk
binary_dir="$(swift build -c release --show-bin-path)"
app_dir="$project_dir/dist/GrowthDesk.app"
rm -rf "$app_dir"
mkdir -p "$app_dir/Contents/MacOS" "$app_dir/Contents/Resources"
cp "$binary_dir/GrowthDesk" "$app_dir/Contents/MacOS/GrowthDesk"
icon_tmp="$(mktemp -d "${TMPDIR:-/tmp}/GrowthDeskIcon.XXXXXX")"
trap 'rm -rf "$icon_tmp"' EXIT
iconset="$icon_tmp/AppIcon.iconset"
mkdir "$iconset"
make_icon_size() {
    sips -s format png -z "$1" "$1" "$project_dir/Assets/AppIcon.png" \
        --out "$iconset/$2" >/dev/null
}
make_icon_size 16 icon_16x16.png
make_icon_size 32 icon_16x16@2x.png
make_icon_size 32 icon_32x32.png
make_icon_size 64 icon_32x32@2x.png
make_icon_size 128 icon_128x128.png
make_icon_size 256 icon_128x128@2x.png
make_icon_size 256 icon_256x256.png
make_icon_size 512 icon_256x256@2x.png
make_icon_size 512 icon_512x512.png
make_icon_size 1024 icon_512x512@2x.png
iconutil -c icns -o "$app_dir/Contents/Resources/AppIcon.icns" "$iconset"
printf '%s\n' "$python_bin" > "$app_dir/Contents/Resources/python-path.txt"
cp -R "$project_dir/backend" "$app_dir/Contents/Resources/backend"
if [[ -z "${GROWTHDESK_SERVICE_DIR:-}" ]]; then
    mkdir -p "$app_dir/Contents/Resources/advisor"
    cp -R "$project_dir/advisor/growthdesk_advisor" "$app_dir/Contents/Resources/advisor/"
    cp "$project_dir/Assets/AppIcon.png" "$app_dir/Contents/Resources/advisor/growthdesk_advisor/app-icon.png"
fi
cp -R "$project_dir/docs" "$app_dir/Contents/Resources/docs"
if [[ -n "${GROWTHDESK_SERVICE_DIR:-}" ]]; then
    if [[ ! -x "$GROWTHDESK_SERVICE_DIR/GrowthDeskService" ]]; then
        echo "The bundled service executable is missing from $GROWTHDESK_SERVICE_DIR" >&2
        exit 1
    fi
    cp -R "$GROWTHDESK_SERVICE_DIR" "$app_dir/Contents/Resources/Service"
fi
find "$app_dir/Contents/Resources/backend" -type d -name __pycache__ -prune -exec rm -rf {} +
cat > "$app_dir/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key><string>en</string>
    <key>CFBundleExecutable</key><string>GrowthDesk</string>
    <key>CFBundleIdentifier</key><string>com.growthdesk.local</string>
    <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
    <key>CFBundleName</key><string>GrowthDesk</string>
    <key>CFBundleIconFile</key><string>AppIcon.icns</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>$version</string>
    <key>CFBundleVersion</key><string>$version</string>
    <key>LSMinimumSystemVersion</key><string>14.0</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>LSMultipleInstancesProhibited</key><true/>
    <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict>
</plist>
PLIST
printf 'Built %s\n' "$app_dir"
