"""Ghost Data Still Exists — deletion-audit agent (fully offline).

Usage (from the repository root):
    python3 code/main.py                       # audit dataset/deletion_requests.csv -> output.csv
    python3 code/main.py --requests sample_deletion_requests.csv --out /tmp/sample_pred.csv
    python3 code/main.py --inspect someone@example.com --at 2026-09-15T12:00:00Z
    python3 code/main.py --fresh-ocr           # ignore cached OCR and re-read every screenshot
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from audit.config import CACHE_DIR, DATASET_DIR, OUTPUT_PATH, case_sort_key  # noqa: E402
from audit.engine import AuditEngine  # noqa: E402
from audit.evidence.media import OCR_CACHE, OCR_STATS  # noqa: E402
from audit.evidence.text_docs import PDF_STATS  # noqa: E402
from audit.loaders import load_requests  # noqa: E402

USAGE_PATH = CACHE_DIR / "usage.json"


def run(requests_file: str, out_path: Path, dataset_dir: Path, verbose: bool = False) -> list:
    start = time.perf_counter()
    requests = sorted(load_requests(requests_file, dataset_dir), key=lambda r: case_sort_key(r["case_id"]))
    engine = AuditEngine(dataset_dir, verbose=verbose, requests=requests)
    results = [engine.audit(r) for r in requests]
    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["case_id", "deletion_status", "steps_json"])
        for res in results:
            w.writerow([res.case_id, res.status, res.steps_json()])
    elapsed = time.perf_counter() - start
    flags: dict[str, int] = {}
    for r in results:
        for f in r.flags:
            flags[f] = flags.get(f, 0) + 1
    usage = {
        "requests_file": requests_file, "requests": len(results), "seconds_total": round(elapsed, 2),
        "llm_api_calls": 0, "llm_input_tokens": 0, "llm_output_tokens": 0, "estimated_cost_usd": 0.0,
        "ocr": {k: round(v, 2) if isinstance(v, float) else v for k, v in OCR_STATS.items()},
        "pdf": dict(PDF_STATS),
        "observations": len(engine.observations), "flags": flags,
        "status_counts": {s: sum(r.status == s for r in results) for s in ("COMPLETE", "INCOMPLETE", "NOT_APPLICABLE")},
    }
    unreadable = OCR_STATS["unreadable"] + PDF_STATS["unreadable"]
    if unreadable:
        print(f"WARNING: {len(unreadable)} evidence file(s) could not be read: {unreadable}. "
              "Install code/requirements.txt (or keep code/cache/) for full results.", file=sys.stderr)
    if requests_file == "deletion_requests.csv":
        USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
        USAGE_PATH.write_text(json.dumps(usage, indent=2), encoding="utf-8")
    print(f"wrote {len(results)} rows -> {out_path} in {elapsed:.1f}s "
          f"({sum(flags.values())} flags, OCR runs {OCR_STATS['ocr_model_runs']}, cache hits {OCR_STATS['cache_hits']})",
          file=sys.stderr)
    return results


def inspect(email: str, at: str, dataset_dir: Path) -> None:
    engine = AuditEngine(dataset_dir)
    subjects = engine.identities.resolve(email)
    print("subjects:", [(s.user_id, s.name, sorted(s.ids.emails)) for s in subjects])
    for s in subjects:
        for rid in sorted(engine.relevant_resources(s, at)):
            print(f"\n## {rid}")
            for o in engine.by_resource.get(rid, []):
                mark = " " if o.available_at <= at else "x"
                print(f" {mark} {o.observed_at} avail={o.available_at} {o.evidence_id:12} {o.source_kind:14} "
                      f"cat={o.category or '-':20} res={o.result or '-':12} exists={o.exists} pii={o.has_pii} "
                      f"en={o.enabled} restore={o.restore_allowed}")
            for a in engine.activities.history(rid, "9999"):
                print(f"   {a.event_time} {a.activity_id:14} {a.event_type:18} {a.reported_result:8} {a.details[:90]}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--requests", default="deletion_requests.csv", help="request CSV inside the dataset dir")
    p.add_argument("--out", default=str(OUTPUT_PATH))
    p.add_argument("--dataset", default=str(DATASET_DIR))
    p.add_argument("--inspect", metavar="EMAIL")
    p.add_argument("--at", default="9999-12-31T23:59:59Z", help="audit time for --inspect")
    p.add_argument("--fresh-ocr", action="store_true", help="delete cached OCR before running")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()
    if args.fresh_ocr and OCR_CACHE.exists():
        shutil.rmtree(OCR_CACHE)
    if args.inspect:
        inspect(args.inspect, args.at, Path(args.dataset))
        return
    run(args.requests, Path(args.out), Path(args.dataset), args.verbose)


if __name__ == "__main__":
    main()
