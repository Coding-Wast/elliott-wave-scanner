import pandas as pd
import pytest
from fastapi.testclient import TestClient

from elliott_scanner import access
from elliott_scanner.config import Asset
from elliott_scanner.dashboard import Scanner, create_app
from elliott_scanner.store import Store

PASSWORD = "richtig-langes-passwort"
HOSTED = access.Settings("192.168.1.50", ("127.0.0.1", "localhost", "192.168.1.50"), access.hash_password(PASSWORD))
URL = "http://192.168.1.50"


def test_password_hash_checks_and_salts():
    stored = access.hash_password(PASSWORD)
    assert access.check_password(PASSWORD, stored)
    assert not access.check_password("falsch", stored)
    assert stored != access.hash_password(PASSWORD)  # own salt per hash
    assert not access.check_password(PASSWORD, "broken")
    assert not access.check_password(PASSWORD, "scrypt$zz$zz")


def test_without_settings_everything_stays_local(monkeypatch):
    for name in ("ELLIOTT_HOST", "ELLIOTT_ALLOWED_HOSTS", "ELLIOTT_PASSWORD_HASH"):
        monkeypatch.delenv(name, raising=False)
    settings = access.settings_from_env()
    assert (settings.host, settings.protected, settings.local_only) == ("127.0.0.1", False, True)
    access.check(settings)


def test_network_needs_a_password(monkeypatch):
    monkeypatch.setenv("ELLIOTT_HOST", "192.168.1.50")
    monkeypatch.setenv("ELLIOTT_ALLOWED_HOSTS", "elliott.home.arpa, elliott")
    monkeypatch.delenv("ELLIOTT_PASSWORD_HASH", raising=False)
    settings = access.settings_from_env()
    assert settings.allowed_hosts == ("127.0.0.1", "localhost", "192.168.1.50", "elliott.home.arpa", "elliott")
    with pytest.raises(SystemExit, match="elliott password"):
        access.check(settings)
    monkeypatch.setenv("ELLIOTT_PASSWORD_HASH", "just-a-password")
    with pytest.raises(SystemExit, match="not a hash"):
        access.check(access.settings_from_env())


def test_session_token_expires_and_cannot_be_forged():
    sessions = access.Sessions(b"geheim")
    token = sessions.issue(1000)
    assert sessions.valid(token, 1001)
    assert not sessions.valid(token, 1000 + access.SESSION_SECONDS + 1)
    expires, _, signature = token.partition(".")
    assert not sessions.valid(f"{int(expires) + 999}.{signature}", 1001)
    assert not access.Sessions(b"anderer").valid(token, 1001)
    assert not sessions.valid(None, 1001) and not sessions.valid("unsinn", 1001)


def test_lockout_after_too_many_failures():
    lockout = access.Lockout()
    for _ in range(access.MAX_FAILURES):
        assert not lockout.locked("a", 0)
        lockout.fail("a", 0)
    assert lockout.locked("a", 1) and not lockout.locked("b", 1)
    assert not lockout.locked("a", access.LOCK_SECONDS + 1)


@pytest.fixture
def client(tmp_path):
    database = tmp_path / "market.sqlite"
    store = Store(database)
    days = pd.date_range("2024-01-01", periods=5)
    store.upsert("L", pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0}, index=days))
    store.close()
    scanner = Scanner([Asset("L", "Long asset", "a", "yahoo", "First")], {"version": 3}, database)
    return TestClient(create_app(scanner, [], settings=HOSTED), base_url=URL)


def test_dashboard_asks_for_the_password(client):
    page = client.get("/", follow_redirects=False)
    assert (page.status_code, page.headers["location"]) == (303, "/login")
    assert client.get("/api/status").status_code == 401
    assert client.get("/static/app.js", follow_redirects=False).status_code == 303
    assert "Password" in client.get("/login").text

    wrong = client.post("/login", data={"password": "falsch"}, follow_redirects=False)
    assert wrong.status_code == 401 and "Wrong password" in wrong.text
    right = client.post("/login", data={"password": PASSWORD}, follow_redirects=False)
    assert right.status_code == 303
    cookie = right.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/api/status").json()["login"] is True
    assert "/static/app.js?v=" in client.get("/").text

    client.post("/logout")
    assert client.get("/api/status").status_code == 401


def test_actions_still_need_the_dashboard_header(client):
    client.post("/login", data={"password": PASSWORD})
    assert client.post("/api/refresh").status_code == 403


def test_login_locks_after_failures(client):
    for _ in range(access.MAX_FAILURES):
        client.post("/login", data={"password": "falsch"})
    blocked = client.post("/login", data={"password": PASSWORD}, follow_redirects=False)
    assert blocked.status_code == 429


def test_foreign_host_is_refused_before_the_login(client):
    foreign = TestClient(client.app, base_url="http://boese.example")
    assert foreign.get("/login").status_code == 400


def test_local_dashboard_has_no_login(tmp_path):
    scanner = Scanner([], {"version": 3}, tmp_path / "market.sqlite")
    local = TestClient(create_app(scanner, []), base_url="http://127.0.0.1")
    assert local.get("/api/status").json()["login"] is False
    assert local.get("/login").status_code == 404
