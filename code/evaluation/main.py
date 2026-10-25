"""Evaluation harness: score predictions against labelled answers.

    python3 code/evaluation/main.py                       # run engine on samples, score, print diffs
    python3 code/evaluation/main.py --quiet               # summary only
    python3 code/evaluation/main.py --agent               # same, with the LLM agent layer
    python3 code/evaluation/main.py --pred P.csv --gold G.csv

Metrics
- status accuracy: deletion_status exact match per case
- step precision / recall / F1: steps matched on (phase, system_id, resource_id, operation, state)
- evidence accuracy: evidence_id equality over matched steps
- field accuracy: per-field equality over position-aligned steps (gold length as denominator)
- sequence accuracy: full steps_json array identical (all fields, same order)
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from audit.config import DATASET_DIR  # noqa: E402

FIELDS = ("phase", "system_id", "resource_id", "operation", "state", "evidence_id")
CORE = FIELDS[:5]


def read(path: Path) -> dict:
    with open(path, newline="", encoding="utf-8") as fh:
        return {r["case_id"]: (r["deletion_status"], json.loads(r["steps_json"])) for r in csv.DictReader(fh)}


def score(pred: dict, gold: dict) -> dict:
    m = Counter()
    per_case = {}
    for cid, (gstatus, gsteps) in sorted(gold.items()):
        pstatus, psteps = pred.get(cid, ("MISSING", []))
        m["cases"] += 1
        m["status_ok"] += pstatus == gstatus
        gcore = Counter(tuple(s[f] for f in CORE) for s in gsteps)
        pcore = Counter(tuple(s[f] for f in CORE) for s in psteps)
        tp = sum((gcore & pcore).values())
        m["tp"] += tp
        m["gold_steps"] += sum(gcore.values())
        m["pred_steps"] += sum(pcore.values())
        gev = {tuple(s[f] for f in CORE): s["evidence_id"] for s in gsteps}
        for s in psteps:
            k = tuple(s[f] for f in CORE)
            if k in gev:
                m["ev_total"] += 1
                m["ev_ok"] += s["evidence_id"] == gev[k]
        for i, g in enumerate(gsteps):
            p = psteps[i] if i < len(psteps) else {}
            for f in FIELDS:
                m[f"field_{f}_ok"] += p.get(f) == g[f]
        exact = [{k: s[k] for k in ("step_no",) + FIELDS} for s in psteps] == \
                [{k: s[k] for k in ("step_no",) + FIELDS} for s in gsteps]
        m["seq_ok"] += exact and pstatus == gstatus
        per_case[cid] = {"status": (pstatus, gstatus), "exact": exact, "pred": psteps, "gold": gsteps}
    p = m["tp"] / m["pred_steps"] if m["pred_steps"] else 0.0
    r = m["tp"] / m["gold_steps"] if m["gold_steps"] else 0.0
    summary = {
        "cases": m["cases"],
        "status_accuracy": m["status_ok"] / m["cases"],
        "step_precision": p, "step_recall": r, "step_f1": 2 * p * r / (p + r) if p + r else 0.0,
        "evidence_accuracy": m["ev_ok"] / m["ev_total"] if m["ev_total"] else 0.0,
        "sequence_accuracy": m["seq_ok"] / m["cases"],
    }
    for f in FIELDS:
        summary[f"field_acc_{f}"] = m[f"field_{f}_ok"] / m["gold_steps"] if m["gold_steps"] else 0.0
    return {"summary": summary, "cases": per_case}


def fmt(s: dict) -> str:
    return f"{s['phase'][:4]} {s['system_id']:20} {s['resource_id']:18} {s['operation']:26} {s['state']:10} {s['evidence_id']}"


def print_report(result: dict, show_diffs: bool = True) -> None:
    for cid, c in result["cases"].items():
        if c["exact"] or not show_diffs:
            continue
        print(f"\n--- {cid}  pred={c['status'][0]}  gold={c['status'][1]}")
        gk = {tuple(s[f] for f in FIELDS) for s in c["gold"]}
        pk = {tuple(s[f] for f in FIELDS) for s in c["pred"]}
        for s in c["gold"]:
            print(("   " if tuple(s[f] for f in FIELDS) in pk else " - ") + fmt(s))
        for s in c["pred"]:
            if tuple(s[f] for f in FIELDS) not in gk:
                print(" + " + fmt(s))
    print("\n== summary ==")
    for k, v in result["summary"].items():
        print(f"{k:28} {v:.3f}" if isinstance(v, float) else f"{k:28} {v}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred")
    ap.add_argument("--gold", default=str(DATASET_DIR / "sample_output.csv"))
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--agent", action="store_true", help="run the LLM agent layer on the samples")
    args = ap.parse_args()
    pred_path = args.pred
    if not pred_path:
        import main as cli  # code/main.py
        pred_path = str(CODE_DIR / "cache" / "sample_predictions.csv")
        cli.run("sample_deletion_requests.csv", Path(pred_path), DATASET_DIR, use_llm=args.agent)
    gold = read(Path(args.gold))
    print_report(score(read(Path(pred_path)), gold), show_diffs=not args.quiet)
    excluded = {"case_18", "case_20"}  # organizer: these two samples can be ignored (records in no file)
    if excluded & gold.keys():
        scored = {k: v for k, v in gold.items() if k not in excluded}
        s30 = score(read(Path(pred_path)), scored)["summary"]
        print(f"\n== excluding organizer-ignored samples {sorted(excluded)} ({len(scored)} cases) ==")
        for k in ("status_accuracy", "step_precision", "step_recall", "step_f1", "evidence_accuracy", "sequence_accuracy"):
            print(f"{k:28} {s30[k]:.3f}")


if __name__ == "__main__":
    main()
