"""SQLite snapshot exports: typed inventory tables and generic replica tables."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .records import build_observation


def parse_sql(path: Path, evidence_id: str, available_at: str) -> list:
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(path.read_text(encoding="utf-8"))
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]

    scope = {}
    if "snapshot_scope" in tables:
        scope = {r["origin_system"]: r["captured_at"] for r in db.execute("SELECT * FROM snapshot_scope")}

    obs = []
    for table in tables:
        if table == "snapshot_scope":
            continue
        for row in db.execute(f'SELECT * FROM "{table}"'):
            row = dict(row)
            if "record_json" in row:
                record = json.loads(row["record_json"])
                system = row.get("origin_system", "")
                collection = row.get("collection_name", "")
            else:
                record = row
                system = ""
                collection = table
            o = build_observation(
                evidence_id=evidence_id, available_at=available_at,
                observed_at=available_at, record=record, source_kind="sql",
                system_id=system, collection=collection, store=table,
            )
            if o is None:
                continue
            if scope.get(o.system_id):
                o.observed_at = scope[o.system_id]
            if row.get("updated_at"):
                o.fields["_updated_at"] = row["updated_at"]
            if record.get("source_resource_id"):
                o.fields["source_resource_id"] = record["source_resource_id"]
            obs.append(o)
    db.close()
    return obs


def sql_scope(path: Path) -> dict[str, str]:
    """Systems a capture declares it covers (snapshot_scope), even when it holds no rows."""
    db = sqlite3.connect(":memory:")
    db.executescript(path.read_text(encoding="utf-8"))
    try:
        return {r[0]: r[1] for r in db.execute("SELECT origin_system, captured_at FROM snapshot_scope")}
    except sqlite3.OperationalError:
        return {}
    finally:
        db.close()
