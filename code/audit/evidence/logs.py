"""Log evidence in six syntaxes, normalized to {ts, service, trace, event, kv}.

Lookup lines (`*_started`) carry the key that was searched (email, hash,
user ref); result lines (`*_completed`) carry the resource and its state.
Both share a trace id, so observations are built per (trace, resource).
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from .records import build_observation, to_bool

TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)\s+(.*)$")
KV_RE = re.compile(r'([A-Za-z_][\w.]*)=("(?:[^"\\]|\\.)*"|\S+)')
SYSLOG_RE = re.compile(r"^<\d+>\d+\s+(\S+)\s+(\S+)\s+(\S+)\s+\S+\s+\S+\s+(.*)$")
PIPE_RE = re.compile(r"^\|?\s*(\w+)\s*\|\s*(\S+)\s*\|\s*(\S+)\s*\|\s*(\S+)\s*\|\s*(.*)$")  # "ts | LVL | svc | trace | event | kv"
BRACKET_RE = re.compile(r"^\[(\w+)\]\s+\[(\S+)\]\s+\[(\S+)\]\s+(\w+):\s*(.*)$")

LOOKUP_KEYS = ("lookup_key", "match_key", "scan_key", "subject_key", "correlation_key", "lookup_value",
               "subject_ref", "query_key")


def is_lookup_key(key: str) -> bool:
    return key in LOOKUP_KEYS or key.endswith("_key") and key not in ("archive_key", "object_key")
NOISE_EVENTS = {"dependency_retry", "dependency_recovered", "connection_acquired", "lease_extended",
                "consumer_lag", "thumbnail_failed", "export_started",
                "export_completed", "cache_refresh", "delivery_abandoned"}


def _unquote(v: str) -> str:
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        v = v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return v


def parse_kv(text: str) -> dict:
    return {k: _unquote(v) for k, v in KV_RE.findall(text)}


def normalize_line(line: str) -> dict | None:
    m = TS_RE.match(line.strip())
    if not m:
        return None
    ts, rest = m.groups()
    rec = {"ts": ts, "service": "", "trace": "", "event": "", "kv": {}}
    if rest.startswith("{"):
        try:
            kv = {k: ("" if v is None else str(v)) for k, v in json.loads(rest).items()}
        except json.JSONDecodeError:
            return None
        rec.update(service=kv.get("service") or kv.get("logger", ""), trace=kv.get("trace_id", ""),
                   event=kv.get("event", ""), kv=kv)
        return rec
    sm = SYSLOG_RE.match(rest)
    if sm:
        _, app, trace, body = sm.groups()
        kv = parse_kv(body)
        rec.update(service=app, trace=trace, event=kv.get("event", ""), kv=kv)
        return rec
    pm = PIPE_RE.match(rest)
    if pm:
        _, svc, trace, event, body = pm.groups()
        rec.update(service=svc, trace=trace, event=event, kv=parse_kv(body))
        return rec
    bm = BRACKET_RE.match(rest)
    if bm:
        _, svc, trace, event, body = bm.groups()
        rec.update(service=svc, trace=trace, event=event, kv=parse_kv(body))
        return rec
    kv = parse_kv(rest)
    if "message" in kv and "=" in kv["message"]:
        inner = parse_kv(kv["message"])
        kv = {**{k: v for k, v in kv.items() if k != "message"}, **inner}
    rec.update(service=kv.get("service") or kv.get("function", ""),
               trace=kv.get("trace_id") or kv.get("requestId", ""),
               event=kv.get("event", ""), kv=kv)
    return rec


def _state_from_kv(kv: dict) -> dict:
    """Derive exists / pii / flags from a result line's key-values."""
    state: dict = {}
    if "result" in kv and kv["result"].upper() in ("HIT", "MISS"):
        state["exists"] = kv["result"].upper() == "HIT"
    if "total_hits" in kv:
        state["exists"] = kv["total_hits"] not in ("0", "")
    if "rows" in kv:
        state["exists"] = kv["rows"] not in ("0", "")
    if "http_status" in kv:
        state["exists"] = kv["http_status"].startswith("2")
    if "archive_present" in kv:
        state["exists"] = to_bool(kv["archive_present"])
    return state


def parse_log(path: Path, evidence_id: str, available_at: str) -> list:
    lines = [normalize_line(l) for l in path.read_text(encoding="utf-8").splitlines()]
    lines = [l for l in lines if l and l["event"] not in NOISE_EVENTS]

    by_trace: dict[str, list] = defaultdict(list)
    standalone = []
    for l in lines:
        if l["trace"]:
            by_trace[l["trace"]].append(l)
        else:
            standalone.append(l)

    obs = []
    for l in standalone:
        kv = l["kv"]
        if "resource_id" not in kv:
            continue
        record = dict(kv)
        o = build_observation(evidence_id=evidence_id, available_at=available_at, observed_at=l["ts"],
                              record=record, source_kind="ledger", collection=l["event"])
        if o:
            obs.append(o)

    for trace, group in by_trace.items():
        keys = [v for l in group for k, v in l["kv"].items() if is_lookup_key(k)]
        resources = {}
        for l in group:
            rid = l["kv"].get("resource_id")
            if rid:
                resources.setdefault(rid, []).append(l)
        for rid, rlines in resources.items():
            merged: dict = {}
            for l in rlines:
                merged.update(l["kv"])
            last = rlines[-1]
            record = {k: v for k, v in merged.items() if not is_lookup_key(k)}
            record["resource_id"] = rid
            state = _state_from_kv(merged)
            o = build_observation(evidence_id=evidence_id, available_at=available_at, observed_at=last["ts"],
                                  record=record, source_kind="log", collection=last["event"],
                                  lookup_values=keys, exists=state.get("exists"))
            if not o:
                continue
            if "enabled" in merged:
                o.enabled = to_bool(merged["enabled"])
            if "restore_allowed" in merged:
                o.restore_allowed = to_bool(merged["restore_allowed"])
            if "direct_identifiers" in merged:
                o.has_pii = merged["direct_identifiers"] not in ("0", "")
            if last["event"] in ("message_pii_scan",) or "matched_value" in merged:
                o.has_pii = True
            o.fields["_events"] = [l["event"] for l in rlines]
            obs.append(o)
    return obs
