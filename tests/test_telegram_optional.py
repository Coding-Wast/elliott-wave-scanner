"""Telegram is optional: without it the runs finish, only the bot and the messages are left out."""

import argparse

import pytest

from elliott_scanner import cli, notify


@pytest.fixture
def no_telegram(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setattr(cli, "load_env", lambda: None)
    monkeypatch.setattr(notify, "call", lambda *args, **kwargs: pytest.fail("nothing may be sent"))


def test_without_telegram_messages_are_skipped_not_fatal(no_telegram, capsys):
    notify.send("Elliott update")
    notify.send_photo(b"png", "SAP")
    notify.alert("Backup failed")
    assert "Telegram is not set up" in capsys.readouterr().out


def test_half_configured_telegram_is_still_an_error(no_telegram, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test")
    with pytest.raises(RuntimeError, match="TELEGRAM_CHAT_ID"):
        notify.send("x")


def test_bot_and_chat_id_say_what_is_missing(no_telegram):
    with pytest.raises(SystemExit, match="TELEGRAM"):
        cli.cmd_bot(argparse.Namespace())
    with pytest.raises(SystemExit, match="TELEGRAM_BOT_TOKEN"):
        cli.cmd_chat_id(argparse.Namespace())


def test_dashboard_with_bot_starts_without_telegram(no_telegram, monkeypatch, capsys):
    started, polled = [], []
    monkeypatch.setattr(cli.bot, "run", lambda *args: polled.append(True))
    monkeypatch.setattr("elliott_scanner.dashboard.Scanner.watch", lambda self: None)
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: started.append(True))
    monkeypatch.setattr("elliott_scanner.dashboard.Scanner.start", lambda self, load_prices: True)
    cli.cmd_dashboard(argparse.Namespace(bot=True, no_browser=True, port=8765))
    assert started == [True] and polled == [] and "without the Telegram bot" in capsys.readouterr().out
