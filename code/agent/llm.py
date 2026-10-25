"""OpenAI-compatible chat client for NVIDIA build hosted models.

- No key handling in code paths that print: the key comes from the environment (`NVIDIA_API_KEY`)
  or is injected by an egress proxy; it is never logged, cached or written anywhere.
- Every response is cached on disk by a hash of (model, messages, tools, params), so a rerun with a
  warm cache makes zero network calls and is bit-identical. The cache is committed with the code.
- A ledger counts calls, cache hits, tokens and latency per model for usage_report.md.
"""
from __future__ import annotations

import hashlib
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

from audit.config import CACHE_DIR

BASE_URL = os.environ.get("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
LLM_CACHE = CACHE_DIR / "llm"
RETRY_STATUS = {429, 500, 502, 503, 504}

AGENT_MODELS = ["nvidia/nemotron-3-ultra-550b-a55b", "openai/gpt-oss-20b"]
INTENT_MODELS = ["nvidia/nemotron-3.5-lightning-30b-a3b", "openai/gpt-oss-20b"]
VISION_MODELS = ["nvidia/nemotron-3.5-super-vl-120b-a12b"]

# Per-model request parameters: the Nemotron hybrids think by default; for short structured answers
# thinking is switched off (0.3 s instead of ~30 s per call, same labels).
FAST_PARAMS = {
    "nvidia/nemotron-3.5-lightning-30b-a3b": {"chat_template_kwargs": {"enable_thinking": False}},
    "nvidia/nemotron-3-ultra-550b-a55b": {"chat_template_kwargs": {"enable_thinking": False}},
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {"chat_template_kwargs": {"enable_thinking": False}},
    "openai/gpt-oss-20b": {"reasoning_effort": "low"},
}


class LLMUnavailable(RuntimeError):
    pass


class Ledger:
    def __init__(self):
        self._lock = threading.Lock()
        self.models: dict[str, dict] = defaultdict(lambda: {"calls": 0, "cache_hits": 0, "errors": 0,
                                                            "input_tokens": 0, "output_tokens": 0,
                                                            "seconds": 0.0})

    def add(self, model: str, usage: dict, seconds: float, cached: bool) -> None:
        with self._lock:
            m = self.models[model]
            m["cache_hits" if cached else "calls"] += 1
            m["input_tokens"] += int(usage.get("prompt_tokens") or 0)
            m["output_tokens"] += int(usage.get("completion_tokens") or 0)
            m["seconds"] += 0.0 if cached else seconds

    def error(self, model: str) -> None:
        with self._lock:
            self.models[model]["errors"] += 1

    def as_dict(self) -> dict:
        out = {k: {**v, "seconds": round(v["seconds"], 1)} for k, v in sorted(self.models.items())}
        tot = {k: sum(v[k] for v in out.values()) for k in ("calls", "cache_hits", "errors",
                                                            "input_tokens", "output_tokens")}
        return {"per_model": out, "total": tot}


LEDGER = Ledger()


def _ssl_context():
    bundle = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
    if not bundle and Path("/root/.ccr/ca-bundle.crt").exists():
        bundle = "/root/.ccr/ca-bundle.crt"
    return ssl.create_default_context(cafile=bundle) if bundle else ssl.create_default_context()


AUTH_STATUS = {401, 403}
MAX_BACKOFF = 60.0


class NvidiaClient:
    """`budget_s` caps the wall-clock spent on network calls for a whole run; once it is spent, or
    the API rejects the credentials, or the network keeps failing, the client switches to cache-only
    mode and every remaining case keeps its rules answer."""

    def __init__(self, offline: bool = False, timeout: float = 120.0, retries: int = 6,
                 budget_s: float | None = None):
        self.offline = offline  # cache only: never touch the network
        self.timeout = timeout
        self.retries = retries
        self.deadline = time.monotonic() + budget_s if budget_s else None
        self.trip_reason = ""
        self._net_failures = 0
        self._lock = threading.Lock()
        self._ctx = _ssl_context()

    def _trip(self, reason: str) -> None:
        with self._lock:
            if not self.offline:
                self.offline, self.trip_reason = True, reason

    def _budget_left(self) -> bool:
        if self.deadline is not None and time.monotonic() > self.deadline:
            self._trip("time budget spent")
        return not self.offline

    def chat(self, models: list[str] | str, messages: list[dict], tools: list | None = None,
             tool_choice=None, max_tokens: int = 2048, fast: bool = True, **params) -> dict:
        """Return {"model", "message", "usage", "cached"}; tries each model in turn."""
        last = None
        for model in ([models] if isinstance(models, str) else models):
            try:
                extra = {**(FAST_PARAMS.get(model, {}) if fast else {}), **params}
                return self._chat_one(model, messages, tools, tool_choice, max_tokens, extra)
            except LLMUnavailable as exc:
                LEDGER.error(model)
                last = exc
        raise LLMUnavailable(str(last))

    def _chat_one(self, model, messages, tools, tool_choice, max_tokens, params) -> dict:
        body = {"model": model, "messages": messages, "temperature": 0, "top_p": 1,
                "max_tokens": max_tokens, **params}
        if tools:
            body["tools"] = tools
        if tool_choice:
            body["tool_choice"] = tool_choice
        key = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        path = LLM_CACHE / f"{key[:2]}" / f"{key}.json"
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                LEDGER.add(model, data.get("usage", {}), 0.0, cached=True)
                return {**data, "cached": True}
            except (OSError, ValueError):
                pass  # damaged cache entry (e.g. interrupted write): treat as a miss
        if not self._budget_left():
            raise LLMUnavailable(f"{model}: not cached and offline ({self.trip_reason or 'offline mode'})")
        start = time.perf_counter()
        resp = self._post(body)
        seconds = time.perf_counter() - start
        choice = (resp.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        data = {"model": model, "message": {k: msg.get(k) for k in ("content", "tool_calls", "reasoning_content")
                                            if msg.get(k)},
                "finish_reason": choice.get("finish_reason"), "usage": resp.get("usage") or {}}
        LEDGER.add(model, data["usage"], seconds, cached=False)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)  # atomic: an interrupted run never leaves a half-written answer
        return {**data, "cached": False}

    def _post(self, body: dict) -> dict:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        key = os.environ.get("NVIDIA_API_KEY")
        if key:
            headers["Authorization"] = "Bearer " + key
        payload = json.dumps(body).encode()
        delay = 2.0
        for attempt in range(self.retries + 1):
            if not self._budget_left():
                raise LLMUnavailable(f"{body['model']}: {self.trip_reason}")
            req = urllib.request.Request(f"{BASE_URL}/chat/completions", data=payload, headers=headers)
            wait = delay
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx) as r:
                    data = json.loads(r.read().decode("utf-8"))
                self._net_failures = 0
                if not isinstance(data, dict):
                    raise ValueError("non-object response")
                return data
            except urllib.error.HTTPError as exc:
                if exc.code in AUTH_STATUS:
                    self._trip(f"HTTP {exc.code}: API key missing or rejected")
                    raise LLMUnavailable(f"{body['model']}: HTTP {exc.code}") from None
                if exc.code not in RETRY_STATUS or attempt == self.retries:
                    raise LLMUnavailable(f"{body['model']}: HTTP {exc.code}") from None
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                if retry_after and retry_after.strip().isdigit():
                    wait = max(wait, float(retry_after))  # rate limiter told us how long to wait
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                self._net_failures += 1
                if self._net_failures >= 3 * (self.retries + 1):
                    self._trip("network unreachable")
                if attempt == self.retries:
                    raise LLMUnavailable(f"{body['model']}: {type(exc).__name__}") from None
            except ValueError:  # malformed body from a proxy or overloaded gateway
                if attempt == self.retries:
                    raise LLMUnavailable(f"{body['model']}: malformed response") from None
            time.sleep(min(wait, MAX_BACKOFF))
            delay = min(delay * 2, MAX_BACKOFF)
        raise LLMUnavailable(body["model"])


def api_reachable(timeout: float = 8.0) -> bool:
    """Cheap probe so an offline run uses the cache only instead of retrying every call."""
    headers = {"Accept": "application/json"}
    if os.environ.get("NVIDIA_API_KEY"):
        headers["Authorization"] = "Bearer " + os.environ["NVIDIA_API_KEY"]
    try:
        req = urllib.request.Request(f"{BASE_URL}/models", headers=headers)
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as r:
            return r.status == 200
    except Exception:
        return False


def parse_json(text: str):
    """Extract the first JSON object/array from a model reply (tolerates code fences / prose)."""
    if not text:
        return None
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("\n") + 1:] if "\n" in text else text
    for opener, closer in (("{", "}"), ("[", "]")):
        i, j = text.find(opener), text.rfind(closer)
        if i != -1 and j > i:
            try:
                return json.loads(text[i:j + 1])
            except json.JSONDecodeError:
                continue
    return None
