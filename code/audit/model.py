"""Core data structures shared by parsers, resolver and planner."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
SHA256_RE = re.compile(r"\b[0-9a-f]{64}\b")
USER_RE = re.compile(r"\buser_\d+\b")
PHONE_RE = re.compile(r"\+\d[\d\s().-]{6,}\d")

NULLISH = {None, "", "null", "none", "None", "NULL", "n/a", "-"}


def norm_email(value: str) -> str:
    return value.strip().lower()


def norm_phone(value: str) -> str:
    return re.sub(r"\D", "", value)


def email_hash(email: str) -> str:
    return hashlib.sha256(norm_email(email).encode()).hexdigest()


def is_null(value) -> bool:
    if isinstance(value, str):
        return value.strip() in NULLISH
    return value is None


@dataclass
class Identifiers:
    """Normalized identifiers found in a piece of evidence."""

    emails: set = field(default_factory=set)
    phones: set = field(default_factory=set)
    hashes: set = field(default_factory=set)
    user_refs: set = field(default_factory=set)

    def absorb_text(self, text: str) -> None:
        if not isinstance(text, str) or not text:
            return
        for m in EMAIL_RE.findall(text):
            self.emails.add(norm_email(m))
        for m in SHA256_RE.findall(text):
            self.hashes.add(m)
        for m in USER_RE.findall(text):
            self.user_refs.add(m)
        for m in PHONE_RE.findall(text):
            digits = norm_phone(m)
            if len(digits) >= 8:
                self.phones.add(digits)

    def absorb_value(self, value) -> None:
        if isinstance(value, dict):
            for v in value.values():
                self.absorb_value(v)
        elif isinstance(value, (list, tuple, set)):
            for v in value:
                self.absorb_value(v)
        elif isinstance(value, str):
            self.absorb_text(value)

    def update(self, other: "Identifiers") -> None:
        self.emails |= other.emails
        self.phones |= other.phones
        self.hashes |= other.hashes
        self.user_refs |= other.user_refs

    def empty(self) -> bool:
        return not (self.emails or self.phones or self.hashes or self.user_refs)


# Field names whose non-null value is a direct identifier the policy may require removing.
DIRECT_PII_FIELDS = {
    "email", "phone", "email_hash", "full_name", "name", "display_name",
    "requester_name", "requester_email", "requester_phone",
    "customer_email", "owner_email", "owner_phone", "uploaded_by",
    "matched_value", "subject_selector",
}


@dataclass
class Observation:
    """One fact about one resource, taken from one evidence item.

    `observed_at` orders observations in time; `available_at` is when the
    evidence item itself existed (manifest captured_at) and controls whether
    the item may be used/cited for a case with a given audit_at.
    """

    evidence_id: str
    available_at: str
    observed_at: str
    system_id: str
    resource_id: str
    source_kind: str
    store: str = ""
    collection: str = ""
    category: str = ""          # data category when the source states it
    result: str = ""            # source-stated state token, upper-case
    exists: bool | None = None  # True present, False absent, None unknown
    has_pii: bool | None = None  # direct identifiers still present in the record
    enabled: bool | None = None
    restore_allowed: bool | None = None
    contained: Identifiers = field(default_factory=Identifiers)  # identifiers inside the record
    lookup: Identifiers = field(default_factory=Identifiers)     # identifiers used to find it
    fields: dict = field(default_factory=dict)

    def links(self) -> Identifiers:
        ids = Identifiers()
        ids.update(self.contained)
        ids.update(self.lookup)
        return ids


@dataclass
class Activity:
    activity_id: str
    event_time: str
    event_type: str
    source_system: str
    target_system: str
    resource_id: str
    reported_result: str
    details: str
    mentioned: Identifiers = field(default_factory=Identifiers)
    related_resources: list = field(default_factory=list)


@dataclass
class Step:
    phase: str
    system_id: str
    resource_id: str
    operation: str
    state: str
    evidence_id: str = ""

    def as_dict(self, step_no: int) -> dict:
        return {
            "step_no": step_no,
            "phase": self.phase,
            "system_id": self.system_id,
            "resource_id": self.resource_id,
            "operation": self.operation,
            "state": self.state,
            "evidence_id": self.evidence_id,
        }
