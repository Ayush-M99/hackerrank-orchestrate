"""Robustness suite: run the real engine on perturbed copies of the dataset.

    python3 code/evaluation/robustness.py            # all probes
    python3 code/evaluation/robustness.py --quick    # skip the slower dataset-copy probes

Probes
1. determinism          two runs produce byte-identical output
2. row_order            shuffling every input CSV's rows does not change any answer
3. email_noise          upper-casing / padding request emails does not change any answer
4. earlier_cutoff       moving audit_at back 3 days: no crash, no evidence cited after the new cutoff
5. no_screenshots       removing all screenshots: how many answers depend on image evidence
6. intent_paraphrases   unseen multilingual deletion / non-deletion phrasings
7. unseen_request_file  the same requests supplied in a differently named file reproduce the answers
8. scale_10x            10x replicated requests: throughput per request
"""
from __future__ import annotations

import argparse
import csv
import random
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from audit.config import DATASET_DIR  # noqa: E402
from audit.engine import AuditEngine  # noqa: E402
from audit.intent import rule_intent  # noqa: E402
from audit.loaders import load_requests  # noqa: E402
from audit.validate import validate  # noqa: E402

SEED = 20261025


def answers(dataset_dir: Path, requests_file: str = "deletion_requests.csv") -> dict:
    engine = AuditEngine(dataset_dir)
    out = {}
    for r in load_requests(requests_file, dataset_dir):
        res = engine.audit(r)
        out[r["case_id"]] = (res.status, res.steps_json())
    return out


def copy_dataset(tmp: Path) -> Path:
    dst = tmp / "dataset"
    shutil.copytree(DATASET_DIR, dst)
    return dst


def rewrite_csv(path: Path, fn) -> None:
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
        header = list(rows[0].keys()) if rows else []
    rows = fn(rows)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=header)
        w.writeheader()
        w.writerows(rows)


def diff_count(a: dict, b: dict) -> tuple[int, int]:
    status = sum(a[c][0] != b.get(c, ("", ""))[0] for c in a)
    steps = sum(a[c][1] != b.get(c, ("", ""))[1] for c in a)
    return status, steps


def probe_determinism(base: dict) -> str:
    again = answers(DATASET_DIR)
    return "PASS" if again == base else f"FAIL ({diff_count(base, again)})"


def probe_row_order(base: dict) -> str:
    rng = random.Random(SEED)
    with tempfile.TemporaryDirectory() as tmp:
        ds = copy_dataset(Path(tmp))
        for name in ("deletion_requests.csv", "sample_deletion_requests.csv", "system_activity.csv",
                     "evidence_files.csv", "user_identities.csv", "user_audit_log.csv"):
            rewrite_csv(ds / name, lambda rows: rng.sample(rows, len(rows)))
        got = answers(ds)
    s, st = diff_count(base, got)
    return "PASS" if (s, st) == (0, 0) else f"FAIL status_changed={s} steps_changed={st}"


def probe_email_noise(base: dict) -> str:
    rng = random.Random(SEED)

    def noisy(rows):
        for r in rows:
            r["email"] = rng.choice([r["email"].upper(), f"  {r['email']} ", r["email"].title()])
        return rows
    with tempfile.TemporaryDirectory() as tmp:
        ds = copy_dataset(Path(tmp))
        rewrite_csv(ds / "deletion_requests.csv", noisy)
        got = answers(ds)
    s, st = diff_count(base, got)
    return "PASS" if (s, st) == (0, 0) else f"FAIL status_changed={s} steps_changed={st}"


def probe_earlier_cutoff() -> str:
    def shift(rows):
        for r in rows:
            t = datetime.fromisoformat(r["audit_at"].replace("Z", "+00:00")) - timedelta(days=3)
            r["audit_at"] = t.strftime("%Y-%m-%dT%H:%M:%SZ")
        return rows
    with tempfile.TemporaryDirectory() as tmp:
        ds = copy_dataset(Path(tmp))
        rewrite_csv(ds / "deletion_requests.csv", shift)
        engine = AuditEngine(ds)
        out = Path(tmp) / "out.csv"
        reqs = sorted(load_requests("deletion_requests.csv", ds), key=lambda r: r["case_id"])
        from audit.config import case_sort_key
        reqs.sort(key=lambda r: case_sort_key(r["case_id"]))
        with open(out, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["case_id", "deletion_status", "steps_json"])
            for r in reqs:
                res = engine.audit(r)
                w.writerow([res.case_id, res.status, res.steps_json()])
        problems = [p for p in validate(out, ds) if "after audit_at" in p or "invalid" in p.lower()]
    return "PASS" if not problems else f"FAIL {len(problems)} e.g. {problems[0]}"


