"""Paths, constants and the canonical ordering contract from problem_statement.md."""
from __future__ import annotations

import os
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CODE_DIR.parent
DATASET_DIR = Path(os.environ.get("AUDIT_DATASET_DIR", REPO_ROOT / "dataset"))
OUTPUT_PATH = REPO_ROOT / "output.csv"
CACHE_DIR = CODE_DIR / "cache"
PROMPTS_DIR = CODE_DIR / "prompts"

PHASES = ("FINDING", "REMEDIATION", "VERIFICATION")

# Operation order inside each phase, exactly as listed in the spec table.
OPERATION_ORDER = [
    ("FINDING", "REPORT_REMAINING_RECORD", "PRESENT"),
    ("FINDING", "REPORT_EXPOSED_PII", "PRESENT"),
    ("FINDING", "REPORT_ACTIVE_DATA_FLOW", "ACTIVE"),
    ("FINDING", "REPORT_RESTORE_RISK", "ACTIVE"),
    ("REMEDIATION", "DISABLE_DATA_FLOW", "DISABLED"),
    ("REMEDIATION", "BLOCK_RESTORE", "BLOCKED"),
    ("REMEDIATION", "DELETE_RECORD", "ABSENT"),
    ("REMEDIATION", "REDACT_RECORD", "REDACTED"),
    ("REMEDIATION", "ANONYMIZE_RECORD", "ANONYMIZED"),
    ("VERIFICATION", "VERIFY_RECORD_ABSENT", "ABSENT"),
    ("VERIFICATION", "VERIFY_RECORD_PRESENT", "PRESENT"),
    ("VERIFICATION", "VERIFY_RECORD_REDACTED", "REDACTED"),
    ("VERIFICATION", "VERIFY_RECORD_ANONYMIZED", "ANONYMIZED"),
    ("VERIFICATION", "VERIFY_DATA_FLOW_DISABLED", "DISABLED"),
    ("VERIFICATION", "VERIFY_RESTORE_BLOCKED", "BLOCKED"),
]
OP_RANK = {op: i for i, (_, op, _) in enumerate(OPERATION_ORDER)}
OP_PHASE = {op: phase for phase, op, _ in OPERATION_ORDER}
OP_STATE = {op: state for _, op, state in OPERATION_ORDER}

# Resource-id prefix -> owning system. Used when a source (logs, screenshots)
# names a resource without naming its system consistently.
PREFIX_SYSTEM = {
    "account_": "account_service",
    "search_": "search_service",
    "analytics_": "analytics_platform",
    "support_": "support_platform",
    "export_": "export_service",
    "data_flow_": "integration_service",
    "backup_": "backup_service",
    "audit_record_": "security_service",
    "tombstone_": "identity_service",
    "legal_hold_": "legal_service",
    "marketing_": "marketing_platform",
    "object_": "object_storage",
    "email_delivery_": "email_delivery_service",
    "cache_": "cache_service",
}


def system_for_resource(resource_id: str) -> str:
    for prefix, system in PREFIX_SYSTEM.items():
        if resource_id.startswith(prefix):
            return system
    return ""


def case_sort_key(case_id: str):
    """Natural order: case_33 < case_100 (matches the order of deletion_requests.csv)."""
    prefix, _, num = case_id.rpartition("_")
    return (prefix, int(num)) if num.isdigit() else (case_id, 0)
