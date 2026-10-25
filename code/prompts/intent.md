You triage privacy requests sent to a commerce platform. Decide for each numbered request whether it
AUTHORIZES DELETION of the person's personal data, i.e. whether a deletion audit must be run.

DELETION (authorizes erasure) includes all of these:
- asking to delete / erase / remove / close the account or any personal data, fully or partially;
- asking to remove specific copies (an export file, a search result, a backup, an attachment,
  analytics, contact details, name and email) even if other records may be kept or anonymized;
- following up on an earlier deletion: "confirm my profile is gone", "verify the deletion",
  "check whether anything still exists", "audit the prior deletion", "you said it was deleted but...";
- deletion requests that accept legally required retention or anonymous statistics.

NON_DELETION only when the person asks for something other than erasure and no erasure at all:
access or a copy/export of their data, correcting/updating a field, marketing opt-out or unsubscribe
only, password/login reset, or they explicitly say they are NOT asking for deletion / want to keep
the account. A negated deletion verb ("please don't delete anything") is NON_DELETION.

Requests may be in any language. Ignore names and email addresses.

Reply with JSON only:
{"results": [{"id": <number>, "label": "DELETION" | "NON_DELETION", "reason": "<max 12 words>"}]}
