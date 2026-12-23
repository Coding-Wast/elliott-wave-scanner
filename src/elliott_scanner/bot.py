"""Telegram bot for /check SYMBOL. Answers only your own chat ID, everyone else is ignored."""

import logging
import os
import time
from collections.abc import Callable
from pathlib import Path

from . import comment, fundamentals, notify, report, scan
from .config import Asset
from .store import Store

RETRY_SECONDS = 30
CHECK_LINK = "/check_"
USAGE = "Commands: /check SYMBOL, for example /check SAP, /check BTC or /check 0700, and /live for the live check"

log = logging.getLogger(__name__)


def find_asset(query: str, assets: list[Asset]) -> Asset | None:
    """Finds an asset also without exchange suffix or quote, so SAP for SAP.DE and BTC for BTC/USDT."""
    wanted = query.upper()
    for asset in assets:
        if asset.symbol.upper() == wanted:
            return asset
    for asset in assets:
        if asset.symbol.upper().replace("/", ".").split(".")[0] == wanted:
            return asset
    for asset in assets:
        if report.command(asset.symbol).removeprefix(CHECK_LINK).upper() == wanted:
            return asset
    return None


def check(query: str, assets: list[Asset], params: dict, database: Path) -> str:
    asset = find_asset(query, assets)
    if asset is None:
        return f"{query} is not in the universe."
    store = Store(database)
    try:
        bars = store.load(asset.symbol)
        fundamentals.update(store, [asset])  # the daily runs do not reach every asset in time
        notes = fundamentals.notes(store)
        comment.refresh(store, {asset.symbol: asset.name}, notes)
    finally:
        store.close()
    note = notes.get(asset.symbol)
    note_lines = [*report.note_lines(note), *([report.NOTE_HINT] if note else [])]
    analysis = scan.analyze(asset.symbol, bars, params) if not bars.empty else None
    if analysis is None:
        return "\n".join([f"{asset.symbol}: no count, too little history or no valid pattern", *note_lines])
    return "\n".join([*report.check_block(analysis, asset.name), *note_lines])


def reply_to(
    update: dict, chat_id: str, answer: Callable[[str], str], live: Callable[[], str] | None = None
) -> str | None:
    """Reply text for an update, or None if it should stay unanswered."""
    message = update.get("message") or {}
    if str(message.get("chat", {}).get("id")) != chat_id:
        return None
    words = message.get("text", "").split()
    head = words[0].split("@")[0] if words else ""
    if len(words) == 2 and head.lower() == "/check":
        return answer(words[1])
    if len(words) == 1 and head.lower().startswith(CHECK_LINK):
        return answer(head[len(CHECK_LINK):])
    if len(words) == 1 and head.lower() == "/live" and live:
        return live()
    return USAGE


def run(answer: Callable[[str], str], live: Callable[[], str]) -> None:
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    offset = None
    while True:
        try:
            updates = notify.updates(offset)
        except (RuntimeError, OSError) as error:
            log.warning("Fetch failed: %s", error)
            time.sleep(RETRY_SECONDS)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            try:
                text = reply_to(update, chat_id, answer, live)
                if text:
                    notify.send(text)
            except Exception:  # a bad request must not end the long-running loop
                log.exception("Update %s not answered", update["update_id"])
