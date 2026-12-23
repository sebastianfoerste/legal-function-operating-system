"""The rules a policy applies, as one table a person can read and sign off.

``legal-function-os policy show`` prints the approval matrix, what sets risk and priority,
the routing table, the service levels, the referrals and escalations, and the rules that no
policy sets, with the policy digest. The values are read from the policy and the texts
from ``rules.py``; tests compare every row with ``rules.decide``.

A sign-off is recorded by the person who gives it, in a key of their own in the policy
file. Such a key is not part of the digest, so the note leaves the digest it names
unchanged. The table records no sign-off.
"""

from __future__ import annotations

from typing import Any

from legal_function_os.approval_matrix import _md_cell, _md_line, _type_label, approval_ladder
from legal_function_os.policy import Policy, policy_digest
from legal_function_os.rules import (
    AI_GOVERNANCE,
    AI_PRIVACY_SPECIALIST,
    BLOCKER_ESCALATION,
    CORPORATE_COUNSEL,
    CORPORATE_TYPES,
    DISPUTE,
    DISPUTE_ESCALATION,
    IN_HOUSE,
    LITIGATION_COUNSEL,
    LOW_RISK_REASON,
    PERSONAL_DATA_REASON,
    RULES_VERSION,
    SLA_BREACH_ESCALATION,
    TRANSFER_REASON,
    UNCAPPED_REASON,
    URGENCIES,
    assess_priority,
    elevated_reason,
)

SCHEMA = "legal-function-os.decision-table.v1"
RISKS = ("LOW", "MEDIUM", "HIGH")

RULES_IN_CODE = (
    "Every approval chain starts with the Reviewer, and HIGH risk adds General Counsel whatever the value.",
    "Personal data with a non-EEA transfer is HIGH risk, and so is uncapped liability. Personal data alone is at least MEDIUM risk.",
    "The priority follows from urgency and risk, as the priority table shows.",
    "A non-EEA transfer decides the queue whatever the request type.",
    f"The rules name four request types themselves: {', '.join((DISPUTE, *CORPORATE_TYPES, AI_GOVERNANCE))}. Their referrals and the dispute escalation apply to a request that names the type, also when the routing table does not list it.",
    "A missed SLA and a HIGH-risk blocker are escalated under every policy. The policy sets no wording for these two or for a dispute.",
    "A request whose type is missing or not listed is flagged for manual triage.",
    'A request without a value band counts as the lowest band, and one without an urgency as "standard".',
)
SIGN_OFF_NOTE = (
    "This table records no sign-off and approves nothing. Whoever signs it off can record that in "
    'the policy file under a key of their own, for example `"x_approved_by"`, together with the '
    "digest. Keys that start with `x_` or `_` are not part of the digest, so the note does not "
    "change it. A change to any value that the policy sets does."
)


def _from(band: str) -> str:
    return f'Value band "{band}" or above'


def _dispute_from(band: str) -> str:
    return f'A dispute at value band "{band}" or above'


def _approval(policy: Policy) -> list[dict[str, Any]]:
    ladder = approval_ladder(policy)
    following = [step["adds"] for step in ladder[1:]] + [None]
    return [
        {"approver": step["adds"], "signs_off": step["when"], "next": after}
        for step, after in zip(ladder, following, strict=True)
    ]


def _risk(policy: Policy) -> list[dict[str, str]]:
    rows = [
        ("HIGH", "Personal data transferred outside the EEA", TRANSFER_REASON),
        ("HIGH", _from(policy.high_risk_from.value_band), policy.high_risk_from.text),
        ("HIGH", "Uncapped liability", UNCAPPED_REASON),
        (
            "HIGH",
            _dispute_from(policy.dispute_high_risk_from.value_band),
            policy.dispute_high_risk_from.text,
        ),
        ("MEDIUM", _from(policy.medium_risk_from.value_band), policy.medium_risk_from.text),
        ("MEDIUM", "Personal data processed", PERSONAL_DATA_REASON),
        *(
            ("MEDIUM", f"Request type {_type_label(name)}", elevated_reason(name))
            for name in policy.elevated_types
        ),
        ("LOW", "Otherwise", LOW_RISK_REASON),
    ]
    return [{"risk": risk, "when": when, "reason": reason} for risk, when, reason in rows]


