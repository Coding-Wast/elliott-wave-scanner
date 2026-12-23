"""Access to the dashboard: localhost only, or in the home network with a password.

Without entries in .env the dashboard binds to 127.0.0.1 and asks for no password. Binding it to a network address
(ELLIOTT_HOST) requires a password, otherwise it does not start. Only a scrypt hash is stored, created with
`elliott password`.

After signing in a signed cookie is valid for 30 days. Its key is created anew at every start, so a restart signs out
all devices. After five failed attempts sign-in from that address is locked for 15 minutes.
"""

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass, field

LOOPBACK = ("127.0.0.1", "localhost", "::1")
COOKIE = "elliott_session"
SESSION_SECONDS = 30 * 24 * 3600
MAX_FAILURES = 5
LOCK_SECONDS = 15 * 60
MIN_LENGTH = 12
SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, **SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        kind, salt, digest = stored.split("$")
        expected = bytes.fromhex(digest)
        candidate = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), **SCRYPT)
    except ValueError:
        return False
    return kind == "scrypt" and hmac.compare_digest(candidate, expected)


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost")
    password_hash: str | None = None

    @property
    def protected(self) -> bool:
        return self.password_hash is not None

    @property
    def local_only(self) -> bool:
        return self.host in LOOPBACK


def settings_from_env() -> Settings:
    """ELLIOTT_HOST: address the dashboard binds to. ELLIOTT_ALLOWED_HOSTS: further names, for example a local DNS name."""
    host = os.environ.get("ELLIOTT_HOST", "").strip() or "127.0.0.1"
    extra = [name.strip() for name in os.environ.get("ELLIOTT_ALLOWED_HOSTS", "").split(",") if name.strip()]
    allowed = tuple(dict.fromkeys(["127.0.0.1", "localhost", host, *extra]))
    password = os.environ.get("ELLIOTT_PASSWORD_HASH", "").strip() or None
    return Settings(host, allowed, password)


def check(settings: Settings) -> None:
    """Never on the network without a password. An unreadable hash would mean a dashboard nobody can get into."""
    if not settings.local_only and not settings.protected:
        raise SystemExit(
            f"ELLIOTT_HOST={settings.host} exposes the dashboard to the network. First set a password with 'elliott password' "
            "and put ELLIOTT_PASSWORD_HASH into .env."
        )
    if settings.protected and not settings.password_hash.startswith("scrypt$"):
        raise SystemExit("ELLIOTT_PASSWORD_HASH is not a hash from 'elliott password'.")


class Sessions:
    """Signed expiry time instead of stored sessions: nothing that could be read or would need backing up."""

    def __init__(self, secret: bytes | None = None):
        self.secret = secret or secrets.token_bytes(32)

    def sign(self, expires: int) -> str:
        return hmac.new(self.secret, str(expires).encode(), hashlib.sha256).hexdigest()

    def issue(self, now: float) -> str:
        expires = int(now) + SESSION_SECONDS
        return f"{expires}.{self.sign(expires)}"

    def valid(self, token: str | None, now: float) -> bool:
        expires, _, signature = (token or "").partition(".")
        if not expires.isdigit() or int(expires) <= now:
            return False
        return hmac.compare_digest(signature, self.sign(int(expires)))


@dataclass
class Lockout:
    """Failed attempts per address. After MAX_FAILURES sign-in is locked for LOCK_SECONDS."""

    failures: dict[str, int] = field(default_factory=dict)
    until: dict[str, float] = field(default_factory=dict)

    def locked(self, client: str, now: float) -> bool:
        return self.until.get(client, 0) > now

    def fail(self, client: str, now: float) -> None:
        self.failures[client] = self.failures.get(client, 0) + 1
        if self.failures[client] >= MAX_FAILURES:
            self.until[client] = now + LOCK_SECONDS
            self.failures[client] = 0

    def reset(self, client: str) -> None:
        self.failures.pop(client, None)
        self.until.pop(client, None)
