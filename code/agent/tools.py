"""Read-only tools the investigator agent uses to examine one case through the audit engine.

Every tool returns compact JSON-serialisable data restricted to what was available at the case's
`audit_at`; nothing here mutates the engine. `submit_decision` ends the loop.
"""
from __future__ import annotations

from audit.engine import AuditEngine
from audit.model import Identifiers

MAX_ITEMS = 40


def _ids(i: Identifiers) -> dict:
    return {k: sorted(getattr(i, k))[:6] for k in ("emails", "phones", "hashes", "user_refs") if getattr(i, k)}


def _obs(o) -> dict:
    d = {"evidence_id": o.evidence_id, "captured_at": o.available_at, "observed_at": o.observed_at,
         "system_id": o.system_id, "source": o.source_kind, "category": o.category, "result": o.result,
         "exists": o.exists, "has_pii": o.has_pii, "enabled": o.enabled, "restore_allowed": o.restore_allowed,
         "record_identifiers": _ids(o.contained), "lookup_identifiers": _ids(o.lookup)}
    return {k: v for k, v in d.items() if v not in (None, "", {}, [])}


def _act(a) -> dict:
    return {"activity_id": a.activity_id, "time": a.event_time, "type": a.event_type,
            "resource_id": a.resource_id, "reported_result": a.reported_result, "details": a.details[:160]}


SCHEMAS = [
    {"type": "function", "function": {
        "name": "workflow_candidates",
        "description": "Deletion-workflow runs ('submitted primary profile' DELETE_RECORD events) that are "
                       "time- and status-compatible with this request, with the label-free run fingerprint "
                       "score, which run the rules engine picked, and the account's own activity.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "subject_evidence",
        "description": "Resources linked to the requester by exact identifier match (current/historical "
                       "emails, phones, email hashes, user reference), with each resource's latest observation "
                       "captured at or before audit_at.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "resource_timeline",
        "description": "All observations and activity events for one resource up to audit_at.",
        "parameters": {"type": "object", "properties": {"resource_id": {"type": "string"}},
                       "required": ["resource_id"]}}},
    {"type": "function", "function": {
        "name": "submit_decision",
        "description": "Finish the investigation with your verdict on the rules engine's answer.",
        "parameters": {"type": "object", "properties": {
            "verdict": {"type": "string", "enum": ["confirm", "revise"],
                        "description": "confirm = the rules answer is supported; revise = a fact below is wrong"},
            "account": {"type": "string",
                        "description": "account resource_id this request's workflow processed, or '' if it "
                                       "cannot be determined from evidence"},
            "account_evidence": {"type": "array", "items": {"type": "string"},
                                 "description": "evidence_id / activity_id values that tie that account to "
                                                "the requester (required when revising the account)"},
            "concerns": {"type": "array", "items": {"type": "string"},
                         "description": "short notes on anything a human reviewer should check"}},
            "required": ["verdict", "account", "concerns"]}}},
]


class CaseTools:
    def __init__(self, engine: AuditEngine, req: dict):
        self.engine, self.req = engine, req
        self.audit_at = req["audit_at"]
        subjects = engine.identities.resolve(req["email"])
        self.subject = subjects[0] if subjects else None
        self.rules = engine.audit(req)
        self.seen_ids: set[str] = set()  # every evidence/activity id a tool has shown the agent

    def brief(self) -> dict:
        s = self.subject
        return {"case_id": self.req["case_id"], "requested_at": self.req["requested_at"],
                "reported_status": self.req["reported_status"], "reported_at": self.req["reported_at"],
                "audit_at": self.audit_at, "request_text": self.req["request_text"],
                "subject": {"user_id": s.user_id, "identifiers": _ids(s.ids)} if s else None,
                "rules_answer": {"status": self.rules.status, "flags": self.rules.flags,
                                 "account": self.engine.workflow.account_for(self.req["case_id"]),
                                 "steps": [st.as_dict(i + 1) for i, st in enumerate(self.rules.steps)]}}

    def call(self, name: str, args: dict):
        fn = {"workflow_candidates": self.workflow_candidates, "subject_evidence": self.subject_evidence,
              "resource_timeline": self.resource_timeline}.get(name)
        if fn is None:
            return {"error": f"unknown tool {name}"}
        try:
            return fn(**(args or {}))
        except TypeError as exc:
            return {"error": f"bad arguments: {exc}"}

    def workflow_candidates(self) -> dict:
        case_id = self.req["case_id"]
        wf = self.engine.workflow
        out = []
        for rid in sorted(wf.initial.get(case_id, ())):
            acts = [a for a in self.engine.activities.by_resource.get(rid, []) if a.event_time <= self.audit_at]
            self.seen_ids |= {a.activity_id for a in acts}
            out.append({"account": rid, "run_time": wf.run_time.get(rid, ""),
                        "fingerprint_score": self.engine.run_score(case_id, rid),
                        "observations": [_obs(o) for o in self.engine.by_resource.get(rid, [])
                                         if o.available_at <= self.audit_at][:8],
                        "activity": [_act(a) for a in acts][:8]})
        for c in out:
            self.seen_ids |= {o["evidence_id"] for o in c["observations"]}
        return {"engine_pick": wf.account_for(case_id), "tie_break": wf.tie_breaks.get(case_id),
                "candidates": out}

    def subject_evidence(self) -> dict:
        if not self.subject:
            return {"resources": []}
        since = self.engine.episode_start(self.subject, self.req["requested_at"])
        rids = sorted(self.engine.relevant_resources(self.subject, self.audit_at, since))
        res = []
        for rid in rids[:MAX_ITEMS]:
            hist = [o for o in self.engine.by_resource.get(rid, []) if o.available_at <= self.audit_at]
            if hist:
                self.seen_ids.add(hist[-1].evidence_id)
                res.append({"resource_id": rid, "observations": len(hist), "latest": _obs(hist[-1])})
        return {"episode_start": since, "resources": res}

    def resource_timeline(self, resource_id: str) -> dict:
        obs = [o for o in self.engine.by_resource.get(resource_id, []) if o.available_at <= self.audit_at]
        acts = [a for a in self.engine.activities.by_resource.get(resource_id, []) if a.event_time <= self.audit_at]
        self.seen_ids |= {o.evidence_id for o in obs} | {a.activity_id for a in acts}
        return {"resource_id": resource_id, "observations": [_obs(o) for o in obs][-MAX_ITEMS:],
                "activity": [_act(a) for a in acts][-MAX_ITEMS:]}

    # ---- gate --------------------------------------------------------------------
    def evidence_ties(self, account: str, cited: list[str]) -> bool:
        """True when a cited, tool-shown item really names both the account and the requester."""
        if not self.subject:
            return False
        for cid in cited:
            if cid not in self.seen_ids:
                continue
            for o in self.engine.by_resource.get(account, []):
                if o.evidence_id == cid and o.available_at <= self.audit_at and self.subject.matches(o.links()):
                    return True
            for a in self.engine.activities.by_resource.get(account, []):
                if a.activity_id == cid and a.event_time <= self.audit_at and self.subject.matches(a.mentioned):
                    return True
        return False
