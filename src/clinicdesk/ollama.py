"""Shared loopback Ollama transport for ClinicDesk."""

from __future__ import annotations

import json
import math
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone


LOCAL_CHAT_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_MODEL = "qwen2.5:3b"


def configured_model() -> str | None:
    return os.environ.get("CLINICDESK_LLM_MODEL", "").strip() or None


def request_timeout(default: float) -> float:
    try:
        timeout = float(os.environ.get("CLINICDESK_LLM_TIMEOUT", ""))
    except ValueError:
        return default
    return timeout if math.isfinite(timeout) and timeout > 0 else default


def _log_chat_request(model: str, status: str, started: float) -> None:
    if os.environ.get("CLINICDESK_LOG_OLLAMA") != "1":
        return

    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "event": "ollama_chat",
        "method": "POST",
        "path": "/api/chat",
        "model": model,
        "status": status,
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    }
    try:
        sys.stderr.write(json.dumps(event) + "\n")
        sys.stderr.flush()
    except OSError:
        # A failed log write must not change the dialogue outcome.
        pass


def chat(messages: list[dict], *, timeout: float, schema: dict | None = None,
         temperature: float = 0) -> str:
    model = configured_model() or DEFAULT_MODEL
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": temperature},
    }
    if schema is not None:
        payload["format"] = schema
    request = urllib.request.Request(
        LOCAL_CHAT_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.monotonic()
    status = "failure"
    try:
        with urllib.request.urlopen(request, timeout=request_timeout(timeout)) as response:
            result = json.loads(response.read().decode("utf-8"))
        try:
            content = result["message"]["content"]
        except (KeyError, TypeError) as error:
            raise ValueError("Ollama response is missing message content.") from error
        if not isinstance(content, str):
            raise ValueError("Ollama message content must be text.")
        status = "success"
        return content
    finally:
        _log_chat_request(model, status, started)
