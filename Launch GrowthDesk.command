#!/bin/bash
set -euo pipefail
project_dir="$(cd "$(dirname "$0")" && pwd)"
bash "$project_dir/Scripts/build-macos.sh"
open "$project_dir/dist/GrowthDesk.app"
