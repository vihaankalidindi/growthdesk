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
    --name GrowthDeskService --paths backend --paths advisor \
    --add-data "$project_dir/backend/tests:tests" \
    --add-data "$project_dir/advisor/growthdesk_advisor/index.html:growthdesk_advisor" \
    --add-data "$project_dir/Assets/AppIcon.png:growthdesk_advisor" \
    --collect-all snaptrade_client \
    --collect-all uvicorn --collect-all apscheduler \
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
python3 Scripts/smoke-macos-app.py "$app_dir"
rm -f "$project_dir/dist/GrowthDesk-Apple-Silicon.zip"
ditto -c -k --sequesterRsrc --keepParent "$app_dir" \
    "$project_dir/dist/GrowthDesk-Apple-Silicon.zip"
pkg_dir="$project_dir/dist/GrowthDesk-Apple-Silicon.pkg"
rm -f "$pkg_dir"
package_root="$project_dir/.release-build/package-root"
components="$project_dir/.release-build/components.plist"
rm -rf "$package_root"
mkdir "$package_root"
ditto "$app_dir" "$package_root/GrowthDesk.app"
pkgbuild --analyze --root "$package_root" "$components"
/usr/libexec/PlistBuddy -c 'Set :0:BundleIsRelocatable false' "$components"
/usr/libexec/PlistBuddy -c 'Set :0:BundleOverwriteAction upgrade' "$components"
pkgbuild --root "$package_root" --component-plist "$components" --install-location /Applications \
    --scripts "$project_dir/Scripts/installer" \
    --identifier com.growthdesk.local --version "$version" "$pkg_dir"
rm -rf "$project_dir/.release-build/package-check"
pkgutil --expand-full "$pkg_dir" "$project_dir/.release-build/package-check"
installed="$project_dir/.release-build/package-check/Payload/GrowthDesk.app"
test -x "$installed/Contents/MacOS/GrowthDesk"
codesign --verify --deep --strict "$installed"
python3 Scripts/smoke-macos-app.py "$installed"
echo "Packaged $pkg_dir and $project_dir/dist/GrowthDesk-Apple-Silicon.zip"
