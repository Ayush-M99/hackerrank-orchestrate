"""Interpret system_activity.csv. Results are claims; only catalog links, request
classifications and recreation signals (sync/restore repopulation, live checks)
are used as facts about relationships."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta

from .model import Activity

ALIAS_RE = re.compile(r"(?:linked|confirmed)\s+(\S+)\s+\(([^)]+)\)")
ONLY_OWNER_RE = re.compile(r"belongs only to", re.I)


class ActivityIndex:
    def __init__(self, activities: list[Activity]):
        self.all = activities
        self.by_resource: dict[str, list[Activity]] = defaultdict(list)
        self.aliases: dict[str, str] = {}
        self.catalog_links: list[Activity] = []
        self.sole_owner: set[str] = set()
        self.non_deletion_accounts: dict[str, Activity] = {}
        for a in activities:
            self.by_resource[a.resource_id].append(a)
            for rel in a.related_resources:
                self.by_resource[rel].append(a)
            if a.event_type == "LINK_RESOURCE_IDENTITY":
                self.catalog_links.append(a)
                m = ALIAS_RE.search(a.details)
                if m and m.group(2) != m.group(1):
                    self.aliases[m.group(2)] = m.group(1)
                if ONLY_OWNER_RE.search(a.details):
                    self.sole_owner.add(a.resource_id)
            if a.event_type == "CLASSIFY_REQUEST" and "non-deletion" in a.details:
                self.non_deletion_accounts[a.resource_id] = a
        for lst in self.by_resource.values():
            lst.sort(key=lambda a: (a.event_time, a.activity_id))

    def linked_resources(self, subject, before: str) -> set[str]:
        """Resources the data catalog ties to the subject (by email or user ref)."""
        out = set()
        for a in self.catalog_links:
            if a.event_time <= before and subject.matches(a.mentioned):
                out.add(a.resource_id)
        return out

    def recreation_events(self, before: str) -> list[Activity]:
        return [a for a in self.all if a.event_time <= before and a.event_type in ("SYNC_RECORD", "RESTORE_BACKUP")
                and "repopulated" in a.details]

    def history(self, resource_id: str, before: str) -> list[Activity]:
        return [a for a in self.by_resource.get(resource_id, []) if a.event_time <= before]


# The deletion workflow reports its claim shortly after it submits the account deletion,
# and the claim mirrors the run's own result.
STATUS_RESULT = {"COMPLETE": "SUCCESS", "PARTIALLY_COMPLETE": "PARTIAL", "NOT_STARTED": "FAILED"}
RUN_WINDOW_BEFORE = timedelta(minutes=90)
RUN_WINDOW_AFTER = timedelta(minutes=15)


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class WorkflowMatcher:
    """Assign each deletion request the account its workflow run processed.

    Constraints, applied in order: the run happened just before `reported_at`;
    an account whose evidence names another person is not a candidate; an account
    whose evidence names this person wins; the run's result matches the reported
    status; and each run belongs to at most one request (propagated to a fixpoint).
    Remaining ties are left for `break_ties` and recorded in `ambiguous`.
    """

    def __init__(self, activities: list[Activity], requests: list[dict], resolve_user, owners: dict):
        runs = [a for a in activities if a.event_type == "DELETE_RECORD" and a.resource_id.startswith("account_")]
        self.candidates: dict[str, set[str]] = {}
        self.ambiguous: set[str] = set()
        run_time = {a.resource_id: a.event_time for a in runs}
        for r in requests:
            user = resolve_user(r["email"])
            rep = _ts(r["reported_at"])
            near = [a for a in runs if rep - RUN_WINDOW_BEFORE <= _ts(a.event_time) <= rep + RUN_WINDOW_AFTER]
            mine = {a.resource_id for a in near if user and user in owners.get(a.resource_id, ())}
            if mine:
                self.candidates[r["case_id"]] = mine
                continue
            free = [a for a in near if not owners.get(a.resource_id)]
            want = STATUS_RESULT.get(r["reported_status"])
            compatible = {a.resource_id for a in free if a.reported_result == want}
            self.candidates[r["case_id"]] = compatible or {a.resource_id for a in free}
        self.run_time = run_time
        self._propagate()
        self.initial = {c: set(v) for c, v in self.candidates.items()}  # before any tie-breaking
        self.ambiguous = {c for c, cands in self.candidates.items() if len(cands) > 1}
        self.tie_breaks: dict[str, dict] = {}

    def break_ties(self, score) -> None:
        """Resolve remaining ties one request at a time: highest `score(case, account)`
        first (run-fingerprint agreement), then earliest run; each account is used once."""
        while True:
            open_cases = sorted(c for c, cands in self.candidates.items() if len(cands) > 1)
            if not open_cases:
                return
            best = None
            for case_id in open_cases:
                for rid in self.candidates[case_id]:
                    key = (-score(case_id, rid), self.run_time.get(rid, ""), case_id, rid)
                    if best is None or key < best[0]:
                        best = (key, case_id, rid)
            _, case_id, rid = best
            scores = sorted((score(case_id, c) for c in self.candidates[case_id]), reverse=True)
            # How the tie was broken: by a fingerprint margin, or by order alone among k candidates.
            self.tie_breaks[case_id] = {"candidates": len(scores), "best": scores[0],
                                        "margin": scores[0] - (scores[1] if len(scores) > 1 else 0)}
            self.candidates[case_id] = {rid}
            for other in open_cases:
                if other != case_id and rid in self.candidates[other] and len(self.candidates[other]) > 1:
                    self.candidates[other].discard(rid)
            self._propagate()

    def _propagate(self) -> None:
        changed = True
        while changed:
            changed = False
            owner = {}
            for case_id, cands in self.candidates.items():
                if len(cands) == 1:
                    owner.setdefault(next(iter(cands)), case_id)
            for case_id, cands in self.candidates.items():
                if len(cands) > 1:
                    kept = {c for c in cands if owner.get(c, case_id) == case_id}
                    if kept and kept != cands:
                        self.candidates[case_id] = kept
                        changed = True

    def account_for(self, case_id: str) -> str:
        cands = self.candidates.get(case_id) or set()
        return next(iter(cands)) if cands else ""


ACTION_TYPES = ("ANONYMIZE_RECORD", "REDACT_RECORD", "DISABLE_DATA_FLOW", "BLOCK_RESTORE", "DELETE_RECORD",
                "RETAIN_RECORD")


def attribute_unowned_actions(activities: list[Activity], case_runs: dict, owned: set[str],
                              tolerance: int = 1) -> dict[str, set[tuple[str, str]]]:
    """Attribute workflow actions whose resource no evidence ties to anyone.

    `case_runs` maps case_id -> (account run time, reported_at). A run issues its
    later actions at a fixed sub-minute phase relative to its account submission.
    For each action type the phase is estimated without labels as the mode of
    (action - run) mod 60s over all time-feasible (action, run) pairs: wrong pairings
    spread uniformly, the true phase piles up. An action is attributed only when
    the closest phase match among feasible runs is unique. Returns case_id -> {(resource_id,
    event_time)} so callers can drop actions that happen after a case's audit cutoff.
    """
    runs = {c: (_ts(t), _ts(rep)) for c, (t, rep) in case_runs.items() if t}
    pending = [a for a in activities if a.event_type in ACTION_TYPES and not a.resource_id.startswith("account_")
               and a.resource_id not in owned]
    feasible: dict[str, list[tuple[str, int]]] = {}
    hist: dict[str, list[int]] = defaultdict(lambda: [0] * 60)
    for a in pending:
        t = _ts(a.event_time)
        pairs = []
        for case_id, (run_t, rep) in runs.items():
            if run_t < t <= rep + RUN_WINDOW_AFTER:
                residue = int((t - run_t).total_seconds()) % 60
                pairs.append((case_id, residue))
                hist[a.event_type][residue] += 1
        feasible[a.activity_id] = pairs
    phase = {}
    for etype, h in hist.items():
        smoothed = [sum(h[(r + d) % 60] for d in range(-tolerance, tolerance + 1)) for r in range(60)]
        phase[etype] = max(range(60), key=lambda r: (smoothed[r], -r))
    out: dict[str, set[str]] = defaultdict(set)
    for a in pending:
        p = phase.get(a.event_type)
        if p is None:
            continue
        dist = {c: min((r - p) % 60, (p - r) % 60) for c, r in feasible[a.activity_id]}
        hits = [c for c, d in dist.items() if d <= tolerance]
        best = min((dist[c] for c in hits), default=None)
        closest = [c for c in hits if dist[c] == best]
        if len(closest) == 1:
            out[closest[0]].add((a.resource_id, a.event_time))
    return out


def learn_phases(activities: list[Activity], runs: dict, owned_by_case: dict, types=ACTION_TYPES) -> dict:
    """Sub-minute phase of each action type relative to its run, from runs whose
    account assignment is unambiguous and whose actions are tied to the subject by evidence."""
    hist: dict[str, list[int]] = defaultdict(lambda: [0] * 60)
    by_resource = defaultdict(list)
    for a in activities:
        if a.event_type in types and not a.resource_id.startswith("account_"):
            by_resource[a.resource_id].append(a)
    for case_id, (run_t, rep) in runs.items():
        if not run_t:
            continue
        rt, rp = _ts(run_t), _ts(rep)
        for rid in owned_by_case.get(case_id, ()):
            for a in by_resource.get(rid, []):
                t = _ts(a.event_time)
                if rt < t <= rp + RUN_WINDOW_AFTER:
                    hist[a.event_type][int((t - rt).total_seconds()) % 60] += 1
    return {etype: max(range(60), key=lambda r: (h[r], -r)) for etype, h in hist.items() if sum(h) >= 5}


def phase_score(actions: list[Activity], run_t: str, phases: dict, tolerance: int = 1) -> int:
    rt = _ts(run_t)
    score = 0
    for a in actions:
        p = phases.get(a.event_type)
        t = _ts(a.event_time)
        if p is None or t <= rt:
            continue
        r = int((t - rt).total_seconds()) % 60
        score += min((r - p) % 60, (p - r) % 60) <= tolerance
    return score
