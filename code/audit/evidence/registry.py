"""Load every manifest entry into one list of Observations."""
from __future__ import annotations

import sys
from collections import Counter

from ..config import DATASET_DIR
from ..loaders import load_manifest
from .json_records import parse_json
from .logs import parse_log
from .media import parse_image
from .sql import parse_sql, sql_scope
from .text_docs import parse_pdf, parse_text

PARSERS = {".json": parse_json, ".sql": parse_sql, ".log": parse_log, ".txt": parse_text,
           ".pdf": parse_pdf, ".png": parse_image, ".jpg": parse_image, ".jpeg": parse_image}


def load_observations(dataset_dir=DATASET_DIR, verbose: bool = False,
                      aliases: dict | None = None, catalog_links: list | None = None) -> tuple[list, dict]:
    """`aliases` maps catalog names (file names, statement numbers) to resource ids so
    documents that never print a resource id can still be attributed."""
    observations, report, coverage = [], {}, []
    for entry in load_manifest(dataset_dir):
        path = dataset_dir / entry["file_path"]
        parser = PARSERS.get(path.suffix.lower())
        if parser is None or not path.exists():
            report[entry["file_id"]] = "missing" if not path.exists() else "unsupported"
            continue
        try:
            if parser is parse_image:
                obs = parser(path, entry["file_id"], entry["captured_at"], aliases=aliases,
                             catalog_links=catalog_links)
            elif parser is parse_pdf:
                obs = parser(path, entry["file_id"], entry["captured_at"], aliases=aliases)
            else:
                obs = parser(path, entry["file_id"], entry["captured_at"])
        except Exception as exc:  # keep the run alive; surface the failure
            report[entry["file_id"]] = f"error: {exc!r}"
            print(f"[evidence] {entry['file_id']} {path.name}: {exc!r}", file=sys.stderr)
            continue
        report[entry["file_id"]] = len(obs)
        observations.extend(obs)
        if path.suffix.lower() == ".sql":
            for system, captured in sql_scope(path).items():
                coverage.append((entry["captured_at"], captured or entry["captured_at"], system, entry["file_id"]))
    # Full SQL captures cover whole systems: a resource of a
    # covered system that is missing from the capture was absent at capture time.
    # JSON snapshot bundles are curated extracts, not full captures, so only SQL dumps count.
    for o in observations:
        if o.source_kind == "sql":
            coverage.append((o.available_at, o.observed_at, o.system_id, o.evidence_id))
    report["_coverage"] = sorted(set(coverage))
    if verbose:
        kinds = Counter(o.source_kind for o in observations)
        print(f"[evidence] {len(observations)} observations from {len(report)} files: {dict(kinds)}",
              file=sys.stderr)
    return observations, report
