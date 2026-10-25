"""Readers for the CSV inputs under dataset/."""
from __future__ import annotations

import csv
import re
from pathlib import Path

from .config import DATASET_DIR
from .model import Activity, Identifiers


def read_csv(name: str, dataset_dir: Path = DATASET_DIR) -> list[dict]:
    with open(dataset_dir / name, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def load_requests(name: str = "deletion_requests.csv", dataset_dir: Path = DATASET_DIR) -> list[dict]:
    return read_csv(name, dataset_dir)


def load_rules(dataset_dir: Path = DATASET_DIR) -> dict[str, dict]:
    return {r["data_category"]: r for r in read_csv("deletion_rules.csv", dataset_dir)}


def load_manifest(dataset_dir: Path = DATASET_DIR) -> list[dict]:
    return read_csv("evidence_files.csv", dataset_dir)


RESOURCE_TOKEN_RE = re.compile(r"\b(?:account|search|analytics|support|export|data_flow|backup|audit_record|"
                               r"tombstone|legal_hold|marketing|object|email_delivery|cache)_\d+\b")


def load_activities(dataset_dir: Path = DATASET_DIR) -> list[Activity]:
    out = []
    for r in read_csv("system_activity.csv", dataset_dir):
        mentioned = Identifiers()
        mentioned.absorb_text(r["details"])
        related = [m for m in RESOURCE_TOKEN_RE.findall(r["details"]) if m != r["resource_id"]]
        out.append(Activity(
            activity_id=r["activity_id"], event_time=r["event_time"], event_type=r["event_type"],
            source_system=r["source_system"], target_system=r["target_system"],
            resource_id=r["resource_id"], reported_result=r["reported_result"],
            details=r["details"], mentioned=mentioned, related_resources=related,
        ))
    return out
