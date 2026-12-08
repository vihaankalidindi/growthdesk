#!/bin/bash
set -euo pipefail
exec "$(cd "$(dirname "$0")" && pwd)/advisor/Start GrowthDesk Advisor.command"
