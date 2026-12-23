import argparse
import sqlite3
from datetime import date

import pytest

from elliott_scanner import backup, cli, notify
from elliott_scanner.store import Store

VERSION = {"version": 4, "created": "2026-11-07T10:00:00", "reference": 3, "weights": {"a": 1.0}, "report": {"passed": False}}
ROW = {"as_of": "2026-11-06", "symbol": "L", "data": {"target": 1}}


@pytest.fixture
def store(tmp_path):
    result = Store(tmp_path / "market.sqlite")
    result.save_live(3, [ROW])
    result.save_version(VERSION)
    result.save_signals("2026-11-07T09:00:00", [("L", "entry")])
    yield result
    result.close()


def daily_args(**fields):
    return argparse.Namespace(dry_run=False, skip_fetch=True, all=False, **fields)


def test_backup_holds_what_cannot_be_reloaded(store, tmp_path):
    target = backup.write(store, tmp_path / "sicherung", date(2026, 11, 7))
    assert target.name == "elliott_2026-11-07.sqlite"
    copy = Store(target)
    assert copy.load_live(3)[0]["data"] == {"target": 1}
    assert copy.load_versions()[0]["version"] == 4
    assert ("L", "entry") in copy.load_signals()
    copy.close()


def test_backup_leaves_prices_out(store, tmp_path):
    store.conn.execute("INSERT INTO bars VALUES ('L', '2026-11-06', 1, 1, 1, 1, 1)")
    store.conn.commit()
    target = backup.write(store, tmp_path, date(2026, 11, 7))
    conn = sqlite3.connect(target)
    assert conn.execute("SELECT COUNT(*) FROM bars").fetchone()[0] == 0
    conn.close()


def test_second_backup_of_a_day_replaces_the_first(store, tmp_path):
    backup.write(store, tmp_path, date(2026, 11, 7))
    store.save_live(3, [{**ROW, "as_of": "2026-11-07"}])
    target = backup.write(store, tmp_path, date(2026, 11, 7))
    copy = Store(target)
    assert len(copy.load_live(3)) == 2
    copy.close()
    assert not list(tmp_path.glob("*.tmp"))


def test_only_the_newest_backups_stay(store, tmp_path):
    folder = tmp_path / "sicherung"
    for day in range(1, 21):
        backup.write(store, folder, date(2026, 11, day))
    names = sorted(path.name for path in folder.glob(backup.PATTERN))
    assert len(names) == backup.KEEP and names[0] == "elliott_2026-11-07.sqlite"
    assert backup.latest(folder).name == "elliott_2026-11-20.sqlite"


def test_restore_brings_back_what_is_missing(store, tmp_path):
    target = backup.write(store, tmp_path / "sicherung", date(2026, 11, 7))
    fresh = Store(tmp_path / "neu.sqlite")
    fresh.restore_from(target)
    assert len(fresh.load_live(3)) == 1 and len(fresh.load_versions()) == 1
    fresh.close()


def test_restore_never_overwrites_a_frozen_day(store, tmp_path):
    target = backup.write(store, tmp_path / "sicherung", date(2026, 11, 7))
    other = Store(tmp_path / "neu.sqlite")
    other.save_live(3, [{**ROW, "data": {"target": 2}}])
    other.restore_from(target)
    assert other.load_live(3)[0]["data"] == {"target": 2}
    other.close()


def test_backup_folder_comes_from_the_settings(monkeypatch, tmp_path):
    monkeypatch.delenv("ELLIOTT_BACKUP_DIR", raising=False)
    monkeypatch.setenv("OneDrive", str(tmp_path))
    assert backup.folder() == tmp_path / "Elliott-Wave-Scanner-Backup"
    monkeypatch.setenv("ELLIOTT_BACKUP_DIR", str(tmp_path / "eigen"))
    assert backup.folder() == tmp_path / "eigen"


def test_no_backup_folder_is_an_error_not_a_local_copy(monkeypatch):
    monkeypatch.delenv("ELLIOTT_BACKUP_DIR", raising=False)
    monkeypatch.delenv("OneDrive", raising=False)
    with pytest.raises(RuntimeError, match="backup folder"):
        backup.folder()


def test_alert_hides_the_token_and_shortens(monkeypatch):
    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "geheim")
    monkeypatch.setattr(notify, "send", sent.append)
    notify.alert("Adresse /botgeheim/send " + "x" * 2000)
    assert "geheim" not in sent[0] and "***" in sent[0] and len(sent[0]) < 600


def test_failed_alert_does_not_hide_the_original_error(monkeypatch):
    def fail(text):
        raise RuntimeError("Telegram not reachable")

    monkeypatch.setattr(notify, "send", fail)
    notify.alert("Tageslauf abgebrochen")


@pytest.fixture
def alerts(monkeypatch):
    sent = []
    monkeypatch.setattr(cli, "load_env", lambda: None)
    monkeypatch.setattr(notify, "alert", sent.append)
    return sent


def test_crashed_daily_run_alerts_and_still_fails(alerts, monkeypatch):
    def crash(args):
        raise ValueError("broken")

    monkeypatch.setattr(cli, "run_daily", crash)
    with pytest.raises(ValueError):
        cli.cmd_daily(daily_args())
    assert alerts == ["Daily run aborted: broken"]


def test_daily_run_without_counts_alerts_too(alerts, monkeypatch):
    def stop(args):
        raise SystemExit("No counts available.")

    monkeypatch.setattr(cli, "run_daily", stop)
    with pytest.raises(SystemExit):
        cli.cmd_daily(daily_args())
    assert alerts == ["Daily run aborted: No counts available."]


def test_dry_run_stays_silent(alerts, monkeypatch):
    def crash(args):
        raise ValueError("broken")

    monkeypatch.setattr(cli, "run_daily", crash)
    with pytest.raises(ValueError):
        cli.cmd_daily(argparse.Namespace(dry_run=True))
    assert alerts == []


def test_failed_learning_alerts_and_lets_the_run_finish(alerts, monkeypatch):
    def crash(*args):
        raise ValueError("broken")

    monkeypatch.setattr(cli.learn, "run", crash)
    cli.calibrate([], {})
    assert len(alerts) == 1 and "Learning loop failed" in alerts[0] and "broken" in alerts[0]


def test_failed_backup_alerts(alerts, monkeypatch, tmp_path):
    def crash():
        raise RuntimeError("No backup folder")

    monkeypatch.setattr(cli, "open_store", lambda: Store(tmp_path / "market.sqlite"))
    monkeypatch.setattr(cli.backup, "folder", crash)
    cli.save_backup()
    assert alerts == ["Backup failed: No backup folder"]


def test_failed_prices_name_the_values():
    assert cli.failed_text(["A", "B"], 257) == "Prices for 2 of 257 assets not loaded: A, B"
    many = cli.failed_text([f"W{i}" for i in range(13)], 257)
    assert many.endswith("W9 and 3 more")


def test_backup_holds_the_outlooks(store, tmp_path):
    store.save_outlook("2026-12-14", {"text": "Lage", "news": []})
    copy = Store(backup.write(store, tmp_path / "sicherung", date(2026, 12, 14)))
    assert copy.load_outlook()["text"] == "Lage"
    copy.close()
