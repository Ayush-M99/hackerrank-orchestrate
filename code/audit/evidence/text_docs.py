"""Plain-text handover records and PDF documents (via pdftotext)."""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

from ..config import CACHE_DIR, system_for_resource
from ..loaders import RESOURCE_TOKEN_RE
from ..model import EMAIL_RE, USER_RE, Identifiers
from .records import build_observation

HANDOVER_RE = re.compile(
    r"^\s*-\s*(\S+)\s*\|\s*(\S+)\s*\|\s*(\S+)\s*\|\s*([A-Z_]+)\s*\|\s*([A-Z_]+)\s*\|\s*(.*?)\s*$")


def parse_text(path: Path, evidence_id: str, available_at: str) -> list:
    obs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = HANDOVER_RE.match(line)
        if not m:
            continue
        ts, system, rid, category, result, ident = m.groups()
        record = {"resource_id": rid, "system": system, "record_type": category, "result": result,
                  "subject_reference": ident}
        o = build_observation(evidence_id=evidence_id, available_at=available_at, observed_at=ts,
                              record=record, source_kind="ledger", collection="handover")
        if o:
            obs.append(o)
    return obs


PDF_CACHE = CACHE_DIR / "pdf"
PDF_STATS = {"documents": 0, "cache_hits": 0, "pdftotext": 0, "pypdf": 0, "unreadable": []}


def _extract(path: Path) -> tuple[str, str]:
    if shutil.which("pdftotext"):
        out = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True)
        if out.stdout.strip():
            return out.stdout, "pdftotext"
    try:
        from pypdf import PdfReader  # pure-Python fallback when Poppler is not installed
        text = "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
        if text.strip():
            return text, "pypdf"
    except ImportError:
        pass
    return "", ""


def pdf_text(path: Path) -> str:
    """Text of a PDF: cached by content hash, else pdftotext, else pypdf. An unreadable PDF is
    recorded in PDF_STATS (and reported by main.py) instead of failing silently."""
    PDF_STATS["documents"] += 1
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    cp = PDF_CACHE / f"{path.stem}.{digest}.txt"
    if cp.exists():
        PDF_STATS["cache_hits"] += 1
        return cp.read_text(encoding="utf-8")
    text, engine = _extract(path)
    if not text:
        PDF_STATS["unreadable"].append(path.name)
        return ""
    PDF_STATS[engine] += 1
    PDF_CACHE.mkdir(parents=True, exist_ok=True)
    cp.write_text(text, encoding="utf-8")
    return text


RETAIN_RE = re.compile(r"retain(?:ed)?\s+until\s+(\d{1,2}\s+\w{3}\s+\d{4})", re.I)


def parse_pdf(path: Path, evidence_id: str, available_at: str, aliases: dict | None = None) -> list:
    """PDFs are business documents. Each resource id mentioned becomes an observation
    carrying the document's identifiers. Order numbers without a catalogued resource id
    are not turned into resources."""
    text = pdf_text(path)
    if not text:
        return []
    doc_ids = Identifiers()
    doc_ids.absorb_text(text)
    obs = []
    mentioned = set(RESOURCE_TOKEN_RE.findall(text))
    for alias, rid in (aliases or {}).items():
        # only distinctive catalog names (statement numbers, file names), never bare user refs
        if USER_RE.fullmatch(alias) or EMAIL_RE.fullmatch(alias):
            continue
        if re.search(r"(?<![\w-])" + re.escape(alias) + r"(?![\w-])", text):
            mentioned.add(rid)
    for rid in sorted(mentioned):
        record = {"resource_id": rid, "document_text": text}
        o = build_observation(evidence_id=evidence_id, available_at=available_at, observed_at=available_at,
                              record=record, source_kind="document", system_id=system_for_resource(rid),
                              exists=True)
        if o:
            retain = RETAIN_RE.search(text)
            if retain:
                o.fields["retain_until"] = retain.group(1)
            obs.append(o)
    return obs
