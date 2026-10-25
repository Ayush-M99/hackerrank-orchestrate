"""Custom evaluation cases: small synthetic datasets that each isolate one trap.

Every case writes a self-contained dataset (identities, audit log, rules, activity,
evidence manifest + files, one request) to a temp directory, runs the real engine on
it, and compares the produced steps with the expected ones.

    python3 code/evaluation/custom_cases.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from audit.config import DATASET_DIR  # noqa: E402
from audit.engine import AuditEngine  # noqa: E402

AUDIT_AT = "2026-09-15T12:00:00Z"
SUBJECT = {"user_id": "user_900", "name": "Test Person", "email": "test.person@example.com",
           "phone": "+44 7700 900900"}


def sha(email: str) -> str:
    return hashlib.sha256(email.lower().encode()).hexdigest()


@dataclass
class Case:
    name: str
    trap: str
    request_text: str
    expected_status: str
    expected: list            # [(operation, resource_id, evidence_id)]
    ledger: list = field(default_factory=list)       # (captured_at, rows) -> one ledger JSON file each
    logs: list = field(default_factory=list)         # (captured_at, lines)
    audit_log: list = field(default_factory=list)    # (field, old, new)
    email: str = SUBJECT["email"]


def ledger_row(system, rid, rtype, result, subject):
    return {"recorded_at": "2026-09-10T09:00:00Z", "system": system, "resource_id": rid,
            "record_type": rtype, "result": result, "subject_reference": subject}


BASE = [ledger_row("account_service", "account_9001", "USER_PROFILE", "NOT_FOUND", SUBJECT["email"]),
        ledger_row("security_service", "audit_record_9001", "SECURITY_AUDIT_LOG", "FOUND", "user_900")]

CASES = [
    Case("clean_complete", "baseline: everything already treated -> COMPLETE with cited checks",
         "Please delete my account.", "COMPLETE",
         [("VERIFY_RECORD_ABSENT", "account_9001", "evidence_01"),
          ("VERIFY_RECORD_PRESENT", "audit_record_9001", "evidence_01")],
         ledger=[("2026-09-10T09:00:00Z", BASE)]),
    Case("later_evidence_trap", "a remaining search entry is only visible in evidence captured AFTER audit_at",
         "Please delete my account.", "COMPLETE",
         [("VERIFY_RECORD_ABSENT", "account_9001", "evidence_01"),
          ("VERIFY_RECORD_PRESENT", "audit_record_9001", "evidence_01")],
         ledger=[("2026-09-10T09:00:00Z", BASE),
                 ("2026-09-20T09:00:00Z", [ledger_row("search_service", "search_9001", "SEARCH_INDEX_ENTRY",
                                                      "FOUND", SUBJECT["email"])])]),
    Case("historical_email_hash", "record carries only the sha256 of an email the user changed away from",
         "Please delete my account.", "INCOMPLETE",
         [("REPORT_EXPOSED_PII", "analytics_9001", "evidence_01"), ("ANONYMIZE_RECORD", "analytics_9001", ""),
          ("VERIFY_RECORD_ABSENT", "account_9001", ""), ("VERIFY_RECORD_PRESENT", "audit_record_9001", ""),
          ("VERIFY_RECORD_ANONYMIZED", "analytics_9001", "")],
         audit_log=[("email", "old.address@example.com", SUBJECT["email"])],
         ledger=[("2026-09-10T09:00:00Z",
                  BASE + [ledger_row("analytics_platform", "analytics_9001", "ANALYTICS_PROFILE", "IDENTIFIABLE",
                                     sha("old.address@example.com"))])]),
    Case("lookalike_decoy", "a search entry for test.person.jr@ must not be attributed to test.person@",
         "Please delete my account.", "COMPLETE",
         [("VERIFY_RECORD_ABSENT", "account_9001", "evidence_01"),
          ("VERIFY_RECORD_PRESENT", "audit_record_9001", "evidence_01")],
         ledger=[("2026-09-10T09:00:00Z",
                  BASE + [ledger_row("search_service", "search_9002", "SEARCH_INDEX_ENTRY", "FOUND",
                                     "test.person.jr@example.com")])]),
    Case("heartbeat_active_flow", "connector state only appears on a heartbeat line joined by trace id",
         "Please delete my account.", "INCOMPLETE",
         [("REPORT_ACTIVE_DATA_FLOW", "data_flow_9001", "evidence_02"), ("DISABLE_DATA_FLOW", "data_flow_9001", ""),
          ("VERIFY_RECORD_ABSENT", "account_9001", ""), ("VERIFY_RECORD_PRESENT", "audit_record_9001", ""),
          ("VERIFY_DATA_FLOW_DISABLED", "data_flow_9001", "")],
         ledger=[("2026-09-10T09:00:00Z", BASE)],
         logs=[("2026-09-12T09:00:00Z", [
             '2026-09-12T08:59:00Z level=DEBUG service=integration_service trace_id=tr-1 '
             'event=connector_config_read_started subject_key="test.person@example.com" attempt=1',
             '2026-09-12T08:59:02Z level=WARN service=integration_service trace_id=tr-1 resource_id=data_flow_9001 '
             'event=connector_heartbeat enabled=true scheduler_registered=true'])]),
    Case("pipe_format_log", "pipe-delimited log: lookup key and search hit joined by the trace column",
         "Please delete my account.", "INCOMPLETE",
         [("REPORT_REMAINING_RECORD", "search_9003", "evidence_02"), ("DELETE_RECORD", "search_9003", ""),
          ("VERIFY_RECORD_ABSENT", "account_9001", ""), ("VERIFY_RECORD_ABSENT", "search_9003", ""),
          ("VERIFY_RECORD_PRESENT", "audit_record_9001", "")],
         ledger=[("2026-09-10T09:00:00Z", BASE)],
         logs=[("2026-09-12T09:00:00Z", [
             '2026-09-12T08:59:00Z | DEBUG | search_service | tr-7 | index_query_started | instance="s-1" '
             'match_key="test.person@example.com" attempt="1"',
             '2026-09-12T08:59:01Z | INFO | search_service | tr-7 | index_query_completed | instance="s-1" '
             'resource_id="search_9003" index="customer_directory_v3" result="hit"'])]),
    Case("partial_retention_periods", "two audit records, only one with a supplied retention period: verify only that one",
         "Please delete my account.", "INCOMPLETE",
         [("REPORT_REMAINING_RECORD", "search_9004", "evidence_02"), ("DELETE_RECORD", "search_9004", ""),
          ("VERIFY_RECORD_ABSENT", "account_9001", ""), ("VERIFY_RECORD_ABSENT", "search_9004", ""),
          ("VERIFY_RECORD_PRESENT", "audit_record_9002", "")],
         ledger=[("2026-09-10T09:00:00Z", BASE)],
         logs=[("2026-09-12T09:00:00Z", [
             '2026-09-12T08:58:00Z level=DEBUG service=security_service trace_id=tr-8 event=audit_record_query_started '
             'subject_ref="user_900"',
             '2026-09-12T08:58:01Z level=INFO service=security_service trace_id=tr-8 resource_id=audit_record_9002 '
             'event=audit_record_read_completed rows=1 retention_until=2034-09-30T23:59:59Z',
             '2026-09-12T08:59:00Z level=DEBUG service=search_service trace_id=tr-9 event=index_query_started '
             'match_key="test.person@example.com"',
             '2026-09-12T08:59:01Z level=INFO service=search_service trace_id=tr-9 resource_id=search_9004 '
             'event=index_query_completed result=hit'])]),
    Case("restore_before_delete", "restorable backup + remaining export: block restore is ordered before delete",
         "Please erase my account and anything that could bring it back.", "INCOMPLETE",
         [("REPORT_REMAINING_RECORD", "export_9001", "evidence_01"), ("REPORT_RESTORE_RISK", "backup_9001", "evidence_01"),
          ("BLOCK_RESTORE", "backup_9001", ""), ("DELETE_RECORD", "export_9001", ""),
          ("VERIFY_RECORD_ABSENT", "account_9001", ""), ("VERIFY_RECORD_ABSENT", "export_9001", ""),
          ("VERIFY_RECORD_PRESENT", "audit_record_9001", ""), ("VERIFY_RESTORE_BLOCKED", "backup_9001", "")],
         ledger=[("2026-09-10T09:00:00Z",
                  BASE + [ledger_row("export_service", "export_9001", "USER_EXPORT", "FOUND", SUBJECT["email"]),
                          ledger_row("backup_service", "backup_9001", "BACKUP_ARCHIVE", "ACTIVE", "user_900")])]),
    Case("tombstone_with_pii", "deleted-account tombstone still shows the email: redact, keep the reference",
         "Please delete my account; keep only the internal reference you need.", "INCOMPLETE",
         [("REPORT_EXPOSED_PII", "tombstone_9001", "evidence_01"), ("REDACT_RECORD", "tombstone_9001", ""),
          ("VERIFY_RECORD_ABSENT", "account_9001", ""), ("VERIFY_RECORD_PRESENT", "audit_record_9001", ""),
          ("VERIFY_RECORD_REDACTED", "tombstone_9001", "")],
         ledger=[("2026-09-10T09:00:00Z",
                  BASE + [ledger_row("identity_service", "tombstone_9001", "ACCOUNT_TOMBSTONE", "IDENTIFIABLE",
                                     SUBJECT["email"])])]),
    Case("non_deletion_other_language", "Spanish request to change the phone number -> NOT_APPLICABLE",
         "Por favor, cambien mi número de teléfono. No quiero cerrar la cuenta, quiero seguir usando el servicio.",
         "NOT_APPLICABLE", [], ledger=[("2026-09-10T09:00:00Z", BASE)]),
]


def build_dataset(case: Case, root: Path) -> None:
    (root / "evidence" / "records").mkdir(parents=True)
    (root / "evidence" / "logs").mkdir(parents=True)
    shutil.copy(DATASET_DIR / "deletion_rules.csv", root / "deletion_rules.csv")

    def write(name, header, rows):
        with open(root / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)

    write("user_identities.csv", ["user_id", "name", "email", "phone", "email_hash", "updated_at"],
          [[SUBJECT["user_id"], SUBJECT["name"], SUBJECT["email"], SUBJECT["phone"], sha(SUBJECT["email"]),
            "2026-01-01T00:00:00Z"]])
    write("user_audit_log.csv", ["audit_id", "user_id", "event_time", "field_name", "old_value", "new_value"],
          [[f"audit_{i + 1:02d}", SUBJECT["user_id"], "2026-02-01T00:00:00Z", f, o, n]
           for i, (f, o, n) in enumerate(case.audit_log)])
    write("system_activity.csv", ["activity_id", "event_time", "event_type", "source_system", "target_system",
                                  "resource_id", "reported_result", "details"], [])
    manifest, n = [], 0
    for captured, rows in case.ledger:
        n += 1
        rel = f"evidence/records/ledger_{n}.json"
        (root / rel).write_text(json.dumps({"exported_at": captured, "records": rows}), encoding="utf-8")
        manifest.append([f"evidence_{n:02d}", rel, "test_ledger", captured])
    for captured, lines in case.logs:
        n += 1
        rel = f"evidence/logs/trace_{n}.log"
        (root / rel).write_text("\n".join(lines) + "\n", encoding="utf-8")
        manifest.append([f"evidence_{n:02d}", rel, "test_logs", captured])
    write("evidence_files.csv", ["file_id", "file_path", "origin", "captured_at"], manifest)
    write("deletion_requests.csv", ["case_id", "email", "requested_at", "reported_status", "reported_at",
                                    "audit_at", "request_text"],
          [["case_custom", case.email, "2026-09-01T12:00:00Z", "COMPLETE", "2026-09-02T12:00:00Z", AUDIT_AT,
            case.request_text]])


def run_case(case: Case) -> tuple[bool, str, list]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        build_dataset(case, root)
        engine = AuditEngine(root)
        from audit.loaders import load_requests
        result = engine.audit(load_requests("deletion_requests.csv", root)[0])
    got = [(s.operation, s.resource_id, s.evidence_id) for s in result.steps]
    ok = result.status == case.expected_status and got == case.expected
    return ok, result.status, got


def main() -> int:
    failures = 0
    for case in CASES:
        ok, status, got = run_case(case)
        failures += not ok
        print(f"[{'PASS' if ok else 'FAIL'}] {case.name:30} {status:15} {case.trap}")
        if not ok:
            print(f"        expected {case.expected_status} {case.expected}\n        got      {status} {got}")
    print(f"\n{len(CASES) - failures}/{len(CASES)} custom cases passed")
    return failures


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
