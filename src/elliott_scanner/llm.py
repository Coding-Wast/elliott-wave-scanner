"""Which model writes the AI texts. Settings in .env:

ELLIOTT_LLM_PROVIDER: claude (default, the `claude` command line), openai (any OpenAI-compatible service) or off.
ELLIOTT_LLM_MODEL: model name, required for openai. ELLIOTT_LLM_BASE_URL and ELLIOTT_LLM_API_KEY: only for openai.

The calls through `claude -p` stay where the texts are made (comment.py, market.py, outlook.py).
"""

import http.client
import json
import logging
import os
import urllib.request
from urllib.parse import urlsplit

PROVIDERS = ("claude", "openai", "off")
BASE_URL = "https://api.openai.com/v1"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")

log = logging.getLogger(__name__)


def setting(name: str) -> str:
    return os.environ.get(name, "").strip()


def provider() -> str:
    """An unknown name counts as off, so that no data goes to a service the user did not choose."""
    name = setting("ELLIOTT_LLM_PROVIDER").lower() or "claude"
    if name not in PROVIDERS:
        log.warning("AI texts off: ELLIOTT_LLM_PROVIDER=%s is none of %s", name, ", ".join(PROVIDERS))
        return "off"
    return name


def model(default: str) -> str:
    return setting("ELLIOTT_LLM_MODEL") or default


def chat(system: str, payload: str, timeout: int) -> str | None:
    """One call to the OpenAI-compatible interface, without tools. None if off or if it fails."""
    if provider() != "openai":
        return None
    name, key = setting("ELLIOTT_LLM_MODEL"), setting("ELLIOTT_LLM_API_KEY")
    url = f"{(setting('ELLIOTT_LLM_BASE_URL') or BASE_URL).rstrip('/')}/chat/completions"
    if not name:
        log.warning("AI text not created: ELLIOTT_LLM_MODEL is missing in .env")
        return None
    body = {"model": name, "messages": [{"role": "system", "content": system}, {"role": "user", "content": payload}]}
    try:
        parts = urlsplit(url)
        if key and parts.scheme != "https" and parts.hostname not in LOCAL_HOSTS:
            log.warning("AI text not created: an API key is only sent over https or to this computer")
            return None
        request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        if key:
            request.add_unredirected_header("Authorization", f"Bearer {key}")  # a redirect must not carry the key on
        with urllib.request.urlopen(request, timeout=timeout) as response:
            answer = json.load(response)
        log.info("AI text: tokens %s", answer.get("usage"))
        text = answer["choices"][0]["message"]["content"]
        return text if isinstance(text, str) else None
    except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
        log.warning("AI text not created: %s", error)
        return None
