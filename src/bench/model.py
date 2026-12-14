"""The model under test: its models.json entry resolved to an endpoint and key, paced chat calls, and the JSON object
read from a reply."""

import json
import re
import threading
import time
import urllib.request

from bench.provenance import REPO

MODELS = REPO / "models.json"


class Pacer:
    def __init__(self, per_minute):
        self.interval = 60.0 / per_minute
        self.lock = threading.Lock()
        self.next = 0.0

    def wait(self):
        with self.lock:
            now = time.monotonic()
            start = max(now, self.next)
            self.next = start + self.interval
        time.sleep(max(0.0, start - now))


def resolve_model(model_id, temperature, reasoning_effort=None):
    """A models.json entry with the endpoint and key the agent's provider registry gives it, and the
    request settings sent with every call. The key itself is returned apart, never recorded."""
    from shared import config

    entries = {entry["id"]: entry for entry in json.loads(MODELS.read_text())["models"]}
    if model_id not in entries:
        raise SystemExit(f"no model {model_id!r} in {MODELS.relative_to(REPO)}; one of {sorted(entries)}")
    entry = entries[model_id]
    base = config.upstream(entry)
    if not base or entry.get("provider") == "galaxy":
        raise SystemExit(f"{model_id} has no OpenAI-compatible endpoint the benchmark can call directly")
    provider = config._providers().get(entry.get("provider")) or {}
    key = config._api_key(entry)
    if not key:
        raise SystemExit(f"set {provider.get('auth_env') or 'the key'} for {model_id}")
    request = {"response_format": {"type": "json_object"}, **entry.get("request", {})}
    if temperature is not None:
        request["temperature"] = temperature
    if reasoning_effort is not None:
        request["reasoning_effort"] = reasoning_effort
    settings = {
        "id": model_id,
        "provider": entry.get("provider"),
        "model": entry["model"],
        "endpoint": base.rstrip("/") + "/chat/completions",
        "key_env": provider.get("auth_env"),
        "request": request,
        "request_source": entry.get("request_source"),
    }
    return settings, key


def chat(settings, key, messages, pacer, attempts=4):
    body = json.dumps({"model": settings["model"], "messages": messages, **settings["request"]}).encode()
    for attempt in range(attempts):
        pacer.wait()
        request = urllib.request.Request(
            settings["endpoint"],
            data=body,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                reply = json.load(response)
            served = {key: reply[key] for key in ("model", "system_fingerprint") if reply.get(key)}
            content = reply["choices"][0]["message"]["content"] or ""
            return content, reply.get("usage", {}), time.monotonic() - started, served
        except Exception:
            if attempt == attempts - 1:
                raise
            time.sleep(5 * (attempt + 1))


def parse_answer(text):
    match = re.search(r"\{.*\}", text, re.S)
    answer = None
    try:
        answer = json.loads(match.group(0) if match else text)
    except json.JSONDecodeError:
        pass
    return answer if isinstance(answer, dict) else None
