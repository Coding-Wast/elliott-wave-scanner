# Running on a server in your home network

For a Raspberry Pi or a thin client, both under Linux. The scanner also runs on a single desktop computer: without the
network settings in `.env` the dashboard binds to localhost only and asks for no password.

**Not yet tested on real hardware.** The automated tests run these scripts' syntax check and the program on Linux x86, but
this guide has not been followed from start to finish on a Raspberry Pi or a thin client. Please report what does not work.

## Before you start

- **Never run two machines at once.** If the daily run or the bot run on both, every message arrives twice, and Telegram
  only allows one bot consumer. Switch off the old machine (step 5).
- **No port forwarding on the router.** The dashboard is meant for the home network, the password is no protection against
  the internet.
- **Put guests on the guest Wi-Fi.** Then their devices do not reach the server at all.

## 1. Operating system

- **Thin client:** Debian 13 "Trixie" without a desktop. During installation select only "SSH server" and "standard system
  utilities".
- **Raspberry Pi:** Raspberry Pi OS Lite, 64-bit, with the Raspberry Pi Imager. Set host name, user, SSH and time zone
  there.

Then log in over SSH and set up:

```bash
sudo timedatectl set-timezone Europe/Berlin
sudo apt update && sudo apt install -y git python3 python3-venv unattended-upgrades
```

The run times (08:00, 08:30, 18:00) are chosen for European time: the morning run gets the US and crypto, the evening run
DAX and Hang Seng. Adjust the timer files if you live elsewhere.

Give the device a **fixed address** in your router. A LAN cable is more stable than Wi-Fi.

## 2. Get the code

```bash
git clone https://github.com/Coding-Wast/elliott-wave-scanner.git
cd elliott-wave-scanner
```

## 3. Bring data from another machine (optional)

On the old machine, close the dashboard first and make sure no daily run is active, otherwise the copy is incomplete.
Then, with the user and address of the server:

```bash
scp data/market.sqlite .env config/positions.yaml user@192.168.1.50:elliott-wave-scanner/
```

On the server, move the files into place:

```bash
mkdir -p data && mv market.sqlite data/ && mv positions.yaml config/
```

`positions.yaml` only exists if you entered positions of your own.

## 4. Settings in .env

```bash
.venv/bin/elliott password        # only available after step 6, continue here then
nano .env
```

Add:

```
ELLIOTT_HOST=0.0.0.0
ELLIOTT_ALLOWED_HOSTS=192.168.1.50,elliott.home.arpa
ELLIOTT_PASSWORD_HASH=...      # the line printed by 'elliott password'
ELLIOTT_BACKUP_DIR=/mnt/backup/elliott
```

- `0.0.0.0` binds to all network interfaces of the server. That is more robust than the fixed address, because the service
  does not have to wait at boot until the network has its address. It is still only reachable under the names in
  `ELLIOTT_ALLOWED_HOSTS`.
- **Backup:** it has to go to a different device than the data, such as a USB stick or a network share. Without
  `ELLIOTT_BACKUP_DIR` every run reports by Telegram that the backup is missing.

## 5. Switch off the old Windows machine

In PowerShell on the Windows computer:

```powershell
Disable-ScheduledTask -TaskName "Elliott Wave Scanner daily run"
Disable-ScheduledTask -TaskName "Elliott Wave Scanner market brief"
```

The desktop shortcut also starts the bot, so leave it unused from now on. `Enable-ScheduledTask` brings the tasks back.

## 6. Set up

```bash
bash scripts/linux/setup.sh
```

The script creates the Python environment with the versions from `requirements.lock` and installs the systemd timers for
08:00, 08:30 and 18:00, plus the service for dashboard and bot, which starts at boot and after a crash. systemd catches up on
missed runs. Running the script again is harmless.

If installing a package fails, there is no ready-made build for your processor architecture. Then run
`sudo apt install -y build-essential python3-dev` and start the script again.

Afterwards finish step 4 (password) and run `sudo systemctl restart elliott-dashboard`.

## 7. AI texts: comments, market brief, outlook (optional)

To use another provider than Claude, see [AI texts in the README](../README.md#ai-texts-optional). For Claude:

```bash
curl -fsSL https://claude.ai/install.sh | bash
claude setup-token
```

Put the token into `.env` as `CLAUDE_CODE_OAUTH_TOKEN=...`. It expires after a year. Without a token the market brief is
sent as a fixed line of figures and the comments are missing.

## 8. Check

- Open `http://192.168.1.50:8000` in a browser and sign in.
- `systemctl list-timers 'elliott-*'` shows the next runs.
- Trigger a run with "Start daily run" in the dashboard: if the message arrives, Telegram is set up.
- Logs: `data/daily.log` for the runs, `journalctl -u elliott-dashboard` for dashboard and bot.

## Later

- **Update:** `git pull`, then `bash scripts/linux/setup.sh`.
- **Change the password:** `elliott password`, replace the line in `.env`, restart the dashboard.
- **Replace the SD card of a Pi with an SSD:** on a Pi 5 with an NVMe add-on, or move only the data to a USB SSD with
  `ELLIOTT_DATA_DIR`. The code does not change.