def build_decision_table(policy: Policy) -> dict[str, Any]:
    """Everything ``policy`` and the rules decide, with the digest of the policy."""

    return {
        "schema": SCHEMA,
        "policy": policy.name,
        "description": policy.description,
        "policy_digest": policy_digest(policy),
        "rules_version": RULES_VERSION,
        "value_bands": list(policy.value_bands),
        "approval": _approval(policy),
        "risk": _risk(policy),
        "priority": [
            {"urgency": urgency}
            | {risk: assess_priority({"urgency": urgency}, risk) for risk in RISKS}
            for urgency in URGENCIES
        ],
        "routing": [
            *({"request": name, "queue": queue} for name, queue in policy.routing.items()),
            {"request": "A type that is not listed, or none", "queue": policy.unknown_type_queue},
            {
                "request": "Any request with a non-EEA transfer",
                "queue": policy.non_eea_transfer_queue,
            },
        ],
        "sla": [
            {
                "priority": priority,
                "response_hours": target.response_hours,
                "resolution_days": target.resolution_days,
            }
            for priority, target in policy.sla.items()
        ],
        "external_counsel": [
            {"when": _dispute_from(policy.dispute_counsel_from), "referral": LITIGATION_COUNSEL},
            {"when": f"Request type {' or '.join(CORPORATE_TYPES)}", "referral": CORPORATE_COUNSEL},
            {
                "when": f"Request type {AI_GOVERNANCE} with a non-EEA transfer",
                "referral": AI_PRIVACY_SPECIALIST,
            },
            {"when": "Otherwise", "referral": IN_HOUSE},
        ],
        "escalations": [
            {"when": "The SLA was missed", "escalation": SLA_BREACH_ESCALATION, "board_attention": "no"},
            {
                "when": "HIGH risk with urgency blocker",
                "escalation": BLOCKER_ESCALATION,
                "board_attention": "no",
            },
            {
                "when": _from(policy.board_awareness_from.value_band),
                "escalation": policy.board_awareness_from.text,
                "board_attention": "yes",
            },
            {
                "when": "Every dispute",
                "escalation": DISPUTE_ESCALATION,
                "board_attention": f'from value band "{policy.dispute_board_attention_from}"',
            },
        ],
        "rules_in_code": list(RULES_IN_CODE),
        "sign_off": SIGN_OFF_NOTE,
        # What the digest is computed from (docs/adr/0016-digests-and-share-approvals.md).
        "policy_document": policy.to_dict(),
    }


def _rows(headings: tuple[str, ...], rows: list[tuple[Any, ...]]) -> list[str]:
    return [
        "| " + " | ".join(headings) + " |",
        "| " + " | ".join("---" for _ in headings) + " |",
        *("| " + " | ".join(_md_cell(cell) for cell in row) + " |" for row in rows),
        "",
    ]


def render_decision_table_markdown(table: dict[str, Any]) -> str:
    lines = [
        "# Decision table",
        "",
        f"_Policy: {_md_line(table['policy'])}_",
        "",
        f"_Policy digest: `{table['policy_digest']}`_",
        "",
    ]
    if table["description"].strip():
        lines += [_md_line(table["description"]), ""]
    lines += [
        "Value bands, lowest first: " + ", ".join(_md_line(band) for band in table["value_bands"]) + ".",
        "",
        "## Approval matrix",
        "",
        "Who signs off before a request can close. A tier whose condition is not met is left out of the chain.",
        "",
        *_rows(
            ("Approver", "Signs off", "Then goes to"),
            [
                (row["approver"], row["signs_off"], row["next"] or "Nobody; the chain ends here")
                for row in table["approval"]
            ],
        ),
        "## Risk",
        "",
        "The highest risk that applies counts, and the decision names each reason for it.",
        "",
        *_rows(
            ("Risk", "When", "Reason given"),
            [(row["risk"], row["when"], row["reason"]) for row in table["risk"]],
        ),
        "## Priority by urgency and risk",
        "",
        *_rows(
            ("Urgency", *(f"{risk} risk" for risk in RISKS)),
            [(row["urgency"], *(row[risk] for risk in RISKS)) for row in table["priority"]],
        ),
        "## Service levels",
        "",
        *_rows(
            ("Priority", "Respond within, business hours", "Resolve within, business days"),
            [(row["priority"], row["response_hours"], row["resolution_days"]) for row in table["sla"]],
        ),
        "## Routing",
        "",
        *_rows(("Request type", "Queue"), [(row["request"], row["queue"]) for row in table["routing"]]),
        "## External counsel",
        "",
        *_rows(
            ("When", "Referral"),
            [(row["when"], row["referral"]) for row in table["external_counsel"]],
        ),
        "## Escalations",
        "",
        *_rows(
            ("When", "Escalation", "Board attention"),
            [(row["when"], row["escalation"], row["board_attention"]) for row in table["escalations"]],
        ),
        "## Rules that stay in code",
        "",
        f"No policy sets these; they are rules version {table['rules_version']}. The policy digest does not cover them; every decision digest covers the version.",
        "",
        *(f"- {rule}" for rule in table["rules_in_code"]),
        "",
        "## Sign-off",
        "",
        table["sign_off"],
    ]
    return "\n".join(lines) + "\n"
