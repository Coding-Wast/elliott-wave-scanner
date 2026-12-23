#!/usr/bin/env bash
# Sets up operation on Linux (Raspberry Pi OS or Debian, thin client or Pi), counterpart of setup_windows.ps1:
# Python environment with pinned versions, daily run at 08:00 and 18:00, market brief at 08:30, dashboard with bot as a service.
# Run as a normal user, the script calls sudo itself. Running it again is harmless, everything is replaced.
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
user="$(id -un)"
home="$(getent passwd "$user" | cut -d: -f6)"
cd "$root"

if [ "$user" = root ]; then
    echo "Please run as a normal user, not as root." >&2
    exit 1
fi
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    echo "Python 3.11 or newer is missing: sudo apt install python3 python3-venv" >&2
    exit 1
fi

echo "== Python environment"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.lock
.venv/bin/pip install --quiet --no-deps -e .
mkdir -p data

echo "== Checks"
if [ -f .env ]; then
    chmod 600 .env  # holds the tokens for Telegram and Claude
else
    echo "Note: .env is still missing, the template is .env.example."
fi
zone="$(timedatectl show -p Timezone --value 2>/dev/null || echo unknown)"
if [ "$zone" != Europe/Berlin ]; then
    echo "Warning: time zone is $zone, the runs are scheduled in local time and were planned for Europe/Berlin: sudo timedatectl set-timezone Europe/Berlin"
fi
command -v claude >/dev/null || [ -x "$home/.local/bin/claude" ] || \
    echo "Note: claude is missing, comments and market brief then come without AI (see docs/raspberry-pi.md)."

echo "== systemd"
for unit in scripts/linux/systemd/*; do
    sed -e "s|@ROOT@|$root|g" -e "s|@USER@|$user|g" -e "s|@HOME@|$home|g" "$unit" \
        | sudo tee "/etc/systemd/system/$(basename "$unit")" >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable --now elliott-daily.timer elliott-market.timer
sudo systemctl enable elliott-dashboard.service
sudo systemctl restart elliott-dashboard.service

systemctl list-timers 'elliott-*' --no-pager
echo "Done. Log of the runs: $root/data/daily.log, of the dashboard: journalctl -u elliott-dashboard"
