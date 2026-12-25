"""Aggregates per-request decisions into a board-ready legal operations pack."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from legal_function_os.policy import Policy, default_policy, policy_digest
from legal_function_os.rules import IN_HOUSE, RULES_VERSION, Decision, decide
from legal_function_os.shared_space import build_shared_space
from legal_function_os.value_report import render_value_lines

DISCLAIMER = (
    "Board pack generated from deterministic legal-operations rules over synthetic "
    "requests. It is a management and triage artifact, not legal advice, and does not "
    "establish a lawyer-client relationship."
)
TRIAGE_NOTE = (
    "Triage generated from deterministic legal-operations rules. It is a management and "
    "triage artifact, not legal advice, and every consequential decision requires human review."
)

SHARE_DIGEST_NOTE = (
    "An approval to show a request's status to its requester records the share digest as "
    "`share_digest`. It stops counting once a value it covers changes in the request, the "
    "policy or the rules."
)


@dataclass
class BoardPack:
    title: str
    period: str
    policy: str
    policy_digest: str
    totals: dict[str, Any]
    by_type: dict[str, int]
    by_priority: dict[str, int]
    by_risk: dict[str, int]
    by_queue: dict[str, int]
    approvals_pending: dict[str, int]
    external_referrals: list[dict[str, str]]
    board_attention: list[dict[str, str]]
    sla_breaches: list[dict[str, str]]
    # The summary of the shared space for the approvals the pack was given, or None.
    share_approvals: dict[str, int] | None
    # What build_value_report() gives for the sources the pack was given, or None.
    value_report: dict[str, Any] | None
    decisions: list[Decision]

    def to_dict(self) -> dict[str, Any]:
        d = {
            "title": self.title,
            "period": self.period,
            "policy": self.policy,
            "policy_digest": self.policy_digest,
            "rules_version": RULES_VERSION,
            "disclaimer": DISCLAIMER,
            "totals": self.totals,
            "by_type": self.by_type,
            "by_priority": self.by_priority,
            "by_risk": self.by_risk,
            "by_queue": self.by_queue,
            "approvals_pending": self.approvals_pending,
            "external_referrals": self.external_referrals,
            "board_attention": self.board_attention,
            "sla_breaches": self.sla_breaches,
            "share_approvals": self.share_approvals,
            "value_report": self.value_report,
            "decisions": [dec.to_dict() for dec in self.decisions],
        }
        return d


def build_board_pack(
    requests: list[dict],
    period: str = "current period",
    policy: Policy | None = None,
    approvals: dict[str, dict[str, Any]] | None = None,
    value_report: dict[str, Any] | None = None,
) -> BoardPack:
    """The pack for ``requests``; ``approvals`` (share approvals by request id) are counted,
    and ``value_report`` (see value_report.py) is shown as it is."""

    applied = policy if policy is not None else default_policy()
    decisions = [decide(r, applied) for r in requests]

    by_type = dict(Counter(d.type for d in decisions))
    by_priority = dict(Counter(d.priority for d in decisions))
    by_risk = dict(Counter(d.risk for d in decisions))
    by_queue = dict(Counter(d.queue for d in decisions))

    approvals_pending: Counter = Counter()
    for d in decisions:
        # The highest tier in the chain is the binding approver.
        approvals_pending[d.approval_chain[-1]] += 1

    external_referrals = [
        {"id": d.request_id, "title": d.title, "referral": d.external_counsel}
        for d in decisions
        if d.external_counsel != IN_HOUSE
    ]
    board_attention = [
        {"id": d.request_id, "title": d.title, "risk": d.risk, "type": d.type}
        for d in decisions
        if d.board_attention
    ]
    sla_breaches = [
        {"id": r.get("id", "REQ-?"), "title": r.get("title", "")}
        for r in requests
        if r.get("sla_breached")
    ]

    totals = {
        "requests": len(decisions),
        "high_risk": by_risk.get("HIGH", 0),
        "external_referrals": len(external_referrals),
        "board_attention_items": len(board_attention),
        "sla_breaches": len(sla_breaches),
        "gc_approvals_required": sum(1 for d in decisions if "General Counsel" in d.approval_chain),
    }

    return BoardPack(
        title="Legal Function: Board Operations Pack",
        period=period,
        policy=applied.name,
        policy_digest=policy_digest(applied),
        totals=totals,
        by_type=by_type,
        by_priority=by_priority,
        by_risk=by_risk,
        by_queue=by_queue,
        approvals_pending=dict(approvals_pending),
        external_referrals=external_referrals,
        board_attention=board_attention,
        sla_breaches=sla_breaches,
        share_approvals=(
            None if approvals is None else build_shared_space(requests, approvals, policy=applied)["summary"]
        ),
        value_report=value_report,
        decisions=decisions,
    )


def _kv_table(title: str, data: dict[str, Any]) -> list[str]:
    lines = [f"### {title}", "", "| Key | Count |", "| --- | --- |"]
    for k, v in sorted(data.items(), key=lambda kv: (-kv[1] if isinstance(kv[1], int) else 0, str(kv[0]))):
        lines.append(f"| {k} | {v} |")
    lines.append("")
    return lines


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return singular if count == 1 else (plural or singular + "s")


def _policy_lines(policy: str, digest: str) -> list[str]:
    return [f"_Policy: {' '.join(policy.split())}_", "", f"_Policy digest: `{digest}`_", ""]


def _share_approval_lines(counts: dict[str, int]) -> list[str]:
    stale, unverifiable = counts["approval_stale"], counts["approval_unverifiable"]
    lines = [
        "## Share approvals",
        "",
        f"- **{counts['shared']}** of {counts['total']} {_plural(counts['total'], 'request')} "
        "released to the requester",
        f"- **{stale}** {_plural(stale, 'approval does', 'approvals do')} not match the current "
        f"digest · **{unverifiable}** {_plural(unverifiable, 'approval records', 'approvals record')} "
        "no digest",
    ]
    if stale or unverifiable:
        # Right for a value that changed and for a digest taken under another policy.
        lines.append(
            "- Such a request is withheld until it is approved again against its current digest, "
            "the one `legal-function-os triage` prints under the policy of this pack"
        )
    return [*lines, ""]


def render_markdown(pack: BoardPack) -> str:
    t = pack.totals
    lines: list[str] = []
    lines.append(f"# {pack.title}")
    lines.append("")
    lines.append(f"_Period: {pack.period}_")
    lines.append("")
    lines.extend(_policy_lines(pack.policy, pack.policy_digest))
    lines.append("## Executive summary")
    lines.append("")
    lines.append(
        f"- **{t['requests']}** legal {_plural(t['requests'], 'request')} handled · "
        f"**{t['high_risk']}** high-risk"
    )
    lines.append(
        f"- **{t['gc_approvals_required']}** require GC sign-off · "
        f"**{t['board_attention_items']}** flagged for board attention"
    )
    lines.append(
        f"- **{t['external_referrals']}** external-counsel "
        f"{_plural(t['external_referrals'], 'referral')} · "
        f"**{t['sla_breaches']}** SLA {_plural(t['sla_breaches'], 'breach', 'breaches')}"
    )
    lines.append("")

    if pack.value_report is not None:
        lines.extend(render_value_lines(pack.value_report))

    if pack.board_attention:
        lines.append("## Board attention")
        lines.append("")
        lines.append("| ID | Title | Risk | Type |")
        lines.append("| --- | --- | --- | --- |")
        for item in pack.board_attention:
            lines.append(f"| {item['id']} | {item['title']} | {item['risk']} | {item['type']} |")
        lines.append("")

    if pack.sla_breaches:
        lines.append("## SLA breaches")
        lines.append("")
        for item in pack.sla_breaches:
            lines.append(f"- {item['id']}: {item['title']}")
        lines.append("")

    if pack.external_referrals:
        lines.append("## External-counsel referrals")
        lines.append("")
        lines.append("| ID | Title | Referral |")
        lines.append("| --- | --- | --- |")
        for item in pack.external_referrals:
            lines.append(f"| {item['id']} | {item['title']} | {item['referral']} |")
        lines.append("")

    if pack.share_approvals is not None:
        lines.extend(_share_approval_lines(pack.share_approvals))

    lines.extend(_kv_table("By risk", pack.by_risk))
    lines.extend(_kv_table("By priority", pack.by_priority))
    lines.extend(_kv_table("By queue", pack.by_queue))
    lines.extend(_kv_table("By type", pack.by_type))
    lines.extend(_kv_table("Pending approvals (binding tier)", pack.approvals_pending))

    lines.append("## Request register")
    lines.append("")
    lines.append("| ID | Title | Risk | Priority | Queue | Approver | Counsel |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for d in pack.decisions:
        lines.append(
            f"| {d.request_id} | {d.title} | {d.risk} | {d.priority} | {d.queue} | "
            f"{d.approval_chain[-1]} | {d.external_counsel} |"
        )
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(f"_{DISCLAIMER}_")
    lines.append("")
    return "\n".join(lines)


def render_triage_markdown(
    decisions: list[Decision],
    policy: Policy | None = None,
    share_digests: dict[str, str] | None = None,
) -> str:
    """Render per-request decisions: the outcome, then the reasons behind it.

    ``share_digests`` holds the share digest of each request by its id (shared_space.py).
    """

    noun = "request" if len(decisions) == 1 else "requests"
    lines = [f"# Legal request triage: {len(decisions)} {noun}", ""]
    if policy is not None:
        lines.extend(_policy_lines(policy.name, policy_digest(policy)))
    for d in decisions:
        lines.append(f"## {d.request_id}: {d.title}")
        lines.append("")
        lines.append(f"- **Risk** {d.risk} · **Priority** {d.priority} · **Queue** {d.queue}")
        lines.append(
            f"- **SLA** respond within {d.sla_response_hours} business hours, "
            f"resolve within {d.sla_resolution_days} business days"
        )
        lines.append(f"- **Approval chain** {' → '.join(d.approval_chain)}")
        lines.append(f"- **External counsel** {d.external_counsel}")
        if d.escalations:
            lines.append(f"- **Escalations** {' '.join(d.escalations)}")
        if d.board_attention:
            lines.append("- **Board attention** yes")
        lines.append("")
        lines.append("Why:")
        lines.append("")
        lines.extend(f"- {reason}" for reason in d.rationale)
        lines.append("")
        lines.append(f"Decision digest: `{d.decision_digest}`")
        lines.append("")
        if share_digests:
            lines.append(f"Share digest: `{share_digests[d.request_id]}`")
            lines.append("")
    if decisions and share_digests:
        lines.append(SHARE_DIGEST_NOTE)
        lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(f"_{TRIAGE_NOTE}_")
    lines.append("")
    return "\n".join(lines)
