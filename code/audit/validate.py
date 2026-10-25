"""Contract checks for output.csv (python3 -m audit.validate [output.csv], run from code/)."""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

from .config import DATASET_DIR, OP_PHASE, OP_RANK, OP_STATE, OUTPUT_PATH, case_sort_key
from .loaders import load_manifest, load_requests, read_csv

STEP_KEYS = {"step_no", "phase", "system_id", "resource_id", "operation", "state", "evidence_id"}


def validate(path: Path = OUTPUT_PATH, dataset_dir: Path = DATASET_DIR) -> list[str]:
    errors: list[str] = []
    requests = {r["case_id"]: r for r in load_requests(dataset_dir=dataset_dir)}
    evidence_time = {m["file_id"]: m["captured_at"] for m in load_manifest(dataset_dir)}
    evidence_time.update({a["activity_id"]: a["event_time"] for a in read_csv("system_activity.csv", dataset_dir)})
    evidence_time.update({a["audit_id"]: a["event_time"] for a in read_csv("user_audit_log.csv", dataset_dir)})

    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        rows = list(reader)
    if header != ["case_id", "deletion_status", "steps_json"]:
        errors.append(f"bad header {header}")
    ids = [r[0] for r in rows]
    if len(set(ids)) != len(ids):
        errors.append("duplicate case_id rows")
    if ids != sorted(requests, key=case_sort_key):
        errors.append("case_id set/order differs from deletion_requests.csv (natural case_id order)")
    if len(rows) != len(requests):
        errors.append(f"{len(rows)} rows, expected {len(requests)}")

    for case_id, status, raw in rows:
        where = f"{case_id}:"
        try:
            steps = json.loads(raw)
        except json.JSONDecodeError as exc:
            errors.append(f"{where} invalid JSON {exc}")
            continue
        if status not in ("COMPLETE", "INCOMPLETE", "NOT_APPLICABLE"):
            errors.append(f"{where} bad status {status}")
        if status == "NOT_APPLICABLE" and steps:
            errors.append(f"{where} NOT_APPLICABLE must have []")
        if status != "NOT_APPLICABLE" and not steps:
            errors.append(f"{where} {status} with no steps")
        audit_at = requests.get(case_id, {}).get("audit_at", "")
        prev = None
        for i, s in enumerate(steps, 1):
            if set(s) != STEP_KEYS:
                errors.append(f"{where} step {i} keys {sorted(s)}")
                continue
            if s["step_no"] != i:
                errors.append(f"{where} step_no {s['step_no']} != {i}")
            op = s["operation"]
            if op not in OP_RANK or OP_PHASE[op] != s["phase"] or OP_STATE[op] != s["state"]:
                errors.append(f"{where} step {i} invalid phase/operation/state {s['phase']}/{op}/{s['state']}")
                continue
            if status == "COMPLETE" and s["phase"] != "VERIFICATION":
                errors.append(f"{where} COMPLETE case has {s['phase']} step")
            ev = s["evidence_id"]
            if s["phase"] == "REMEDIATION" or (status == "INCOMPLETE" and s["phase"] == "VERIFICATION"):
                if ev:
                    errors.append(f"{where} step {i} future step must have empty evidence_id")
            elif status == "COMPLETE" and not ev:
                errors.append(f"{where} step {i} COMPLETE check must cite evidence")
            elif ev:
                if ev not in evidence_time:
                    errors.append(f"{where} step {i} unknown evidence {ev}")
                elif audit_at and evidence_time[ev] > audit_at:
                    errors.append(f"{where} step {i} cites {ev} captured after audit_at")
            key = (OP_RANK[op], s["system_id"], s["resource_id"])
            if prev is not None and key < prev:
                errors.append(f"{where} step {i} out of canonical order")
            prev = key
        remediated = {(s["resource_id"]) for s in steps if s["phase"] == "REMEDIATION"}
        verified = {(s["resource_id"]) for s in steps if s["phase"] == "VERIFICATION"}
        for rid in sorted(remediated - verified):
            errors.append(f"{where} {rid} remediated but never verified")
    return errors


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else OUTPUT_PATH
    problems = validate(target)
    for p in problems[:50]:
        print(p)
    print(f"{len(problems)} problem(s) in {target}")
    sys.exit(1 if problems else 0)
