"""The matter state machine: allowed transitions, who may trigger them, and the
evidence each one needs. The service evaluates the named evidence items; this
module is the single description of what is allowed."""

from __future__ import annotations

from dataclasses import dataclass

from src.pilot.models import Role, State

STATES: tuple[State, ...] = (
    "intake",
    "triage",
    "assignment",
    "review",
    "revision_requested",
    "revised",
    "approved",
    "ready_for_delivery",
    "closed",
    "declined",
    "duplicate",
)
# A matter in one of these states accepts no further command.
TERMINAL_STATES: frozenset[State] = frozenset({"closed", "declined", "duplicate"})

EVIDENCE: dict[str, str] = {
    "intake_complete": "Every required fact, the instructions and a readable source document are present.",
    "assessment_current": "The assessment was made over the current matter version, and its document was read.",
    "sources_usable": "Every source reference passes the source boundary without a blocker or warning.",
    "pilot_scope_met": "The parent routing decision places the matter inside the pilot charter, "
    "and the intake lists no matter document.",
    "listed_documents_checked": "Every matter document the intake lists was checked against its recorded hash.",
    "decision_authority_agreed": "The recorded decision authority covers the approval tier the parent approval matrix requires.",
    "reviewers_available": "An onboarded, available matter owner, final approver and every required specialist are assigned, with duties separated.",
    "revision_reason_recorded": "The request names at least one open comment and gives a reason.",
    "reopening_reason_recorded": "A reason of at least 20 visible characters is recorded for reopening the review.",
    "revision_addressed": "Every comment named in the revision request has a response from the matter owner.",
    "changes_decided": "Every proposed change on the current version is accepted, rejected or amended.",
    "no_open_blockers": "No critical comment, clarification request or coverage gap is open.",
    "specialist_signoffs_current": "Every required specialist signed off on the current version.",
    "approver_authorised": "The approver holds the required tier, is neither the requester nor the matter owner, and decided none of the changes.",
    "export_gate_passes": "The single export-eligibility check passes for a delivery package.",
    "delivery_manifest_current": "A delivery manifest exists for the current version and reviewed state.",
    "acceptance_recorded": "The requester recorded an acceptance note.",
    "withdrawal_reason_recorded": "A reason for closing without delivery is recorded.",
    "closure_reason_recorded": "A reason of at least 20 visible characters is recorded. The requester sees it.",
    "duplicate_original_visible": "The original is another matter the matter owner can see, and is not itself a duplicate.",
}


@dataclass(frozen=True)
class Transition:
    source: State
    target: State
    command: str
    roles: tuple[Role, ...]
    evidence: tuple[str, ...]


_REVIEWERS: tuple[Role, ...] = ("matter_owner", "specialist_reviewer", "final_approver")

