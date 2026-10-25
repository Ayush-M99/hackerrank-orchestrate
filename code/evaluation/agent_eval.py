"""Rules engine vs agent layer on the labelled samples (plus the 10 non-deletion requests).

    python3 code/evaluation/agent_eval.py            # uses cached model answers when present

Variants
- rules:            engine only
- agent (gated):    shipped configuration - intent majority vote, account revisions only with
                    tool-shown evidence that names the account and the requester
- agent (ungated):  ablation - every account the investigator proposes is applied, including ""
                    ("cannot be determined"), to measure what the gate protects against
Also prints intent accuracy of each intent model on the 42 labelled texts.
"""
from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))
sys.path.insert(0, str(CODE_DIR / "evaluation"))

from agent.intent_llm import classify_texts, text_key  # noqa: E402
from agent.llm import LEDGER, NvidiaClient, api_reachable  # noqa: E402
from agent.orchestrator import run_agent  # noqa: E402
from audit.config import DATASET_DIR, case_sort_key  # noqa: E402
from audit.engine import AuditEngine  # noqa: E402
from audit.loaders import load_requests  # noqa: E402
from main import read, score  # noqa: E402  (evaluation/main.py)

EXCLUDED = {"case_18", "case_20"}
INTENT_MODELS = ["nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3-ultra-550b-a55b",
                 "openai/gpt-oss-20b", "z-ai/glm-5.3", "minimaxai/minimax-m3.1-flash"]


def to_pred(results) -> dict:
    return {r.case_id: (r.status, json.loads(r.steps_json())) for r in results}


def metrics(pred, gold) -> dict:
    a = score(pred, gold)["summary"]
    b = score(pred, {k: v for k, v in gold.items() if k not in EXCLUDED})["summary"]
    return {"status32": a["status_accuracy"], "f1_32": a["step_f1"], "seq32": a["sequence_accuracy"],
            "status30": b["status_accuracy"], "f1_30": b["step_f1"], "seq30": b["sequence_accuracy"],
            "evidence30": b["evidence_accuracy"]}


def main() -> None:
    client = NvidiaClient(offline=not api_reachable())
    reqs = sorted(load_requests("sample_deletion_requests.csv", DATASET_DIR), key=lambda r: case_sort_key(r["case_id"]))
    gold = read(DATASET_DIR / "sample_output.csv")
    engine = AuditEngine(DATASET_DIR, requests=reqs)
    rows = {"rules": metrics(to_pred([engine.audit(r) for r in reqs]), gold)}
    t = time.perf_counter()
    results, review = run_agent(engine, reqs, client, log=lambda m: print(m, file=sys.stderr))
    rows["agent (gated)"] = metrics(to_pred(results), gold)
    ungated = {}
    for inv in review["investigations"]:
        if inv["verdict"] == "revise" and inv["account"] is not None:
            ungated[inv["case_id"]] = {"account": inv["account"]}
    by_id = {r.case_id: r for r in results}
    for r in reqs:
        if r["case_id"] in ungated:
            h = dict(review["hints"].get(r["case_id"], {}))
            h.update(ungated[r["case_id"]])
            if "intent" in h:
                h["intent"] = tuple(h["intent"])
            by_id[r["case_id"]] = engine.audit(r, h)
    rows["agent (ungated ablation)"] = metrics(to_pred([by_id[r["case_id"]] for r in reqs]), gold)
    print(f"agent pass {time.perf_counter() - t:.1f}s; routed {len(review['investigations'])}; "
          f"verdicts {[ (i['case_id'], i['verdict'], i['account']) for i in review['investigations']]}")
    cols = list(next(iter(rows.values())))
    print("| variant | " + " | ".join(cols) + " |")
    print("|---|" + "---|" * len(cols))
    for name, m in rows.items():
        print(f"| {name} | " + " | ".join(f"{m[c]:.3f}" for c in cols) + " |")

    # intent model comparison on 42 labelled texts (32 deletion samples + 10 explicit non-deletion)
    full = load_requests("deletion_requests.csv", DATASET_DIR)
    non = [r for r in full if r["request_text"] and "NON" == _rule(r)]
    texts = [r["request_text"] for r in reqs] + [r["request_text"] for r in non]
    labels = ["DELETION"] * len(reqs) + ["NON_DELETION"] * len(non)
    print("\n| intent model | correct | answered | calls | in tok | out tok |")
    print("|---|---|---|---|---|---|")
    for m in INTENT_MODELS:
        before = dict(LEDGER.models[m])
        res = classify_texts(texts, client, [m])
        ok = sum(res.get(text_key(x), {}).get("label") == g for x, g in zip(texts, labels))
        after = LEDGER.models[m]
        print(f"| {m} | {ok}/{len(texts)} | {sum(text_key(x) in res for x in texts)} | "
              f"{after['calls'] + after['cache_hits'] - before.get('calls', 0) - before.get('cache_hits', 0)} | "
              f"{after['input_tokens'] - before.get('input_tokens', 0)} | {after['output_tokens'] - before.get('output_tokens', 0)} |")
    print("\nledger:", json.dumps(LEDGER.as_dict()["total"]))


def _rule(r) -> str:
    """Explicit non-deletion requests are identified by the dataset's own CLASSIFY_REQUEST-style wording;
    here we take the rule classifier's NON_DELETION verdicts (all 10 confirmed by the LLM vote)."""
    from audit.intent import rule_intent
    return "NON" if rule_intent(r["request_text"])[0] == "NON_DELETION" else "DEL"


if __name__ == "__main__":
    main()
