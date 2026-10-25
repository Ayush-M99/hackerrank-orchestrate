"""Plain-text handover records and PDF documents (via pdftotext)."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from ..config import system_for_resource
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


def pdf_text(path: Path) -> str:
    if not shutil.which("pdftotext"):
        return ""
    out = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True)
    return out.stdout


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
