"""Sending through the Telegram Bot API."""

import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid

API_URL = "https://api.telegram.org/bot{token}/{method}"
MESSAGE_LIMIT = 4000  # Telegram allows 4096 characters
POLL_SECONDS = 50
ALERT_LIMIT = 500

log = logging.getLogger(__name__)


def split_message(text: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    """Splits at line breaks so that one entry is not torn across two messages."""
    parts: list[str] = []
    current = ""
    for block in text.split("\n"):
        candidate = f"{current}\n{block}" if current else block
        if len(candidate) > limit and current:
            parts.append(current)
            current = block
        else:
            current = candidate
    return [*parts, current] if current else parts


def multipart(fields: dict, photo: bytes) -> tuple[bytes, dict]:
    """Builds the upload by hand so that sending needs no further dependency."""
    boundary = uuid.uuid4().hex
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        for name, value in fields.items()
    ]
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="chart.png"\r\n'
        f"Content-Type: image/png\r\n\r\n".encode() + photo + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={boundary}"}


def call(method: str, fields: dict, timeout: int = 30, photo: bytes | None = None) -> dict:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is missing in .env")
    data, headers = multipart(fields, photo) if photo else (urllib.parse.urlencode(fields).encode(), {})
    request = urllib.request.Request(API_URL.format(token=token, method=method), data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            answer = json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"Telegram replied with status {error.code}") from None  # the URL contains the token
    except urllib.error.URLError as error:
        raise RuntimeError(f"Telegram not reachable: {error.reason}") from None
    if not answer.get("ok"):
        raise RuntimeError(f"Telegram rejected the request: {answer.get('description')}")
    return answer


def configured() -> bool:
    """False if Telegram is not set up at all. Half a setup counts as set up, so that it fails with a clear message."""
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TELEGRAM_CHAT_ID"))


def send(text: str) -> None:
    if not configured():
        print(f"Telegram is not set up, message not sent:\n{text}")
        return
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not chat_id:
        raise RuntimeError("TELEGRAM_CHAT_ID is missing in .env, 'elliott chat-id' shows it")
    for part in split_message(text):
        call("sendMessage", {"chat_id": chat_id, "text": part})


def alert(text: str) -> None:
    """Reports an error. If that fails too, it must not hide the original error."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    safe = text.replace(token, "***") if token else text
    try:
        send(f"Error in the Elliott Wave Scanner\n{safe[:ALERT_LIMIT]}")
    except Exception as error:
        log.error("Error message not sent: %s", error)


def send_photo(photo: bytes, caption: str) -> None:
    if not configured():
        return
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not chat_id:
        raise RuntimeError("TELEGRAM_CHAT_ID is missing in .env, 'elliott chat-id' shows it")
    call("sendPhoto", {"chat_id": chat_id, "caption": caption}, timeout=60, photo=photo)


def updates(offset: int | None) -> list[dict]:
    """Waits for new messages by long polling. The offset confirms all older ones."""
    fields = {"timeout": POLL_SECONDS, **({"offset": offset} if offset else {})}
    return call("getUpdates", fields, timeout=POLL_SECONDS + 10)["result"]


def chat_ids() -> dict[int, str]:
    """Chats that wrote to the bot recently, as ID and name."""
    updates = call("getUpdates", {})["result"]
    chats = [update["message"]["chat"] for update in updates if "message" in update]
    return {chat["id"]: chat.get("first_name") or chat.get("title", "") for chat in chats}
