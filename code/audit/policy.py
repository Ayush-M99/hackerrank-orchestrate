"""Map a resource's observations to a data category, the treatment deletion_rules.csv
requires, and whether its current state already satisfies that treatment."""
from __future__ import annotations

from dataclasses import dataclass

from .model import Observation, is_null

SYSTEM_CATEGORY = {
    "account_service": "USER_PROFILE",
    "search_service": "SEARCH_INDEX_ENTRY",
    "analytics_platform": "ANALYTICS_PROFILE",
    "support_platform": "SUPPORT_MESSAGE",
    "export_service": "USER_EXPORT",
    "integration_service": "DATA_FLOW",
    "backup_service": "BACKUP_ARCHIVE",
    "security_service": "SECURITY_AUDIT_LOG",
    "identity_service": "ACCOUNT_TOMBSTONE",
    "legal_service": "LEGAL_HOLD_RECORD",
    "marketing_platform": "MARKETING_PROFILE",
    "email_delivery_service": "EMAIL_DELIVERY_LOG",
    "cache_service": "CACHE_ENTRY",
    "object_storage": "SUPPORT_ATTACHMENT",
}

# Treatments for the two process categories that are not rows of deletion_rules.csv.
PROCESS_TREATMENT = {"DATA_FLOW": "DISABLE", "BACKUP_ARCHIVE": "BLOCK"}

USER_REF_FIELDS = ("customer_reference", "user_id", "subject_reference", "correlation_key")


def infer_category(observations: list[Observation]) -> str:
    explicit = [o.category for o in observations if o.category]
    for o in observations:
        events = " ".join(o.fields.get("_events", [])) + " " + o.collection
        if "email_opt_in" in o.fields or "marketing" in events:
            return "MARKETING_PROFILE"
        if "contact_" in events:
            return "SECONDARY_IDENTIFIER"  # contact-index copies of an identifier
        if o.source_kind == "document" and o.system_id == "support_platform":
            return "SUPPORT_ATTACHMENT"    # the document itself is the uploaded attachment
    if explicit:
        return explicit[-1]
    system = observations[-1].system_id
    return SYSTEM_CATEGORY.get(system, "")


def treatment(category: str, rules: dict) -> str:
    if category in PROCESS_TREATMENT:
        return PROCESS_TREATMENT[category]
    rule = rules.get(category)
    if category == "BACKUP_ARCHIVE":
        return "BLOCK"
    return rule["required_action"] if rule else ""


def attributable(o: Observation) -> bool:
    if o.has_pii:
        return True
    for key, value in o.fields.items():
        if key.rsplit(".", 1)[-1] in ("customer_reference", "user_id") and not is_null(value):
            return True
    return False


@dataclass
class Assessment:
    resource_id: str
    system_id: str
    category: str
    action: str            # DELETE / REDACT / ANONYMIZE / RETAIN / DISABLE / BLOCK
    compliant: bool
    finding: str = ""      # finding operation when not compliant
    remediation: str = ""
    verification: str = ""
    evidence_id: str = ""  # evidence for the current state
    inferred: bool = False  # state inferred (no direct observation of the resource)
    retention: str = ""     # supplied retention end, when the evidence states one


RETENTION_FIELDS = ("retention_until", "retained_until", "retain_until")


def retention_end(o: Observation) -> str:
    for key, value in o.fields.items():
        if key.rsplit(".", 1)[-1] in RETENTION_FIELDS and isinstance(value, str) and value[:4].isdigit():
            return value
    return ""


def assess(resource_id: str, system_id: str, latest: Observation, history: list[Observation],
           rules: dict, audit_at: str = "9999") -> Assessment | None:
    category = infer_category(history)
    action = treatment(category, rules)
    a = Assessment(resource_id, system_id, category, action, True, evidence_id=latest.evidence_id)
    exists = latest.exists is not False
    if action == "DELETE":
        a.compliant = not exists
        a.finding, a.remediation, a.verification = "REPORT_REMAINING_RECORD", "DELETE_RECORD", "VERIFY_RECORD_ABSENT"
    elif action == "REDACT":
        # Unknown PII state (has_pii None) is not proof of redaction.
        a.compliant = not exists or latest.has_pii is False
        a.finding, a.remediation, a.verification = "REPORT_EXPOSED_PII", "REDACT_RECORD", "VERIFY_RECORD_REDACTED"
        if not exists:
            a.verification = "VERIFY_RECORD_ABSENT"
    elif action == "ANONYMIZE":
        a.compliant = not exists or (latest.has_pii is False and not attributable(latest))
        a.finding, a.remediation, a.verification = "REPORT_EXPOSED_PII", "ANONYMIZE_RECORD", "VERIFY_RECORD_ANONYMIZED"
        if not exists:
            a.verification = "VERIFY_RECORD_ABSENT"
    elif action == "RETAIN":
        until = retention_end(latest)
        if until and until < audit_at:
            return None  # retention period over: the RETAIN rule's condition no longer holds
        # A record policy requires keeping must still be available.
        a.compliant = exists
        a.retention = until
        a.verification = "VERIFY_RECORD_PRESENT"
    elif action == "DISABLE":
        a.compliant = latest.enabled is False or not exists
        a.finding, a.remediation, a.verification = "REPORT_ACTIVE_DATA_FLOW", "DISABLE_DATA_FLOW", "VERIFY_DATA_FLOW_DISABLED"
    elif action == "BLOCK":
        a.compliant = latest.restore_allowed is False or not exists
        a.finding, a.remediation, a.verification = "REPORT_RESTORE_RISK", "BLOCK_RESTORE", "VERIFY_RESTORE_BLOCKED"
    else:
        return None
    return a
