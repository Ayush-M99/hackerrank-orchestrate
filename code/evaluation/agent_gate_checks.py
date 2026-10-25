"""Offline checks of the agent's safety gate and fallbacks (no model calls).

    python3 code/evaluation/agent_gate_checks.py
"""
from __future__ import annotations

import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from agent.investigator import gate, investigate  # noqa: E402
from agent.llm import NvidiaClient, parse_json  # noqa: E402
from agent.tools import CaseTools  # noqa: E402
from audit.config import DATASET_DIR  # noqa: E402
from audit.engine import AuditEngine  # noqa: E402
from audit.loaders import load_requests  # noqa: E402

reqs = {r["case_id"]: r for r in load_requests("sample_deletion_requests.csv", DATASET_DIR)}
engine = AuditEngine(DATASET_DIR, requests=list(reqs.values()))
checks = []


def check(name, ok):
    checks.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}")


t23 = CaseTools(engine, reqs["case_23"])
cands = sorted(engine.workflow.initial["case_23"])
other = next(c for c in cands if c != engine.workflow.account_for("case_23"))
check("confirm verdict yields no hints", gate(t23, {"verdict": "confirm", "account": other}) == {})
check("revision without cited evidence is rejected", gate(t23, {"verdict": "revise", "account": other}) == {})
check("revision citing unseen ids is rejected",
      gate(t23, {"verdict": "revise", "account": other, "account_evidence": ["evidence_01"]}) == {})
check("account outside the workflow candidates is rejected",
      gate(t23, {"verdict": "revise", "account": "account_000", "account_evidence": []}) == {})
t23.workflow_candidates()  # shows the agent the candidates' activity ids
acts = [a.activity_id for a in engine.activities.by_resource[other]]
check("shown activity that does not name the requester is rejected",
      gate(t23, {"verdict": "revise", "account": other, "account_evidence": acts}) == {})
check("malformed decision is ignored", gate(t23, "not json") == {} and gate(t23, None) == {})

# hints: an account outside the candidates cannot be injected into the engine
base = engine.audit(reqs["case_28"])
forced = engine.audit(reqs["case_28"], {"account": "account_000"})
check("engine ignores an account hint outside the candidates", forced.steps_json() == base.steps_json())

# offline + uncached: investigation falls back cleanly, the rules answer stands
out = investigate(CaseTools(engine, reqs["case_04"]), NvidiaClient(offline=True), models=["no/such-model"])
check("offline uncached investigation returns no hints", out["hints"] == {} and out["decision"] is None)
check("parse_json tolerates fences and prose",
      parse_json('```json\n{"a": 1}\n```') == {"a": 1} and parse_json("x {\"b\": [2]} y") == {"b": [2]})

print(f"\n{sum(checks)}/{len(checks)} agent gate checks passed")
sys.exit(0 if all(checks) else 1)
