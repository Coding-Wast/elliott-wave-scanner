#!/bin/sh
# Daily run for systemd, counterpart of scripts/daily.cmd. Output goes to data/daily.log as on Windows.
cd "$(dirname "$0")/../.." || exit 1
export PYTHONIOENCODING=utf-8
mkdir -p data
echo "=== $(date '+%Y-%m-%d %H:%M:%S')" >> data/daily.log
exec .venv/bin/elliott daily >> data/daily.log 2>&1
