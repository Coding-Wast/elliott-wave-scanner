"""AI texts from another provider over the OpenAI-compatible interface. No call leaves the machine."""

import io
import json
import shutil
import subprocess
import urllib.error
from types import SimpleNamespace

import pytest

from elliott_scanner import comment, llm, market, outlook
from elliott_scanner.store import Store


@pytest.fixture
def openai(monkeypatch):
    """Replaces the network. Returns the list of requests, `answer` sets the reply."""
    for name in ("ELLIOTT_LLM_BASE_URL", "ELLIOTT_LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ELLIOTT_LLM_PROVIDER", "openai")
    monkeypatch.setenv("ELLIOTT_LLM_MODEL", "some-model")
    sent = []

    class Server(list):
        answer = "Quiet trading."

    server = Server()

    def urlopen(request, timeout):
        server.append(request)
        return io.BytesIO(json.dumps({"choices": [{"message": {"content": server.answer}}]}).encode())

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    for module in (comment, market, outlook):
        monkeypatch.setattr(module.shutil, "which", lambda name: pytest.fail("claude must not be used"))
    return server


def test_claude_is_the_default(monkeypatch):
    monkeypatch.delenv("ELLIOTT_LLM_PROVIDER", raising=False)
    assert llm.provider() == "claude"


def test_request_carries_model_prompts_and_key(openai, monkeypatch):
    monkeypatch.setenv("ELLIOTT_LLM_API_KEY", "test-key")
    assert llm.chat("rules", "figures", 5) == "Quiet trading."
    request = openai[0]
    assert request.full_url == "https://api.openai.com/v1/chat/completions"
    assert request.unredirected_hdrs["Authorization"] == "Bearer test-key" and "Authorization" not in request.headers
    assert json.loads(request.data) == {
        "model": "some-model",
        "messages": [{"role": "system", "content": "rules"}, {"role": "user", "content": "figures"}],
    }


def test_local_model_needs_no_key(openai, monkeypatch):
    monkeypatch.setenv("ELLIOTT_LLM_BASE_URL", "http://localhost:11434/v1/")
    assert llm.chat("rules", "figures", 5) == "Quiet trading."
    assert openai[0].full_url == "http://localhost:11434/v1/chat/completions"
    assert not openai[0].unredirected_hdrs.get("Authorization")


def test_key_is_not_sent_unencrypted_to_another_machine(openai, monkeypatch, caplog):
    monkeypatch.setenv("ELLIOTT_LLM_BASE_URL", "http://example.org/v1")
    monkeypatch.setenv("ELLIOTT_LLM_API_KEY", "test-key")
    assert llm.chat("rules", "figures", 5) is None and openai == []
    assert "https" in caplog.text and "test-key" not in caplog.text


@pytest.mark.parametrize("failure", [
    urllib.error.HTTPError("https://x", 401, "no", None, None), urllib.error.URLError("down"), TimeoutError(),
])
def test_failed_call_gives_no_text(openai, monkeypatch, failure):
    def fail(request, timeout):
        raise failure

    monkeypatch.setattr(llm.urllib.request, "urlopen", fail)
    assert llm.chat("rules", "figures", 5) is None


def test_missing_model_and_unknown_provider_send_nothing(openai, monkeypatch, caplog):
    monkeypatch.delenv("ELLIOTT_LLM_MODEL")
    assert llm.chat("rules", "figures", 5) is None
    monkeypatch.setenv("ELLIOTT_LLM_PROVIDER", "somebody")
    assert llm.chat("rules", "figures", 5) is None and openai == []
    assert "ELLIOTT_LLM_MODEL" in caplog.text and "somebody" in caplog.text


def test_comments_and_market_brief_come_from_the_other_provider(openai):
    openai.answer = '```json\n{"A": "Text."}\n```'
    assert comment.write({"A": {"pe": 1}}) == {"A": "Text."}
    openai.answer = "Quiet trading."
    assert market.ask_model({"vix": 18}) == "Quiet trading."


def test_outlook_from_another_provider_has_no_news_search(openai, monkeypatch):
    monkeypatch.setattr(outlook, "facts_text", lambda facts: "VIX 18")
    openai.answer = "The VIX is at 18."
    assert outlook.write(None, outlook.date(2026, 1, 1)) == {"text": "The VIX is at 18.", "news": []}
    assert len(openai) == 1


def test_switched_off_texts_are_no_error(monkeypatch, tmp_path):
    monkeypatch.setenv("ELLIOTT_LLM_PROVIDER", "off")
    monkeypatch.setattr(outlook.market, "latest_close", lambda store: "2026-01-02")
    monkeypatch.setattr(outlook, "collect", lambda *args: None)
    monkeypatch.setattr(outlook, "facts_text", lambda facts: "VIX 18")
    store = Store(tmp_path / "empty.sqlite")
    assert outlook.run_outlook(store, [], {}) is None
    assert store.load_outlook() is None and market.ask_model({"vix": 18}) is None
    store.close()


def test_every_claude_call_leaves_the_users_setup_out(monkeypatch):
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(stdout=json.dumps({"result": '{"A": "Text."}', "usage": {}}))

    monkeypatch.delenv("ELLIOTT_LLM_PROVIDER", raising=False)
    monkeypatch.setattr(shutil, "which", lambda name: "claude")
    monkeypatch.setattr(subprocess, "run", run)
    comment.write({"A": {"pe": 1}})
    market.ask_model({})
    outlook.ask("prompt", "payload")

    assert len(commands) == 3
    for command in commands:  # no settings, hooks, MCP servers or skills of whoever runs it
        assert command[command.index("--setting-sources") + 1] == ""
        assert "--strict-mcp-config" in command and "--disable-slash-commands" in command
