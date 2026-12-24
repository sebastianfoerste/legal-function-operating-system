"""Requester-safe status sharing behind a documented approval gate.

An approval covers the request as it was when the approval was given. It records the share
digest of the request, which ``legal-function-os triage`` prints. The digest covers every
request field the entry releases or that a decision reads, the policy and the version of
the rules, so an approval that records another digest than the current one releases nothing
(docs/adr/0016-digests-and-share-approvals.md). The code sees that two digests differ, not
why: a value changed after the approval, or the digest was taken under another policy or
for another request.
"""

from __future__ import annotations

from typing import Any

from legal_function_os.canonical import canonical_digest
from legal_function_os.policy import Policy
from legal_function_os.rules import decide, decision_digest
from legal_function_os.visible_text import visible_length

# The characters a reader has to see in the note of an approval; its name needs one.
MIN_NOTE_LENGTH = 20

# The request fields an entry releases, or words its action by, that no decision reads. A
# field released later has to join them, or an approval would not cover it.
SHARE_FIELDS = ("awaiting_business_input", "deadline")

# What stands between a documented approval and its release, with the note the entry shows.
BINDING_NOTES = {
    "matches": None,
    "stale": (
        "approval does not match the current digest: the request, the policy or the rules "
        "differ from what was approved"
    ),
    "unverifiable": "approval records no digest; approve again against the current digest",
}


def _documented(approval: dict[str, Any] | None) -> bool:
    if not approval:
        return False
    approved_by, note = approval.get("approved_by"), approval.get("note")
    # A null or false names nobody. It must not count as the text "None" or "False".
    if not isinstance(approved_by, str) or not isinstance(note, str):
        return False
    return visible_length(approved_by) > 0 and visible_length(note) >= MIN_NOTE_LENGTH


def share_digest(request: dict[str, Any], policy: Policy | None = None) -> str:
    """SHA-256 over what an approval to share this request covers."""

    return canonical_digest(
        {
            "decision_digest": decision_digest(request, policy),
            "released": {
                "awaiting_business_input": bool(request.get("awaiting_business_input")),
                "deadline": request.get("deadline"),
            },
        }
    )


def _binding(approval: dict[str, Any] | None, current: str) -> str | None:
    """How an approval relates to the current share digest; None without a documented one."""

    if approval is None or not _documented(approval):
        return None
    recorded = approval.get("share_digest")
    if not recorded:
        return "unverifiable"
    return "matches" if recorded == current else "stale"


def build_shared_space(
    requests: list[dict[str, Any]],
    approvals: dict[str, dict[str, Any]],
    *,
    period: str = "current period",
    policy: Policy | None = None,
) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    for request in requests:
        request_id = str(request.get("id", "REQ-?"))
        decision = decide(request, policy)
        binding = _binding(approvals.get(request_id), share_digest(request, policy))
        shared = binding == "matches"
        # Not part of decide(), and an approval releases it: a change of this rule needs a
        # new RULES_VERSION as well (ADR 0016, Decision 3).
        blocked = decision.priority == "P1_blocker" or bool(request.get("sla_breached"))
        entries.append({
            "request_id": request_id,
            "title": decision.title,
            "shared": shared,
            "status": ("blocked" if blocked else "in_review") if shared else None,
            "owner_queue": decision.queue if shared else None,
            "sla_response_hours": decision.sla_response_hours if shared else None,
            "next_update_due": request.get("deadline") if shared else None,
            "requester_action": (
                "Bitte offene Informationen nachreichen."
                if shared and request.get("awaiting_business_input")
                else ("Keine Aktion erforderlich." if shared else None)
            ),
            "approval_binding": binding,
            "approval_note": BINDING_NOTES[binding] if binding else None,
        })
    return {
        "schema": "legal-function-os.shared-space.v1",
        "period": period,
        "entries": entries,
        "summary": {
            "total": len(entries),
            "shared": sum(entry["shared"] for entry in entries),
            "withheld": sum(not entry["shared"] for entry in entries),
            "approval_stale": sum(entry["approval_binding"] == "stale" for entry in entries),
            "approval_unverifiable": sum(
                entry["approval_binding"] == "unverifiable" for entry in entries
            ),
        },
        "share_gate": "Documented approval (name + note >= 20 chars) required per request.",
        "approval_binding_rule": (
            "An approval releases an entry only while the share digest it records is the "
            "current one of the request."
        ),
        "external_action_allowed": False,
    }
