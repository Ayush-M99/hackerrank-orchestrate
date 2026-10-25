"""Parsers for JSON evidence: service exports, snapshot bundles, ledgers, flat reports."""
from __future__ import annotations

import json
from pathlib import Path

from ..config import system_for_resource
from .records import build_observation


def parse_json(path: Path, evidence_id: str, available_at: str) -> list:
    data = json.loads(path.read_text(encoding="utf-8"))
    obs: list = []

    def add(**kw):
        o = build_observation(evidence_id=evidence_id, available_at=available_at, **kw)
        if o is not None:
            obs.append(o)

    file_time = data.get("exported_at") or data.get("captured_at") or available_at

    if "service_exports" in data:
        for system, collections in data["service_exports"].items():
            for collection, items in collections.items():
                for item in items or []:
                    t = item.get("observed_at") or file_time
                    if collection == "profile_lookups":
                        profile = item.get("profile") or {}
                        record = {"resource_id": item.get("resource_id"), **profile,
                                  "status_code": item.get("status_code")}
                        add(observed_at=t, record=record, source_kind="service_export", system_id=system,
                            collection=collection, exists=item.get("status_code") == 200)
                    elif collection == "index_queries":
                        hits = item.get("hits") or {}
                        docs = hits.get("documents") or []
                        found_ids = {d.get("resource_id") for d in docs}
                        for d in docs:
                            add(observed_at=t, record=d, source_kind="service_export", system_id=system,
                                collection=collection, lookup_values=[item.get("query")], exists=True)
                        rid = item.get("resource_id")
                        if rid and rid not in found_ids and not hits.get("total"):
                            add(observed_at=t, record={"resource_id": rid}, source_kind="service_export",
                                system_id=system, collection=collection, lookup_values=[item.get("query")],
                                exists=False)
                    else:
                        add(observed_at=t, record=item, source_kind="service_export", system_id=system,
                            collection=collection)
    elif "snapshots" in data:
        for snap in data["snapshots"]:
            t = snap.get("captured_at") or file_time
            for rec in snap.get("records") or []:
                if "record_type" in rec:
                    add(observed_at=rec.get("recorded_at") or t, record=rec, source_kind="ledger",
                        store=snap.get("data_store", ""), collection=snap.get("collection", ""))
                else:
                    add(observed_at=t, record=rec, source_kind="snapshot", system_id=snap.get("data_store", ""),
                        store=snap.get("data_store", ""), collection=snap.get("collection", ""))
    elif isinstance(data.get("records"), list):
        recs = data["records"]
        if recs and "record_type" in recs[0]:
            for rec in recs:
                add(observed_at=rec.get("recorded_at") or file_time, record=rec, source_kind="ledger")
        else:
            collection = data.get("collection", "")
            for rec in recs:
                exists = None
                if "download_available" in rec:
                    exists = True  # an export job record exists; availability kept in fields
                add(observed_at=file_time, record=rec, source_kind="report",
                    system_id=system_for_resource(str(rec.get("resource_id", ""))),
                    collection=collection, exists=exists)
    return obs
