"""Second reader for screenshots: a vision-language model transcribes each console screen and the
result is compared with the local OCR layout reader's observations (agreement report only)."""
from __future__ import annotations

import base64
import re
from pathlib import Path

from .llm import VISION_MODELS, LLMUnavailable, NvidiaClient, parse_json

PROMPT = (Path(__file__).resolve().parents[1] / "prompts" / "vision.md").read_text(encoding="utf-8")
RID = re.compile(r"^[a-z]+(?:_[a-z]+)*_\d+$")


def read_screen(path: Path, client: NvidiaClient, models=VISION_MODELS) -> dict | None:
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    b64 = base64.b64encode(path.read_bytes()).decode()
    messages = [{"role": "user", "content": [
        {"type": "text", "text": PROMPT},
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}]}]
    try:
        resp = client.chat(models, messages, max_tokens=4096)
    except LLMUnavailable:
        return None
    data = parse_json(resp["message"].get("content", ""))
    return data if isinstance(data, dict) else None


def vlm_facts(data: dict) -> tuple[set, set]:
    rids, emails = set(), set()
    for rec in data.get("records", []) if isinstance(data.get("records"), list) else []:
        rid = str(rec.get("resource_id", "")).strip().lower()
        if RID.match(rid):
            rids.add(rid)
        emails |= {str(e).strip().lower() for e in rec.get("emails") or [] if "@" in str(e)}
    return rids, emails
