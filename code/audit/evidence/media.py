"""Screenshot evidence, read with a local OCR model (RapidOCR, ONNX, CPU).

Console screenshots share a layout: a page header naming the subject, a main table
(one record per row) and a detail panel on the right for the selected record. The OCR
boxes are regrouped by geometry into header / rows / panel, and each resource id is
paired with the identifiers and state words that sit on the same row or panel.
Raw OCR output is cached per image hash so reruns are fast and bit-identical.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from ..config import CACHE_DIR, system_for_resource
from ..model import EMAIL_RE, USER_RE, Identifiers
from .records import build_observation

OCR_CACHE = CACHE_DIR / "ocr"
PANEL_X = 1400       # detail panel starts right of this x (px)
HEADER_Y = 200       # page header / title band
ROW_TOLERANCE = 12   # px: boxes within this vertical distance form one row

RESOURCE_OCR_RE = re.compile(
    r"(?<![A-Za-z_])(account|search|analytics|support|export|data_flow|backup|audit_record|tombstone|legal_hold|"
    r"marketing|object)_([0-9oOIl]+)(?![0-9A-Za-z])(?!-\d)")
CATALOG_LINK_WINDOW_MIN = 15  # catalog registers a captured screen's subject shortly after capture
ENABLED_WORDS = ("continuous", "healthy", "running", "enabled", "streaming")
DISABLED_WORDS = ("paused", "disabled", "stopped", "inactive")
RESTORE_BLOCKED_WORDS = ("restore blocked", "blocked", "legal lock", "restore disabled")
ABSENT_WORDS = ("not found", "deleted", "no results", "0 hits", "purged")

_engine = None
OCR_STATS = {"images": 0, "ocr_model_runs": 0, "cache_hits": 0, "boxes": 0, "seconds": 0.0, "unreadable": []}


def _ocr_engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR  # optional dependency
        _engine = RapidOCR()
    return _engine


def ocr_boxes(path: Path) -> list[dict]:
    import time
    OCR_STATS["images"] += 1
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    cp = OCR_CACHE / f"{path.stem}.{digest}.json"
    if cp.exists():
        OCR_STATS["cache_hits"] += 1
        boxes = json.loads(cp.read_text(encoding="utf-8"))
        OCR_STATS["boxes"] += len(boxes)
        return boxes
    start = time.perf_counter()
    result, _ = _ocr_engine()(str(path))
    OCR_STATS["ocr_model_runs"] += 1
    OCR_STATS["seconds"] += time.perf_counter() - start
    boxes = [{"x": int(b[0][0]), "y": int(b[0][1]), "text": t, "conf": round(float(c), 3)}
             for b, t, c in (result or [])]
    boxes.sort(key=lambda b: (b["y"], b["x"]))
    OCR_STATS["boxes"] += len(boxes)
    OCR_CACHE.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(boxes, ensure_ascii=False, indent=1), encoding="utf-8")
    return boxes


def normalize_resources(text: str, aliases: dict) -> list[str]:
    found = []
    for kind, digits in RESOURCE_OCR_RE.findall(text):
        digits = digits.translate(str.maketrans("oOIl", "0011"))
        found.append(f"{kind}_{digits}")
    for alias, rid in aliases.items():
        if not USER_RE.fullmatch(alias) and not EMAIL_RE.fullmatch(alias) and alias in text:
            found.append(rid)
    return list(dict.fromkeys(found))


def _rows(boxes: list[dict]) -> list[list[dict]]:
    rows, current, anchor = [], [], None
    for b in boxes:
        if anchor is None or abs(b["y"] - anchor) <= ROW_TOLERANCE:
            current.append(b)
            anchor = b["y"] if anchor is None else anchor
        else:
            rows.append(sorted(current, key=lambda x: x["x"]))
            current, anchor = [b], b["y"]
    if current:
        rows.append(sorted(current, key=lambda x: x["x"]))
    return rows


def identifiers_in(text: str) -> Identifiers:
    """OCR glues tokens with '·' or '-'; drop resource/user tokens before reading emails."""
    ids = Identifiers()
    ids.user_refs |= set(USER_RE.findall(text))
    cleaned = RESOURCE_OCR_RE.sub(" ", USER_RE.sub(" ", text.replace("·", " ")))
    ids.absorb_text(cleaned)
    ids.emails = {e.lstrip("-._+") for e in ids.emails}
    return ids


NEGATION_RE = re.compile(r"\b(?:not|no|never|isn't|is not|wasn't|cannot|can't|un)[\s-]*$")


def _says(text: str, words) -> bool | None:
    """True if a state word appears affirmatively, False if only negated ("not blocked"), None if absent."""
    seen = None
    for w in words:
        for m in re.finditer(re.escape(w), text):
            negated = bool(NEGATION_RE.search(text[max(0, m.start() - 12):m.start()]))
            if not negated:
                return True
            seen = False
    return seen


def _state(text: str) -> dict:
    t = text.lower()
    state = {}
    absent = _says(t, ABSENT_WORDS)
    if absent is True:
        state["exists"] = False
    disabled, enabled = _says(t, DISABLED_WORDS), _says(t, ENABLED_WORDS)
    if disabled is True or enabled is False:
        state["enabled"] = False
    elif enabled is True or disabled is False:
        state["enabled"] = True
    blocked = _says(t, RESTORE_BLOCKED_WORDS)
    if blocked is True:
        state["restore_allowed"] = False
    elif blocked is False:
        state["restore_allowed"] = True  # "not blocked": restorable
    return state


def screen_records(boxes: list[dict], aliases: dict) -> list[dict]:
    """Group OCR boxes into per-resource records: {resource_id, text, scope}."""
    main = [b for b in boxes if b["x"] < PANEL_X]
    panel = [b for b in boxes if b["x"] >= PANEL_X]
    header_text = " ".join(b["text"] for b in main if b["y"] < HEADER_Y)
    records: dict[str, dict] = {}

    def add(rid, text, scope):
        rec = records.setdefault(rid, {"resource_id": rid, "text": "", "scope": scope})
        rec["text"] = (rec["text"] + " " + text).strip()

    for row in _rows([b for b in main if b["y"] >= HEADER_Y]):
        text = " ".join(b["text"] for b in row)
        for rid in normalize_resources(text, aliases):
            add(rid, text, "row")
    panel_text = " ".join(b["text"] for b in panel if not b["text"].lower().startswith("activity"))
    panel_ids = normalize_resources(" ".join(b["text"] for b in panel[:3]), aliases)
    if panel_ids:
        add(panel_ids[0], panel_text, "panel")
    header_ids = normalize_resources(header_text, aliases)
    if len(header_ids) == 1:
        # Detail page about one record: everything on the page describes it.
        body = " ".join(b["text"] for b in boxes if not b["text"].lower().startswith("activity"))
        add(header_ids[0], header_text + " " + body, "page")
    return [dict(r, header=header_text) for r in records.values()]


def parse_image(path: Path, evidence_id: str, available_at: str, aliases: dict | None = None,
                catalog_links: list | None = None) -> list:
    try:
        boxes = ocr_boxes(path)
    except ImportError:
        OCR_STATS["unreadable"].append(path.name)  # no OCR engine and no cache: reported by main.py
        return []
    if not boxes:
        OCR_STATS["unreadable"].append(path.name)
    records = screen_records(boxes, aliases or {})
    if not records and catalog_links:
        # No resource id printed (e.g. reference registries): use the catalog entry
        # recorded for this capture.
        from datetime import datetime, timedelta
        t0 = datetime.fromisoformat(available_at.replace("Z", "+00:00"))
        for a in catalog_links:
            t = datetime.fromisoformat(a.event_time.replace("Z", "+00:00"))
            if t0 <= t <= t0 + timedelta(minutes=CATALOG_LINK_WINDOW_MIN):
                text = " ".join(b["text"] for b in boxes)
                records.append({"resource_id": a.resource_id, "text": text, "scope": "catalog",
                                "header": "", "catalog": a})
    obs = []
    for rec in records:
        ids = identifiers_in(rec["text"])
        header_ids = identifiers_in(rec["header"])
        record = {"resource_id": rec["resource_id"], "screen_text": rec["text"][:2000]}
        o = build_observation(evidence_id=evidence_id, available_at=available_at, observed_at=available_at,
                              record=record, source_kind="image",
                              system_id=system_for_resource(rec["resource_id"]), collection=rec["scope"],
                              exists=True)
        if o is None:
            continue
        o.contained = ids
        if not (ids.emails or ids.user_refs):
            o.lookup.update(header_ids)  # screen filtered to one subject: rows belong to it
        if rec.get("catalog") is not None:
            o.lookup.update(rec["catalog"].mentioned)
        o.has_pii = bool(ids.emails or ids.phones)
        for key, value in _state(rec["text"]).items():
            setattr(o, key, value)
        obs.append(o)
    return obs
