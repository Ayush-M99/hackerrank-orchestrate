"""LLM second opinion on request intent, batched (one call per BATCH unique texts)."""
from __future__ import annotations

import hashlib
from pathlib import Path

from .llm import INTENT_MODELS, LLMUnavailable, NvidiaClient, parse_json

PROMPT = (Path(__file__).resolve().parents[1] / "prompts" / "intent.md").read_text(encoding="utf-8")
BATCH = 15


def text_key(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:16]


def classify_texts(texts: list[str], client: NvidiaClient, models=INTENT_MODELS) -> dict[str, dict]:
    """Return text_key -> {label, reason, model}; texts the model did not answer are omitted."""
    unique = sorted({t.strip() for t in texts}, key=text_key)
    out: dict[str, dict] = {}
    for i in range(0, len(unique), BATCH):
        chunk = unique[i:i + BATCH]
        body = "\n\n".join(f"[{n + 1}] {t}" for n, t in enumerate(chunk))
        messages = [{"role": "system", "content": PROMPT}, {"role": "user", "content": body}]
        try:
            resp = client.chat(models, messages, max_tokens=4096)
        except LLMUnavailable:
            continue
        data = parse_json(resp["message"].get("content", "")) or {}
        items = data.get("results", []) if isinstance(data, dict) else []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            try:
                n = int(item["id"]) - 1
            except (KeyError, TypeError, ValueError):
                continue
            label = str(item.get("label", "")).upper()
            if 0 <= n < len(chunk) and label in ("DELETION", "NON_DELETION"):
                out[text_key(chunk[n])] = {"label": label, "reason": str(item.get("reason", ""))[:120],
                                           "model": resp["model"]}
    return out
