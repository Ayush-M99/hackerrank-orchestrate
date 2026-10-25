"""Turn one raw record (from JSON, SQL, text or a log trace) into an Observation.

Every structured parser funnels through `build_observation`, so category,
state and identifier extraction behave identically regardless of format.
"""
from __future__ import annotations

from ..config import system_for_resource
from ..model import DIRECT_PII_FIELDS, Identifiers, Observation, is_null

# Collection / table / ledger names -> data category from deletion_rules.csv.
COLLECTION_CATEGORY = {
    "customer_profiles": "USER_PROFILE",
    "profile_lookups": "USER_PROFILE",
    "customer_profiles_primary": "USER_PROFILE",
    "customer_profiles_failover_replica": "USER_PROFILE",
    "customer_search_documents": "SEARCH_INDEX_ENTRY",
    "index_queries": "SEARCH_INDEX_ENTRY",
    "search_documents_primary": "SEARCH_INDEX_ENTRY",
    "customer_analytics_reports": "ANALYTICS_PROFILE",
    "customer_analytics_profiles": "ANALYTICS_PROFILE",
    "profiles": "ANALYTICS_PROFILE",
    "support_conversations": "SUPPORT_MESSAGE",
    "tickets": "SUPPORT_MESSAGE",
    "support_records": "SUPPORT_MESSAGE",
    "ticket_attachments": "SUPPORT_ATTACHMENT",
    "customer_export_jobs": "USER_EXPORT",
    "customer_exports": "USER_EXPORT",
    "exports": "USER_EXPORT",
    "connector_configurations": "DATA_FLOW",
    "connector_subscriptions": "DATA_FLOW",
    "connectors": "DATA_FLOW",
    "backup_catalog": "BACKUP_ARCHIVE",
    "backup_restore_entries": "BACKUP_ARCHIVE",
    "restore_entries": "BACKUP_ARCHIVE",
    "security_audit_events": "SECURITY_AUDIT_LOG",
    "security_audit_records": "SECURITY_AUDIT_LOG",
    "audit_records": "SECURITY_AUDIT_LOG",
    "deleted_customer_references": "ACCOUNT_TOMBSTONE",
    "retained_order_records": "LEGAL_HOLD_RECORD",
}

# Ledger-style result tokens -> (exists, has_pii, enabled/restore flag)
RESULT_STATE = {
    "FOUND": (True, None, None),
    "NOT_FOUND": (False, None, None),
    "IDENTIFIABLE": (True, True, None),
    "ANONYMIZED": (True, False, None),
    "REDACTED": (True, False, None),
    "ACTIVE": (True, None, True),
    "DISABLED": (True, None, False),
    "BLOCKED": (True, None, False),
    "PRESENT": (True, None, None),
    "ABSENT": (False, None, None),
    "DELETED": (False, None, None),
}

TRUE_TOKENS = {"true", "1", "yes", "y"}
FALSE_TOKENS = {"false", "0", "no", "n"}


def to_bool(value) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().strip('"').lower()
        if v in TRUE_TOKENS:
            return True
        if v in FALSE_TOKENS:
            return False
    return None


def flatten(record: dict, prefix: str = "") -> dict:
    flat = {}
    for key, value in record.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(flatten(value, name + "."))
        else:
            flat[name] = value
    return flat


def direct_pii_present(flat: dict) -> bool:
    for key, value in flat.items():
        leaf = key.rsplit(".", 1)[-1]
        if leaf in DIRECT_PII_FIELDS and not is_null(value):
            return True
    # Free text (support messages etc.) can embed identifiers.
    for key, value in flat.items():
        leaf = key.rsplit(".", 1)[-1]
        if leaf in ("message_text", "message_excerpt", "message") and isinstance(value, str):
            ids = Identifiers()
            ids.absorb_text(value)
            if ids.emails or ids.phones:
                return True
    return False


def build_observation(*, evidence_id: str, available_at: str, observed_at: str, record: dict,
                      source_kind: str, system_id: str = "", collection: str = "", store: str = "",
                      category: str = "", result: str = "", lookup_values=(), exists=None) -> Observation | None:
    resource_id = str(record.get("resource_id") or "").strip()
    if not resource_id:
        return None
    system_id = system_id or str(record.get("system") or "") or system_for_resource(resource_id)
    if system_for_resource(resource_id) and system_id != system_for_resource(resource_id):
        # data_store names such as support_storage_service hold other systems' records
        system_id = system_for_resource(resource_id) or system_id
    flat = flatten(record)

    category = category or str(record.get("record_type") or "") or COLLECTION_CATEGORY.get(collection, "")
    result = (result or str(record.get("result") or "")).upper()

    obs = Observation(
        evidence_id=evidence_id, available_at=available_at, observed_at=observed_at or available_at,
        system_id=system_id, resource_id=resource_id, source_kind=source_kind, store=store,
        collection=collection, category=category, result=result, fields=flat,
    )

    # Identifiers carried by the record vs. identifiers used to look it up.
    for key, value in flat.items():
        leaf = key.rsplit(".", 1)[-1]
        if leaf in ("lookup_value", "query", "lookup_key", "subject_reference") and source_kind in ("ledger",):
            obs.lookup.absorb_value(value)
        else:
            obs.contained.absorb_value(value)
    for value in lookup_values:
        obs.lookup.absorb_value(value)

    if result in RESULT_STATE:
        ex, pii, flag = RESULT_STATE[result]
        obs.exists, obs.has_pii = ex, pii
        if category == "DATA_FLOW":
            obs.enabled = flag
        elif category == "BACKUP_ARCHIVE":
            obs.restore_allowed = flag
    else:
        obs.exists = True if exists is None else exists
        obs.has_pii = direct_pii_present(flat) if obs.exists else False
        status = str(record.get("account_status") or "").upper()
        if status == "DELETED" and category == "USER_PROFILE":
            obs.exists = False
        if "enabled" in record:
            obs.enabled = to_bool(record.get("enabled"))
        if "restore_allowed" in record:
            obs.restore_allowed = to_bool(record.get("restore_allowed"))
    if exists is not None:
        obs.exists = exists
    return obs
