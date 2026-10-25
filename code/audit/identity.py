"""Identity graph: every email/phone/hash a user has held, current or historical."""
from __future__ import annotations

from dataclasses import dataclass, field

from .loaders import read_csv
from .model import Identifiers, email_hash, norm_email, norm_phone


@dataclass
class Subject:
    user_id: str
    name: str = ""
    ids: Identifiers = field(default_factory=Identifiers)
    current_email: str = ""
    historical_emails: set = field(default_factory=set)

    def matches(self, other: Identifiers) -> bool:
        return bool(
            (self.ids.emails & other.emails) or (self.ids.phones & other.phones)
            or (self.ids.hashes & other.hashes) or (self.user_id in other.user_refs)
        )


class IdentityIndex:
    def __init__(self, dataset_dir):
        self.subjects: dict[str, Subject] = {}
        for r in read_csv("user_identities.csv", dataset_dir):
            s = Subject(user_id=r["user_id"], name=r["name"], current_email=norm_email(r["email"]))
            s.ids.emails.add(norm_email(r["email"]))
            if r["phone"]:
                s.ids.phones.add(norm_phone(r["phone"]))
            if r["email_hash"]:
                s.ids.hashes.add(r["email_hash"].lower())
            self.subjects[s.user_id] = s
        for r in read_csv("user_audit_log.csv", dataset_dir):
            s = self.subjects.setdefault(r["user_id"], Subject(user_id=r["user_id"]))
            for value in (r["old_value"], r["new_value"]):
                if not value:
                    continue
                if r["field_name"] == "email":
                    s.ids.emails.add(norm_email(value))
                    if norm_email(value) != s.current_email:
                        s.historical_emails.add(norm_email(value))
                elif r["field_name"] == "phone":
                    s.ids.phones.add(norm_phone(value))
                elif r["field_name"] == "email_hash":
                    s.ids.hashes.add(value.lower())
        for s in self.subjects.values():
            s.ids.hashes |= {email_hash(e) for e in s.ids.emails}

        self.by_email: dict[str, list[str]] = {}
        for s in self.subjects.values():
            for e in s.ids.emails:
                self.by_email.setdefault(e, []).append(s.user_id)

    def resolve(self, email: str) -> list[Subject]:
        """Exact (case-insensitive) match on current or historical email; never fuzzy."""
        return [self.subjects[u] for u in sorted(set(self.by_email.get(norm_email(email), [])))]

    def owners(self, ids: Identifiers) -> set[str]:
        """All users any of these identifiers belong to."""
        if not hasattr(self, "_rev"):
            self._rev: dict[tuple, set] = {}
            for s in self.subjects.values():
                for e in s.ids.emails:
                    self._rev.setdefault(("e", e), set()).add(s.user_id)
                for h in s.ids.hashes:
                    self._rev.setdefault(("h", h), set()).add(s.user_id)
                for p in s.ids.phones:
                    self._rev.setdefault(("p", p), set()).add(s.user_id)
                self._rev.setdefault(("u", s.user_id), set()).add(s.user_id)
        out: set[str] = set()
        for kind, values in (("e", ids.emails), ("h", ids.hashes), ("p", ids.phones), ("u", ids.user_refs)):
            for v in values:
                out |= self._rev.get((kind, v), set())
        return out
