"""Tool-use loop: the agent investigates one routed case and returns verified facts."""
from __future__ import annotations

import json
from pathlib import Path

from .llm import AGENT_MODELS, LLMUnavailable, NvidiaClient, parse_json
from .tools import SCHEMAS, CaseTools

PROMPT = (Path(__file__).resolve().parents[1] / "prompts" / "investigate.md").read_text(encoding="utf-8")
MAX_TURNS = 8

# Flags that route a case to the investigator: places where the rules engine had to choose.
ROUTE_FLAGS = {"unresolved_workflow_account", "ambiguous_workflow_account", "no_account_observation",
               "no_verifiable_evidence", "contradicted_catalog_link", "ambiguous_identity",
               "account_absence_unproven"}


def needs_review(result) -> bool:
    return bool(ROUTE_FLAGS & set(result.flags))


def investigate(tools: CaseTools, client: NvidiaClient, models=AGENT_MODELS) -> dict:
    """Return {"decision", "hints", "transcript", "model", "turns"}; hints are gated facts only."""
    messages = [{"role": "system", "content": PROMPT},
                {"role": "user", "content": json.dumps(tools.brief(), ensure_ascii=False)}]
    transcript, decision, model = [], None, None
    for turn in range(MAX_TURNS):
        force = turn == MAX_TURNS - 1
        choice = {"type": "function", "function": {"name": "submit_decision"}} if force else "auto"
        try:
            # Stay on the model that answered so far; if it fails mid-case, the others take over
            # (all speak the same OpenAI tool-call format, so the conversation carries over).
            order = list(models) if model is None else [model] + [m for m in models if m != model]
            resp = client.chat(order, messages, tools=SCHEMAS,
                               tool_choice=choice, max_tokens=2048)
        except LLMUnavailable as exc:
            transcript.append({"error": str(exc)})
            break
        model = resp["model"]
        msg = resp["message"]
        calls = msg.get("tool_calls") or []
        messages.append({"role": "assistant", "content": msg.get("content") or "", **({"tool_calls": calls} if calls else {})})
        if not calls:
            decision = parse_json(msg.get("content", ""))  # some models answer in text
            if isinstance(decision, dict) and "verdict" in decision:
                break
            messages.append({"role": "user", "content": "Call a tool, or call submit_decision to finish."})
            continue
        done = False
        for c in calls:
            name = c.get("function", {}).get("name", "")
            try:
                args = json.loads(c.get("function", {}).get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            transcript.append({"tool": name, "args": args})
            if name == "submit_decision":
                decision, done = args, True
                break
            result = tools.call(name, args)
            messages.append({"role": "tool", "tool_call_id": c.get("id", name),
                             "content": json.dumps(result, ensure_ascii=False)[:12000]})
        if done:
            break
    return {"decision": decision, "hints": gate(tools, decision), "transcript": transcript,
            "model": model, "turns": len([t for t in transcript if "tool" in t])}


def gate(tools: CaseTools, decision) -> dict:
    """Turn the agent's verdict into engine hints. An account revision is accepted only if the agent
    cites a tool-shown observation/activity that names both that account and the requester."""
    if not isinstance(decision, dict) or decision.get("verdict") != "revise":
        return {}
    case_id = tools.req["case_id"]
    account = str(decision.get("account") or "")
    current = tools.engine.workflow.account_for(case_id)
    if account and account != current and account in tools.engine.workflow.initial.get(case_id, ()):
        if tools.evidence_ties(account, [str(x) for x in decision.get("account_evidence") or []]):
            return {"account": account}
    return {}