def probe_no_screenshots(base: dict) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        ds = copy_dataset(Path(tmp))
        rewrite_csv(ds / "evidence_files.csv", lambda rows: [r for r in rows if not r["file_path"].endswith(".png")])
        got = answers(ds)
    s, st = diff_count(base, got)
    return f"INFO screenshots decide status of {s} cases and steps of {st} cases"


# Unseen phrasings (not taken from the dataset). label: True = deletion requested.
PARAPHRASES = [
    ("Kindly wipe every bit of my personal data and shut the account down.", True),
    ("I want my account gone for good, along with everything you store about me.", True),
    ("Erase me from your systems, please.", True),
    ("Close the account and delete all associated data under GDPR Article 17.", True),
    ("Por favor borren mi cuenta y todos mis datos personales.", True),
    ("Veuillez supprimer mon compte ainsi que toutes mes données.", True),
    ("Bitte löschen Sie mein Konto und alle meine Daten.", True),
    ("Por favor, apaguem a minha conta e os meus dados.", True),
    ("アカウントと個人データをすべて削除してください。", True),
    ("제 계정과 개인정보를 모두 삭제해 주세요.", True),
    ("Please send me an export of my data; I am keeping the account.", False),
    ("Unsubscribe me from newsletters but keep my account open.", False),
    ("Update my shipping address, nothing else.", False),
    ("I just want to know what data you have on me, don't delete anything.", False),
    ("Fix the spelling of my name please; I still use the account.", False),
    ("Quiero una copia de mis datos, no quiero cerrar la cuenta.", False),
    ("Je veux seulement modifier mon adresse e-mail, ne pas supprimer le compte.", False),
    ("Bitte ändern Sie meine Telefonnummer, nicht löschen.", False),
    ("Gostaria de alterar o meu e-mail e continuar usando o serviço.", False),
    ("アカウントは削除しないでください。メールアドレスだけ変更したいです。", False),
    ("계정은 삭제하지 말고 전화번호만 바꿔 주세요.", False),
]


def probe_intent() -> str:
    wrong = []
    for text, is_deletion in PARAPHRASES:
        label, _ = rule_intent(text)
        predicted = label != "NON_DELETION"
        if predicted != is_deletion:
            wrong.append(text)
    acc = 1 - len(wrong) / len(PARAPHRASES)
    detail = "" if not wrong else " | misses: " + " || ".join(w[:60] for w in wrong)
    return f"{'PASS' if not wrong else 'WARN'} accuracy={acc:.2f} on {len(PARAPHRASES)} unseen phrasings{detail}"


def probe_unseen_file(base: dict) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        ds = copy_dataset(Path(tmp))
        rows = load_requests("deletion_requests.csv", ds)
        header = list(rows[0].keys())
        rewrite_csv(ds / "deletion_requests.csv", lambda r: [])
        with open(ds / "hidden.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=header)
            w.writeheader()
            w.writerows(rows)
        hidden = load_requests("hidden.csv", ds)
        engine = AuditEngine(ds, requests=hidden)
        got = {r["case_id"]: (lambda x: (x.status, x.steps_json()))(engine.audit(r)) for r in hidden}
    s, st = diff_count(base, got)
    return "PASS" if (s, st) == (0, 0) else f"FAIL status_changed={s} steps_changed={st}"


def probe_scale() -> str:
    import time
    rows = load_requests("deletion_requests.csv", DATASET_DIR)
    big = [dict(r, case_id=f"{r['case_id']}_x{k}") for k in range(10) for r in rows]
    t0 = time.perf_counter()
    engine = AuditEngine(DATASET_DIR)
    t1 = time.perf_counter()
    for r in big:
        engine.audit(r)
    t2 = time.perf_counter()
    return f"INFO engine build {t1 - t0:.2f}s; {len(big)} audits in {t2 - t1:.2f}s ({1000 * (t2 - t1) / len(big):.2f} ms/request)"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    base = answers(DATASET_DIR)
    probes = [("determinism", lambda: probe_determinism(base)), ("intent_paraphrases", probe_intent)]
    if not args.quick:
        probes += [("row_order", lambda: probe_row_order(base)), ("email_noise", lambda: probe_email_noise(base)),
                   ("earlier_cutoff", probe_earlier_cutoff), ("no_screenshots", lambda: probe_no_screenshots(base)),
                   ("unseen_request_file", lambda: probe_unseen_file(base)), ("scale_10x", probe_scale)]
    for name, fn in probes:
        print(f"{name:20} {fn()}", flush=True)


if __name__ == "__main__":
    main()
