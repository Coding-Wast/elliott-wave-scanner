#!/bin/sh
# Market brief for systemd, counterpart of scripts/market.cmd. Output goes to data/daily.log.
cd "$(dirname "$0")/../.." || exit 1
export PYTHONIOENCODING=utf-8
mkdir -p data
echo "=== $(date '+%Y-%m-%d %H:%M:%S') market" >> data/daily.log
exec .venv/bin/elliott market >> data/daily.log 2>&1
