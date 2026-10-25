"""Agent pass over a batch of requests.

1. Intent: the rule classifier and an LLM label every unique request text; when they disagree a
   second, larger model breaks the tie (majority of three). The verdict becomes an engine hint.
2. Investigation: cases the rules engine flagged as uncertain are handed to the tool-using
   investigator; only gated facts (see investigator.gate) become hints.
3. The engine re-audits with the hints, so every step is still built by deterministic code.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

from audit.intent import rule_intent

from .intent_llm import classify_texts, text_key
from .investigator import investigate, needs_review
from .llm import AGENT_MODELS, INTENT_MODELS, NvidiaClient
from .tools import CaseTools


def intent_votes(requests: list[dict], client: NvidiaClient) -> dict[str, dict]:
    texts = [r["request_text"] for r in requests]
    first = classify_texts(texts, client, INTENT_MODELS)
    out = {}
    disputed = []
    for t in {x.strip() for x in texts}:
        k = text_key(t)
        rule = rule_intent(t)[0]
        llm = first.get(k, {}).get("label")
        out[k] = {"rule": rule, "llm": llm, "llm_reason": first.get(k, {}).get("reason", "")}
        if llm and rule != llm:
            disputed.append(t)
    if disputed:
        second = classify_texts(disputed, client, AGENT_MODELS[:1])
        for t in disputed:
            out[text_key(t)]["judge"] = second.get(text_key(t), {}).get("label")
    for t in {x.strip() for x in texts}:
        v = out[text_key(t)]
        votes = [x for x in (v["rule"], v["llm"], v.get("judge")) if x in ("DELETION", "NON_DELETION")]
        v["rule_reason"] = rule_intent(t)[1]
        if v["llm"] is None:
            v["final"] = None  # model unavailable: keep the rule verdict
        elif v["rule"] == "UNSURE" or v["rule_reason"].startswith("mixed"):
            # The rules had no clear signal (none, or both deletion and negation cues): models decide.
            v["final"] = max(("DELETION", "NON_DELETION"), key=lambda lab: (votes.count(lab), lab == "DELETION"))
        else:
            # A clear rule verdict is overturned only by both models agreeing. A request text is
            # user-controlled input, so a single model fooled by an embedded instruction cannot flip it.
            both = v["llm"] == v.get("judge") and v["llm"] != v["rule"]
            v["final"] = v["llm"] if both else v["rule"]
    return out


def run_agent(engine, requests: list[dict], client: NvidiaClient, workers: int = 4, log=print):
    """Return (results, reviews). `reviews` holds one record per routed case for the reports."""
    votes = intent_votes(requests, client)
    hints: dict[str, dict] = {}
    for r in requests:
        v = votes.get(text_key(r["request_text"]), {})
        if v.get("final") and v["final"] != v["rule"]:
            hints.setdefault(r["case_id"], {})["intent"] = (v["final"] == "DELETION", f"agent-vote:{v['final']}")
    first = {r["case_id"]: engine.audit(r, hints.get(r["case_id"])) for r in requests}
    routed = [r for r in requests if first[r["case_id"]].status != "NOT_APPLICABLE" and needs_review(first[r["case_id"]])]
    log(f"[agent] intent: {sum(1 for v in votes.values() if v['llm'])} texts labelled, "
        f"{sum(1 for v in votes.values() if v.get('judge'))} disputes; investigating {len(routed)} routed cases")

    def work(r):
        try:
            return r["case_id"], investigate(CaseTools(engine, r), client)
        except Exception as exc:  # the rules answer stands for this case
            return r["case_id"], {"decision": None, "hints": {}, "transcript": [{"error": repr(exc)}],
                                  "model": None, "turns": 0}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        investigations = dict(pool.map(work, routed))
    reviews = []
    for r in routed:
        inv = investigations[r["case_id"]]
        if inv["hints"]:
            hints.setdefault(r["case_id"], {}).update(inv["hints"])
        d = inv["decision"] if isinstance(inv["decision"], dict) else {}
        reviews.append({"case_id": r["case_id"], "flags": first[r["case_id"]].flags, "model": inv["model"],
                        "turns": inv["turns"], "verdict": d.get("verdict"), "account": d.get("account"),
                        "accepted_hints": inv["hints"], "concerns": d.get("concerns", []),
                        "tools": [t.get("tool") for t in inv["transcript"] if "tool" in t],
                        "error": next((t["error"] for t in inv["transcript"] if "error" in t), None)})
    results = [engine.audit(r, hints.get(r["case_id"])) if r["case_id"] in hints else first[r["case_id"]]
               for r in requests]
    intent_rows = [{"text_key": k, **v} for k, v in sorted(votes.items())]
    return results, {"intent": intent_rows, "investigations": reviews,
                     "hints": {k: {kk: (list(vv) if isinstance(vv, tuple) else vv) for kk, vv in h.items()}
                               for k, h in sorted(hints.items())}}


def dump(path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
