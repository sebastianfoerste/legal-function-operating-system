"""Which outcomes of the rules a policy can reach, found by deciding every kind of request.

``legal-function-os validate --policy policy.json --coverage`` runs ``rules.decide`` over
every combination of the request fields that change a decision and lists each queue,
approval tier, referral and escalation that no combination reaches. A removed route is the
usual cause: without the type ``dispute`` in the routing table nothing is ever referred to
litigation counsel.

The request types are the ones of the routing table and one that is not in it. An outcome
that needs a type the table lacks is therefore listed as not reached, although the rules
still give it to a request that names the type (``validate`` warns about such a request
and triage flags it). Deterministic; it reads no requests and decides nothing.

As in the decision table, the JSON holds each text of the policy exactly, and the Markdown
spells out what a reader cannot see in one and escapes markup (``visible_text.py``).
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import product
from typing import Any

from legal_function_os.approval_matrix import _md_cell, _md_line
from legal_function_os.policy import Policy, policy_digest
from legal_function_os.rules import (
    APPROVAL_TIERS,
    BLOCKER_ESCALATION,
    DISPUTE_ESCALATION,
    NAMED_TYPES,
    REFERRALS,
    SLA_BREACH_ESCALATION,
    URGENCIES,
    decide,
)
from legal_function_os.visible_text import escaped, in_markdown, quoted

SCHEMA = "legal-function-os.policy-coverage.v1"
FLAGS = ("personal_data", "non_eea_transfer", "uncapped_liability", "sla_breached")
GROUPS = {
    "queue": "Queue",
    "approval_tier": "Approval tier",
    "external_counsel": "External counsel",
    "escalation": "Escalation",
}


def decision_inputs(
    policy: Policy, request_types: tuple[str | None, ...] | None = None
) -> Iterator[dict[str, Any]]:
    """Every combination of the request fields that change a decision.

    ``None`` stands for every type that is not in the routing table: a policy names its
    types as text, so ``None`` can never be one of them.
    """

    types = (*policy.routing, None) if request_types is None else request_types
    for request_type, band, urgency in product(types, policy.value_bands, URGENCIES):
        for flags in product((False, True), repeat=len(FLAGS)):
            yield {
                "type": request_type,
                "value_band": band,
                "urgency": urgency,
                **dict(zip(FLAGS, flags, strict=True)),
            }


def _reached(policy: Policy, inputs: Iterator[dict[str, Any]]) -> tuple[int, set[tuple[str, str]]]:
    """How many inputs there are, and every outcome they reach."""

    reached: set[tuple[str, str]] = set()
    count = 0
    for request in inputs:
        count += 1
        decision = decide(request, policy)
        reached.add(("queue", decision.queue))
        reached.update(("approval_tier", tier) for tier in decision.approval_chain)
        reached.add(("external_counsel", decision.external_counsel))
        reached.update(("escalation", text) for text in decision.escalations)
    return count, reached


def _outcomes(policy: Policy) -> list[tuple[str, str]]:
    """Every outcome the rules and the policy name, in the order of the groups."""

    escalations = (
        SLA_BREACH_ESCALATION,
        BLOCKER_ESCALATION,
        policy.board_awareness_from.text,
        DISPUTE_ESCALATION,
    )
    names = {
        "queue": policy.queues(),
        "approval_tier": APPROVAL_TIERS,
        "external_counsel": REFERRALS,
        "escalation": dict.fromkeys(escalations),
    }
    return [(group, name) for group in GROUPS for name in names[group]]


# What stands before and after the one text of the policy in the reason of ``_why_not``.
_BEFORE_THE_QUEUE = 'That request goes to the queue "'
_AFTER_THE_QUEUE = (
    '" for unknown types, unless it has a non-EEA transfer, and is flagged for manual triage.'
)


def _why_not(policy: Policy, outcome: tuple[str, str]) -> str:
    """Why no combination reaches ``outcome``: the types it needs, where a type is the reason."""

    needed = [
        name
        for name in NAMED_TYPES
        if name not in policy.routing
        and outcome in _reached(policy, decision_inputs(policy, (name,)))[1]
    ]
    if not needed:
        return "No combination of request details gives it under this policy."
    types = " or ".join(f'"{name}"' for name in needed)
    return (
        f"It needs a request of type {types}, which the routing table does not have. The "
        "rules still give it to a request that names the type. "
        f"{_BEFORE_THE_QUEUE}{policy.unknown_type_queue}{_AFTER_THE_QUEUE}"
    )


def _shown_reason(reason: str) -> str:
    """A reason of ``_why_not`` as the Markdown prints it."""

    start, before, rest = reason.partition(_BEFORE_THE_QUEUE)
    if not before:
        return reason
    queue = rest.removesuffix(_AFTER_THE_QUEUE)
    return start + before + in_markdown(escaped(queue)) + _AFTER_THE_QUEUE


def build_policy_coverage(policy: Policy) -> dict[str, Any]:
    """Each queue, approval tier, referral and escalation, and whether a request reaches it."""

    combinations, reached = _reached(policy, decision_inputs(policy))
    outcomes = [
        {
            "group": outcome[0],
            "outcome": outcome[1],
            "reached": outcome in reached,
            "reason": None if outcome in reached else _why_not(policy, outcome),
        }
        for outcome in _outcomes(policy)
    ]
    return {
        "schema": SCHEMA,
        "policy": policy.name,
        "policy_digest": policy_digest(policy),
        "combinations": combinations,
        "request_types": list(policy.routing),
        "outcomes": outcomes,
        "outcome_count": len(outcomes),
        "not_reached_count": sum(not item["reached"] for item in outcomes),
    }


def render_coverage_markdown(coverage: dict[str, Any]) -> str:
    missing = [item for item in coverage["outcomes"] if not item["reached"]]
    types = len(coverage["request_types"])
    lines = [
        "# Policy coverage",
        "",
        f"_Policy: {_md_line(in_markdown(quoted(coverage['policy'])))}_",
        "",
        f"_Policy digest: `{coverage['policy_digest']}`_",
        "",
        f"{coverage['combinations']} combinations were decided: each of the {types} request "
        f"{'type' if types == 1 else 'types'} in the routing table and one that is not in it, with every value band, "
        "urgency, and personal data, non-EEA transfer, uncapped liability and missed SLA "
        "each set and not set.",
        "",
        f"## Not reached: {len(missing)} of {coverage['outcome_count']} outcomes",
        "",
    ]
    if missing:
        lines += [
            f"- {GROUPS[item['group']]} \"{_md_line(in_markdown(escaped(item['outcome'])))}\": "
            f"{_md_line(_shown_reason(item['reason']))}"
            for item in missing
        ]
    else:
        lines.append("Every queue, approval tier, referral and escalation is reached.")
    lines += ["", "## All outcomes", "", "| Kind | Outcome | Reached |", "| --- | --- | --- |"]
    lines += [
        f"| {GROUPS[item['group']]} | {_md_cell(in_markdown(quoted(item['outcome'])))} | {'yes' if item['reached'] else 'no'} |"
        for item in coverage["outcomes"]
    ]
    return "\n".join(lines) + "\n"
