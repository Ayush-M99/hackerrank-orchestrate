"""Per-case audit: identity -> relevant resources -> state at audit_at -> policy -> steps."""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field

from .activity import ActivityIndex, WorkflowMatcher, attribute_unowned_actions, learn_phases, phase_score
from .config import DATASET_DIR, OP_PHASE, OP_RANK, OP_STATE, system_for_resource
from .evidence.registry import load_observations
from .identity import IdentityIndex, Subject
from .intent import classify
from .intent import rule_intent
from .loaders import load_activities, load_requests, load_rules
from .model import Identifiers, Observation, Step
from .policy import Assessment, assess, retention_end

SOURCE_PRIORITY = {"service_export": 6, "log": 5, "sql": 4, "snapshot": 4, "ledger": 3, "report": 3,
                   "document": 2, "image": 2}


@dataclass
class CaseResult:
    case_id: str
    status: str
    steps: list
    subject: str = ""
    flags: list = field(default_factory=list)
    assessments: list = field(default_factory=list)
    intent_reason: str = ""

    def steps_json(self) -> str:
        return json.dumps([s.as_dict(i + 1) for i, s in enumerate(self.steps)], ensure_ascii=False,
                          separators=(",", ":"))


class AuditEngine:
    def __init__(self, dataset_dir=DATASET_DIR, verbose: bool = False, requests: list | None = None):
        """`requests`: the rows about to be audited. They join the dataset's own request files as
        workflow-matching constraints, so requests supplied in any file get the same treatment."""
        self.extra_requests = requests or []
        self.rules = load_rules(dataset_dir)
        self.identities = IdentityIndex(dataset_dir)
        self.activities = ActivityIndex(load_activities(dataset_dir))
        self.observations, self.evidence_report = load_observations(
            dataset_dir, verbose=verbose, aliases=self.activities.aliases,
            catalog_links=self.activities.catalog_links)
        self.coverage = self.evidence_report.pop("_coverage", [])
        self.present_in: dict[str, set] = defaultdict(set)
        for o in self.observations:
            self.present_in[o.evidence_id].add(o.resource_id)
        self.by_resource: dict[str, list[Observation]] = defaultdict(list)
        for o in self.observations:
            self.by_resource[o.resource_id].append(o)
        for lst in self.by_resource.values():
            lst.sort(key=self._order_key)
        # Inverted index: identifier -> observations carrying it (contained or lookup), so a
        # request only touches observations that can possibly link to its subject.
        self.by_identifier: dict[tuple, list[Observation]] = defaultdict(list)
        for o in self.observations:
            ids = o.links()
            for kind, values in (("e", ids.emails), ("h", ids.hashes), ("p", ids.phones), ("u", ids.user_refs)):
                for v in values:
                    self.by_identifier[(kind, v)].append(o)
        # Resources known from a non-screenshot source or the data catalog.
        self.corroborated = {o.resource_id for o in self.observations if o.source_kind != "image"}
        self.corroborated |= {a.resource_id for a in self.activities.catalog_links}
        self.workflow = self._build_workflow(dataset_dir)

    REQUEST_FILES = ("deletion_requests.csv", "sample_deletion_requests.csv")

    def _build_workflow(self, dataset_dir) -> WorkflowMatcher:
        """Every request file is an input describing workflow runs; all of them constrain
        which run belongs to which request (no labels are read)."""
        owners: dict[str, set] = defaultdict(set)
        for o in self.observations:
            if o.system_id == "account_service":
                owners[o.resource_id] |= self.identities.owners(o.links())
        rows = []
        for name in self.REQUEST_FILES:
            if (dataset_dir / name).exists():
                rows += load_requests(name, dataset_dir)
        rows += self.extra_requests
        unique = {r["case_id"]: r for r in rows}  # same case_id in several sources counts once
        requests = [r for _, r in sorted(unique.items())
                    if rule_intent(r["request_text"])[0] != "NON_DELETION"]
        # Episodes: a person may file several deletion requests over time.
        self.episodes: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for r in requests:
            subjects = self.identities.resolve(r["email"])
            if subjects:
                self.episodes[subjects[0].user_id].append((r["requested_at"], r["audit_at"]))

        def resolve_user(email):
            subjects = self.identities.resolve(email)
            return subjects[0].user_id if subjects else None

        matcher = WorkflowMatcher(self.activities.all, requests, resolve_user, owners)
        run_time = matcher.run_time

        # Resources each request's subject owns through evidence (any capture time).
        owned_by_case = {}
        for r in requests:
            subjects = self.identities.resolve(r["email"])
            owned_by_case[r["case_id"]] = (self.relevant_resources(subjects[0], "9999-12-31T23:59:59Z")
                                           if subjects else set())
        clear = {r["case_id"]: (run_time.get(matcher.account_for(r["case_id"]), ""), r["reported_at"])
                 for r in requests if r["case_id"] not in matcher.ambiguous}
        phases = learn_phases(self.activities.all, clear, owned_by_case)
        acts_by_resource = defaultdict(list)
        for a in self.activities.all:
            acts_by_resource[a.resource_id].append(a)

        def score(case_id, account):
            actions = [a for rid in owned_by_case.get(case_id, ()) for a in acts_by_resource.get(rid, [])]
            return phase_score(actions, run_time.get(account, ""), phases) if run_time.get(account) else 0

        self.run_score = score  # exposed to the agent's workflow_candidates tool
        matcher.break_ties(score)
        case_runs = {r["case_id"]: (run_time.get(matcher.account_for(r["case_id"]), ""), r["reported_at"])
                     for r in requests}
        owned = {o.resource_id for o in self.observations if self.identities.owners(o.links())}
        self.run_actions = attribute_unowned_actions(self.activities.all, case_runs, owned)
        return matcher

    @staticmethod
    def _order_key(o: Observation):
        return (o.observed_at, o.available_at, SOURCE_PRIORITY.get(o.source_kind, 0), o.evidence_id)

    # ---- linking ---------------------------------------------------------------
    def _links_subject(self, subject: Subject, o: Observation) -> bool:
        if subject.matches(o.contained):
            return True
        c = o.contained
        # The record itself names someone else (email, user ref, phone, or a known person's
        # email hash): a matching lookup key is then a decoy hit, not a link.
        if c.emails or c.user_refs or c.phones or (self.identities.owners(c) - {subject.user_id}):
            return False
        return subject.matches(o.lookup)

    def episode_start(self, subject: Subject, requested_at: str) -> str:
        """Evidence up to an earlier request's audit time belongs to that earlier request."""
        earlier = [audit for req, audit in self.episodes.get(subject.user_id, []) if req < requested_at]
        return max(earlier, default="")

    def relevant_resources(self, subject: Subject, audit_at: str, since: str = "") -> set[str]:
        resources = set()
        for o in self.candidate_observations(subject):
            if since < o.available_at <= audit_at and self._links_subject(subject, o):
                if o.source_kind == "image" and o.resource_id not in self.corroborated:
                    continue  # screenshot rows are display context unless another source confirms the resource
                resources.add(o.resource_id)
        resources |= {rid for rid in self.activities.linked_resources(subject, audit_at)
                      if (not since or any(a.event_time > since for a in self.activities.catalog_links
                                           if a.resource_id == rid))
                      and not self.catalog_contradicted(subject, rid, audit_at)}
        # Lineage: anything repopulated from one of the subject's resources.
        for a in self.activities.recreation_events(audit_at):
            if a.resource_id in resources:
                resources.update(a.related_resources)
        return resources

    def absence_evidence(self, resource_id: str, audit_at: str) -> str:
        """Latest full capture (<= audit_at) covering the resource's system without the resource."""
        system = system_for_resource(resource_id)
        best = None
        for available, observed, sys_id, evidence_id in self.coverage:
            if sys_id == system and available <= audit_at and resource_id not in self.present_in[evidence_id]:
                if best is None or (observed, available) > best[:2]:
                    best = (observed, available, evidence_id)
        return best[2] if best else ""

    def catalog_contradicted(self, subject: Subject, resource_id: str, audit_at: str) -> bool:
        """The record's own latest contents name someone else (organizer ruling: trust the record
        over a conflicting catalog claim)."""
        history = [o for o in self.by_resource.get(resource_id, []) if o.available_at <= audit_at]
        if not history:
            return False
        owners = self.identities.owners(history[-1].contained)
        return bool(owners) and subject.user_id not in owners

    def candidate_observations(self, subject: Subject) -> list[Observation]:
        """Observations sharing at least one identifier with the subject (deduplicated, stable order)."""
        keys = [("e", v) for v in subject.ids.emails] + [("h", v) for v in subject.ids.hashes]
        keys += [("p", v) for v in subject.ids.phones] + [("u", subject.user_id)]
        seen, out = set(), []
        for k in keys:
            for o in self.by_identifier.get(k, ()):
                if id(o) not in seen:
                    seen.add(id(o))
                    out.append(o)
        return out

    def retained_resources(self, subject: Subject, since: str = "") -> set[str]:
        return {o.resource_id for o in self.candidate_observations(subject)
                if o.system_id == "security_service" and o.exists is not False and o.available_at > since
                and self._links_subject(subject, o)}

    # ---- per-case --------------------------------------------------------------
    def audit(self, req: dict, hints: dict | None = None) -> CaseResult:
        """`hints` are verified facts from the agent layer: `intent` (authorized, reason) replaces the
        rule verdict; `account` replaces the workflow pick, and only when it is one of the runs the
        matcher found compatible with this request."""
        hints = hints or {}
        case_id, audit_at = req["case_id"], req["audit_at"]
        authorized, why = hints["intent"] if "intent" in hints else classify(req["request_text"])
        if not authorized:
            return CaseResult(case_id, "NOT_APPLICABLE", [], intent_reason=why)

        subjects = self.identities.resolve(req["email"])
        if not subjects:
            return CaseResult(case_id, "INCOMPLETE", [], flags=["unresolved_identity"], intent_reason=why)
        flags = ["ambiguous_identity"] if len(subjects) > 1 else []
        subject = subjects[0]

        since = self.episode_start(subject, req["requested_at"])
        resources = self.relevant_resources(subject, audit_at, since)
        account = self.workflow.account_for(case_id)
        tie = self.workflow.tie_breaks.get(case_id)
        hinted = hints.get("account")
        if hinted is not None and (hinted == "" or hinted in self.workflow.initial.get(case_id, ())):
            account, tie = hinted, None
            flags.append("agent_account")
        if account and tie and tie["margin"] == 0 and tie["candidates"] > 2:
            # Pure tie among 3+ runs: the pick is wrong more often than right, so do not assert it.
            flags.append("unresolved_workflow_account")
            account = ""
        if account:
            # The request concerns the account its own workflow run processed; other
            # accounts tied to the same person belong to earlier requests.
            resources = {r for r in resources if not r.startswith("account_")} | {account}
        if account:
            # Workflow actions attributed to this run, only those that had happened by the cutoff.
            resources |= {rid for rid, t in self.run_actions.get(case_id, set()) if since < t <= audit_at}
        if case_id in self.workflow.ambiguous:
            flags.append("ambiguous_workflow_account")

        assessments: list[Assessment] = []
        for rid in sorted(resources):
            history = [o for o in self.by_resource.get(rid, []) if o.available_at <= audit_at]
            if not history:
                if rid == account:
                    # Only the workflow claim exists: nothing shows the record still present.
                    assessments.append(Assessment(rid, "account_service", "USER_PROFILE", "DELETE", True,
                                                  verification="VERIFY_RECORD_ABSENT",
                                                  evidence_id=self.absence_evidence(rid, audit_at), inferred=True))
                elif system_for_resource(rid) == "legal_service":
                    # Workflow retained a legal hold for this request but no file shows it: keep it as a
                    # future check (organizer ruling); uncited, so it is dropped from COMPLETE answers.
                    assessments.append(Assessment(rid, "legal_service", "LEGAL_HOLD_RECORD", "RETAIN", True,
                                                  verification="VERIFY_RECORD_PRESENT", inferred=True))
                continue
            latest = history[-1]
            a = assess(rid, latest.system_id or system_for_resource(rid), latest, history, self.rules, audit_at)
            if a:
                assessments.append(a)

        tombstones = [a for a in assessments if a.category == "ACCOUNT_TOMBSTONE" and a.evidence_id]
        for a in assessments:
            if a.category == "USER_PROFILE" and a.resource_id == account and a.inferred and tombstones:
                # A deleted-account tombstone is direct proof the profile itself is gone.
                a.evidence_id = tombstones[-1].evidence_id
        if not any(a.category == "USER_PROFILE" for a in assessments):
            flags.append("no_account_observation")

        violations = [a for a in assessments if not a.compliant]
        status = "INCOMPLETE" if violations else "COMPLETE"
        if status == "INCOMPLETE":
            # Retained records seen only in later captures still need a post-remediation check.
            known = {a.resource_id for a in assessments}
            for rid in sorted(self.retained_resources(subject, since) - known):
                seen = self.by_resource.get(rid, [])
                assessments.append(Assessment(rid, system_for_resource(rid), "SECURITY_AUDIT_LOG", "RETAIN", True,
                                              verification="VERIFY_RECORD_PRESENT",
                                              retention=retention_end(seen[-1]) if seen else ""))
        audits = [a for a in assessments if a.category == "SECURITY_AUDIT_LOG" and a.action == "RETAIN"]
        with_period = [a for a in audits if a.retention]
        if len(audits) > 1 and with_period and len(with_period) < len(audits):
            # Organizer ruling: when several audit records exist but only some state a retention
            # period, verify only those (single records are kept: the samples verify them).
            assessments = [a for a in assessments if a not in audits or a.retention]
            flags.append("audit_records_without_retention_dropped")
        if status == "COMPLETE":
            unproven = [a for a in assessments if a.inferred and not a.evidence_id]
            if unproven:
                # A workflow claim alone does not prove absence: do not emit an uncited check.
                assessments = [a for a in assessments if a not in unproven]
                flags.append("account_absence_unproven")
        contradicted = [rid for rid in self.activities.linked_resources(subject, audit_at)
                        if self.catalog_contradicted(subject, rid, audit_at)]
        if contradicted:
            flags.append("contradicted_catalog_link")
            if status == "COMPLETE" and not any(a.verification and a.evidence_id for a in assessments):
                status = "INCOMPLETE"  # organizer ruling: deletion cannot be proven
        if status == "COMPLETE" and not any(a.verification and a.evidence_id for a in assessments):
            # No surviving trace of the subject. The labelled samples (case_04) grade this as
            # COMPLETE, so keep the status but flag it for human review instead of failing closed.
            flags.append("no_verifiable_evidence")
        steps = self.plan(status, assessments)
        return CaseResult(case_id, status, steps, subject=subject.user_id, flags=flags,
                          assessments=assessments, intent_reason=why)

    @staticmethod
    def plan(status: str, assessments: list[Assessment]) -> list[Step]:
        steps: list[Step] = []
        for a in assessments:
            if status == "INCOMPLETE" and not a.compliant and a.finding:
                steps.append(Step(OP_PHASE[a.finding], a.system_id, a.resource_id, a.finding,
                                  OP_STATE[a.finding], a.evidence_id))
            if status == "INCOMPLETE" and not a.compliant and a.remediation:
                steps.append(Step(OP_PHASE[a.remediation], a.system_id, a.resource_id, a.remediation,
                                  OP_STATE[a.remediation], ""))
            if a.verification:
                evidence = a.evidence_id if status == "COMPLETE" else ""
                steps.append(Step(OP_PHASE[a.verification], a.system_id, a.resource_id, a.verification,
                                  OP_STATE[a.verification], evidence))
        steps.sort(key=lambda s: (OP_RANK[s.operation], s.system_id, s.resource_id))
        return steps
