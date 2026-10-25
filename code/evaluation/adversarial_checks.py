"""Adversarial checks: one targeted test per failure mode raised in external review.

    python3 code/evaluation/adversarial_checks.py

Each check builds the smallest input that triggers the failure mode and asserts the safe
behaviour. They exercise the real engine components (no mocks of the code under test).
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from audit.activity import WorkflowMatcher, attribute_unowned_actions  # noqa: E402
from audit.config import DATASET_DIR  # noqa: E402
from audit.engine import AuditEngine  # noqa: E402
from audit import loaders as _loaders  # noqa: E402,F401
from audit.evidence import text_docs  # noqa: E402
from audit.evidence.media import _state  # noqa: E402
from audit.intent import classify  # noqa: E402
from audit.model import Activity, Identifiers, Observation  # noqa: E402
from audit.policy import assess  # noqa: E402

RULES = None
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))


def obs(rid, system, **kw) -> Observation:
    o = Observation(evidence_id="evidence_x", available_at="2026-09-01T00:00:00Z",
                    observed_at="2026-09-01T00:00:00Z", system_id=system, resource_id=rid, source_kind="test")
    for k, v in kw.items():
        setattr(o, k, v)
    return o


def act(aid, t, etype, rid, result="SUCCESS", details=""):
    return Activity(aid, t, etype, "deletion_worker", "x", rid, result, details or f"Policy action completed for {rid}.")


def main() -> int:
    global RULES
    engine = AuditEngine(DATASET_DIR)
    RULES = engine.rules
    subject = engine.identities.resolve("haruka.s1838@zoho.com")[0]
    other = next(s for s in engine.identities.subjects.values() if s.user_id != subject.user_id and s.ids.phones)

    loaders = _loaders
    # 1. ambiguous workflow: three identical runs, three requests -> ties are recorded, not hidden
    runs = [act(f"a{i}", f"2026-09-01T10:{10 + i}:00Z", "DELETE_RECORD", f"account_99{i}", "FAILED") for i in range(3)]
    reqs = [{"case_id": f"c{i}", "email": f"nobody{i}@example.com", "reported_at": "2026-09-01T11:00:00Z",
             "reported_status": "NOT_STARTED"} for i in range(3)]
    m = WorkflowMatcher(runs, reqs, lambda e: None, {})
    m.break_ties(lambda c, a: 0)
    pure3 = [c for c, t in m.tie_breaks.items() if t["margin"] == 0 and t["candidates"] > 2]
    check("1 ambiguous 3-way tie is recorded as a pure tie", bool(pure3), str(m.tie_breaks))
    flagged = [r for r in loaders.load_requests() if "unresolved_workflow_account" in engine.audit(r).flags]
    leaked = []
    for r in flagged:
        res = engine.audit(r)
        guess = engine.workflow.account_for(r["case_id"])
        linked = engine.relevant_resources(engine.identities.resolve(r["email"])[0], r["audit_at"])
        if any(s.resource_id == guess for s in res.steps) and guess not in linked:
            leaked.append(r["case_id"])
    check("1 3+-way pure-tie guesses never reach the steps", bool(flagged) and not leaked,
          f"flagged={len(flagged)} leaked={leaked[:5]}")

    # 2. COMPLETE never carries an uncited verification (checked over the full real run)
    uncited = 0
    for r in loaders.load_requests():
        res = engine.audit(r)
        if res.status == "COMPLETE":
            uncited += sum(1 for s in res.steps if not s.evidence_id)
    check("2 no COMPLETE case contains an uncited check", uncited == 0, f"uncited={uncited}")

    # 3. a record carrying another person's phone is not linked through a matching lookup key
    o = obs("search_1", "search_service")
    o.contained = Identifiers(phones=set(other.ids.phones))
    o.lookup = Identifiers(emails=set(subject.ids.emails))
    check("3 foreign phone blocks a lookup-key link", not engine._links_subject(subject, o))
    o2 = obs("analytics_1", "analytics_platform")
    o2.contained = Identifiers(hashes={next(iter(other.ids.hashes))})
    o2.lookup = Identifiers(emails=set(subject.ids.emails))
    check("3 foreign email hash blocks a lookup-key link", not engine._links_subject(subject, o2))

    # 4. unknown PII state is not proof of anonymisation / redaction
    a = assess("analytics_1", "analytics_platform", obs("analytics_1", "analytics_platform", exists=True, has_pii=None),
               [obs("analytics_1", "analytics_platform", category="ANALYTICS_PROFILE")], RULES)
    check("4 has_pii=None is not compliant for ANONYMIZE", a is not None and not a.compliant)
    s = assess("support_1", "support_platform", obs("support_1", "support_platform", exists=True, has_pii=None,
               category="SUPPORT_MESSAGE"), [obs("support_1", "support_platform", category="SUPPORT_MESSAGE")], RULES)
    check("4 has_pii=None is not compliant for REDACT", s is not None and not s.compliant)

    # 5. retention: a required retained record must be present; an expired one is no longer retained
    gone = obs("audit_record_1", "security_service", exists=False, category="SECURITY_AUDIT_LOG")
    r5 = assess("audit_record_1", "security_service", gone, [gone], RULES, "2026-09-15T00:00:00Z")
    check("5 missing retained record is a violation", r5 is not None and not r5.compliant
          and r5.verification == "VERIFY_RECORD_PRESENT")
    exp = obs("audit_record_2", "security_service", exists=True, category="SECURITY_AUDIT_LOG",
              fields={"retention_until": "2026-01-01T00:00:00Z"})
    check("5 expired retention is not certified as retained",
          assess("audit_record_2", "security_service", exp, [exp], RULES, "2026-09-15T00:00:00Z") is None)

    # 6. PDFs still parse without Poppler and without the cache
    pdf = next((DATASET_DIR / "evidence" / "documents").glob("delivery_correction_attachment.pdf"))
    with tempfile.TemporaryDirectory() as tmp:
        saved_path, saved_cache = os.environ.get("PATH", ""), text_docs.PDF_CACHE
        os.environ["PATH"] = tmp  # hide pdftotext
        text_docs.PDF_CACHE = Path(tmp) / "pdf"
        try:
            text = text_docs.pdf_text(pdf)
        finally:
            os.environ["PATH"], text_docs.PDF_CACHE = saved_path, saved_cache
    check("6 PDF parses with pdftotext hidden and no cache", "support_001" in text and "priya.raman" in text)

    # 7. intent: access / copy / marketing-only requests and texts with no signal do not authorise deletion
    for text in ("Je voudrais accéder à mes données et recevoir une copie.", "Please stop sending marketing emails.",
                 "Quiero una copia de mis datos.", "Hello, I have a question about my order."):
        check(f"7 not deletion: {text[:40]}", not classify(text)[0])
    check("7 deletion with leftover-copy wording", classify(
        "I deleted this account but the email is still recognized. Please remove any remaining copy of my profile.")[0])

    # 8. workflow actions after a case's audit cutoff are not attributed
    pairs = attribute_unowned_actions(
        [act("x1", "2026-09-01T10:31:41Z", "ANONYMIZE_RECORD", "analytics_77")],
        {"c": ("2026-09-01T10:00:00Z", "2026-09-01T11:00:00Z")}, set())
    check("8 attributed actions carry their event time", ("analytics_77", "2026-09-01T10:31:41Z") in pairs.get("c", set()))
    # inject a future-dated attributed action into a real case and audit it before that time
    req = next(r for r in loaders.load_requests() if engine.workflow.account_for(r["case_id"])
               and "unresolved_workflow_account" not in engine.audit(r).flags)
    saved = engine.run_actions.get(req["case_id"])
    engine.run_actions[req["case_id"]] = set(saved or ()) | {("analytics_future", "2099-01-01T00:00:00Z")}
    try:
        future_in = any(s.resource_id == "analytics_future" for s in engine.audit(req).steps)
    finally:
        engine.run_actions[req["case_id"]] = saved if saved is not None else set()
    check("8 an action after audit_at is not attributed to the case", not future_in)

    # 9. JSON snapshot bundles are not treated as full captures for absence inference
    kinds = {e for (_, _, _, e) in engine.coverage}
    bundle_ids = {o.evidence_id for o in engine.observations if o.source_kind == "snapshot"}
    check("9 absence coverage comes only from SQL captures", not (kinds & bundle_ids))

    # 10. OCR state words respect negation
    check("10 'not blocked' is not read as blocked", _state("restore not blocked").get("restore_allowed") is True)
    check("10 'not running' is not read as running", _state("connector not running").get("enabled") is False)
    check("10 'not deleted' is not read as absent", "exists" not in _state("account not deleted"))

    # R1. organizer ruling: a catalog claim contradicted by the record's own contents is not a link
    def catalog_only(a):
        who = engine.identities.owners(a.mentioned)
        if not who:
            return False
        subj = engine.identities.subjects[next(iter(who))]
        return not any(engine._links_subject(subj, o) for o in engine.by_resource.get(a.resource_id, []))
    link = next(a for a in engine.activities.catalog_links if catalog_only(a))  # the ruling's scenario
    owner = engine.identities.subjects[next(iter(engine.identities.owners(link.mentioned)))]
    stranger = next(x for x in engine.identities.subjects.values() if x.user_id != owner.user_id)
    fake = obs(link.resource_id, engine.by_resource[link.resource_id][0].system_id if engine.by_resource.get(
        link.resource_id) else "object_storage", exists=True)
    fake.available_at = fake.observed_at = link.event_time
    fake.contained = Identifiers(emails={stranger.current_email})
    linked_before = link.resource_id in engine.relevant_resources(owner, "9999-12-31T23:59:59Z")
    engine.by_resource[link.resource_id].append(fake)
    try:
        dropped = link.resource_id not in engine.relevant_resources(owner, "9999-12-31T23:59:59Z")
    finally:
        engine.by_resource[link.resource_id].remove(fake)
    check("R1 contradicted catalog-only claim does not link the record", linked_before and dropped,
          f"{link.resource_id}: linked_before={linked_before} dropped={dropped}")

    # R4. organizer ruling: activity-only legal hold -> future presence check on INCOMPLETE, never cited
    inc = next(r for r in loaders.load_requests() if engine.audit(r).status == "INCOMPLETE"
               and engine.workflow.account_for(r["case_id"]) and "unresolved_workflow_account" not in engine.audit(r).flags)
    saved = engine.run_actions.get(inc["case_id"])
    engine.run_actions[inc["case_id"]] = set(saved or ()) | {("legal_hold_99999", inc["requested_at"])}
    try:
        steps = [s for s in engine.audit(inc).steps if s.resource_id == "legal_hold_99999"]
    finally:
        engine.run_actions[inc["case_id"]] = saved if saved is not None else set()
    check("R4 activity-only legal hold becomes an uncited VERIFY_RECORD_PRESENT",
          [(s.operation, s.evidence_id) for s in steps] == [("VERIFY_RECORD_PRESENT", "")], str(steps))

    failures = [r for r in RESULTS if not r[1]]
    for name, ok, detail in RESULTS:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if not ok and detail else ""))
    print(f"\n{len(RESULTS) - len(failures)}/{len(RESULTS)} adversarial checks passed")
    return len(failures)


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