TRANSITIONS: tuple[Transition, ...] = (
    Transition("intake", "triage", "submit_intake", ("business_requester",), ("intake_complete",)),
    # The pilot scope hold. Since 2026-12-07 a listed matter document is one of the charter
    # exclusions it asks, so a matter that lists one does not leave triage (the owner's
    # decision of 2026-12-01; ADR 0010, note of 2026-12-07).
    Transition(
        "triage",
        "assignment",
        "complete_triage",
        ("matter_owner",),
        ("assessment_current", "sources_usable", "pilot_scope_met", "decision_authority_agreed"),
    ),
    Transition("triage", "declined", "decline", ("matter_owner",), ("closure_reason_recorded",)),
    Transition(
        "triage",
        "duplicate",
        "mark_duplicate",
        ("matter_owner",),
        ("duplicate_original_visible", "closure_reason_recorded"),
    ),
    Transition("assignment", "review", "start_review", ("matter_owner",), ("reviewers_available",)),
    Transition(
        "review",
        "revision_requested",
        "request_revision",
        _REVIEWERS,
        ("revision_reason_recorded",),
    ),
    # A final approval is refused where no delivery package could follow it: under a pilot
    # scope hold, which the export gate holds too, and over a listed matter document that
    # was not checked, for which the approval would not allow export (the owner's decision
    # of 2026-11-25; ADR 0010, note of 2026-11-30). The ways out are an amendment that
    # removes the excluded input or the listed document, and a withdrawal.
    Transition(
        "review",
        "approved",
        "approve",
        ("final_approver",),
        (
            "assessment_current",
            "sources_usable",
            "pilot_scope_met",
            "listed_documents_checked",
            "changes_decided",
            "no_open_blockers",
            "specialist_signoffs_current",
            "approver_authorised",
        ),
    ),
    Transition(
        "revision_requested",
        "revised",
        "submit_revision",
        ("matter_owner",),
        ("revision_addressed",),
    ),
    Transition("revised", "review", "resume_review", _REVIEWERS, ("assessment_current",)),
    Transition(
        "approved",
        "revision_requested",
        "request_revision",
        _REVIEWERS,
        ("revision_reason_recorded",),
    ),
    # A reviewer reopens the review of an approved matter directly, where nothing has to be
    # revised (the owner's decision of 2026-12-01; ADR 0014). It is open whether or not the
    # approval still counts, to the roles that may request a revision, and it cancels the
    # final approval as a revision request does. No comment has to be named.
    Transition("approved", "review", "reopen_review", _REVIEWERS, ("reopening_reason_recorded",)),
    Transition(
        "approved",
        "ready_for_delivery",
        "prepare_delivery",
        ("matter_owner",),
        ("export_gate_passes",),
    ),
    Transition(
        "ready_for_delivery",
        "revision_requested",
        "request_revision",
        _REVIEWERS,
        ("revision_reason_recorded",),
    ),
    Transition(
        "ready_for_delivery",
        "review",
        "reopen_review",
        _REVIEWERS,
        ("reopening_reason_recorded",),
    ),
    Transition(
        "ready_for_delivery",
        "closed",
        "accept_delivery",
        ("business_requester",),
        ("delivery_manifest_current", "acceptance_recorded"),
    ),
)

# A substantive change after triage always returns the matter to "revised": the new
# version is reassessed and every sign-off and approval given earlier is invalidated.
REASSESSMENT_SOURCES: frozenset[State] = frozenset(
    {"assignment", "review", "revision_requested", "revised", "approved", "ready_for_delivery"}
)
WITHDRAWAL_ROLES: tuple[Role, ...] = ("matter_owner", "business_requester")
# The triage verbs. Each is open to an onboarded matter owner who is not yet on the matter,
# and each claims it, so an owner can close a matter that cannot leave triage. A snooze is
# a recorded pause, not a state (ADR 0010).
TRIAGE_CLAIM_COMMANDS = frozenset({"complete_triage", "decline", "mark_duplicate", "snooze"})


def find_transition(source: str, command: str) -> Transition | None:
    return next(
        (t for t in TRANSITIONS if t.source == source and t.command == command),
        None,
    )


def allowed_commands(source: str) -> list[Transition]:
    return [t for t in TRANSITIONS if t.source == source]


def describe_transitions() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = [
        {
            "from": t.source,
            "to": t.target,
            "command": t.command,
            "roles": list(t.roles),
            "evidence": list(t.evidence),
        }
        for t in TRANSITIONS
    ]
    rows.append(
        {
            "from": "any state after triage",
            "to": "revised",
            "command": "amend_matter",
            "roles": ["business_requester", "matter_owner"],
            "evidence": ["substantive change to document, facts, instructions or playbook"],
        }
    )
    rows.append(
        {
            "from": "any open state",
            "to": "closed",
            "command": "withdraw",
            "roles": list(WITHDRAWAL_ROLES),
            "evidence": ["withdrawal_reason_recorded"],
        }
    )
    rows += [
        {
            "from": "triage",
            "to": "triage (snoozed)",
            "command": "snooze",
            "roles": ["matter_owner"],
            "evidence": ["a reason, and a time at most 30 days ahead or a question"],
        },
        {
            "from": "triage (snoozed)",
            "to": "triage",
            "command": "answer_snooze",
            "roles": ["business_requester"],
            "evidence": ["an answer to the snooze question"],
        },
        {
            "from": "triage (snoozed)",
            "to": "triage",
            "command": "end_snooze",
            "roles": ["matter_owner"],
            "evidence": [],
        },
    ]
    return rows
