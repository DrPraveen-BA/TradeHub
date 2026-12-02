#!/usr/bin/env bash
# Cloud refresh: rebuilds TradeHub from fresh market data. Used by the scheduled "TradeHub daily refresh" task.
#   bash cloud/refresh.sh premarket   # 8:05 AM: regime, news, levels, IPOs, global (skips fundamentals)
#   bash cloud/refresh.sh daily       # 6:50 PM: full run with fundamentals, F&O bhavcopy, all tabs
set -euo pipefail
cd "$(dirname "$0")/.."
MODE="${1:-daily}"
export TZ=Asia/Kolkata          # sessions, cut-offs and timestamps are all IST
pip install -q --break-system-packages -r requirements.txt >/dev/null 2>&1 || pip install -q -r requirements.txt
python cloud/check_access.py
python run.py "$MODE" --no-open
echo "HOME=reports/site/index.html"
echo "DASHBOARD=reports/latest.html"
