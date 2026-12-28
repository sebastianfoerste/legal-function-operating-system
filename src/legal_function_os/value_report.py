"""Throughput, SLA attainment and the AI-assisted share for the board pack.

Throughput and SLA attainment are taken from an output of the outcome control tower, which
measures them from a service-event ledger; nothing is measured here, and no ledger is read.
The AI-assisted share counts the requests with an approved action in the log of the agent
registry (``agent_registry.py``).

What is not known is ``None`` and never 0. A figure without its source is not measured, a
rate over no measured request has no value, and a request without an agent action on record
is unknown, because a log cannot show the use of a tool nobody recorded. So the AI-assisted
share is given only when every request has a record, and else as a lower bound, rounded down so
that it is never above what is known. No monetary figure is read or reported.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

NO_LEDGER = "not measured, no service-event ledger was given"
NO_AGENT_LOG = "not known, no log of agent actions was given"


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def _attainment(rows: list[dict[str, Any]], key: str) -> dict[str, Any]:
    found = Counter(row[key] for row in rows)
    met, breached = found["met"], found["breached"]
    return {
        "met": met,
        "measured": met + breached,
        # Open or without a first response; a request closed without completion has no
        # resolution target and is in neither count.
        "not_measured": found["unmeasured"] + found["open"],
        "attainment": _rate(met, met + breached),
    }


def build_value_report(
    requests: list[dict[str, Any]],
    *,
    tower: Mapping[str, Any] | None = None,
    assisted: set[str] | None = None,
) -> dict[str, Any]:
    """The report for ``requests``; each part is None without its source.

    ``tower`` is the output of the control tower for the same requests and policy.
    ``assisted`` holds the ids ``agent_registry.assisted_requests`` returns.
    """

    report: dict[str, Any] = dict.fromkeys(
        ("as_of_utc", "throughput", "response_sla", "resolution_sla", "ai_assisted")
    )
    if tower is not None:
        summary, rows = tower["executive_summary"], tower["requests"]
        report["as_of_utc"] = tower["generated_at_utc"]
        report["throughput"] = {
            "requests": summary["requests"],
            "completed": summary["completed_requests"],
            "open": summary["open_requests"],
            # The first ledger format cannot record it (ADR 0015), so it is not known there.
            "closed_without_completion": summary.get("closed_without_completion_requests"),
            "rate": summary["throughput_rate"],
        }
        report["response_sla"] = _attainment(rows, "response_sla")
        report["resolution_sla"] = _attainment(rows, "resolution_sla")
    if assisted is not None:
        total = len(requests)
        recorded = sum(1 for request in requests if request["id"] in assisted)
        report["ai_assisted"] = {
            "requests": total,
            "recorded": recorded,
            "not_known": total - recorded,
            "share": _rate(recorded, total) if recorded == total else None,
            "share_at_least": recorded * 1000 // total / 1000 if recorded else None,
        }
    return report


def _percent(rate: float) -> str:
    return f"{rate * 100:.1f}%"


def _sla_line(name: str, part: Mapping[str, Any] | None) -> str:
    if part is None:
        return f"- {name}: {NO_LEDGER}"
    waiting = f"; **{part['not_measured']}** not measured" if part["not_measured"] else ""
    if part["attainment"] is None:
        return f"- {name}: no request measured{waiting}"
    return (
        f"- {name}: **{_percent(part['attainment'])}** "
        f"({part['met']} of {part['measured']} measured{waiting})"
    )


def _throughput_line(part: Mapping[str, Any] | None) -> str:
    if part is None:
        return f"- Throughput: {NO_LEDGER}"
    closed = part["closed_without_completion"]
    return (
        f"- Throughput: **{part['completed']}** of {part['requests']} completed "
        f"(**{_percent(part['rate'])}**) · **{part['open']}** open"
        + (f" · **{closed}** closed without completion" if closed is not None else "")
    )


def _ai_line(part: Mapping[str, Any] | None) -> str:
    if part is None:
        return f"- AI-assisted share: {NO_AGENT_LOG}"
    if part["share"] is not None:
        return f"- AI-assisted share: **{_percent(part['share'])}**, every request has an approved agent action on record"
    lead = "not known" if part["share_at_least"] is None else f"at least **{_percent(part['share_at_least'])}**"
    return (
        f"- AI-assisted share: {lead} ({part['recorded']} of {part['requests']} requests with an "
        f"approved agent action on record; the other **{part['not_known']}** are unknown, not zero)"
    )


def render_value_lines(report: Mapping[str, Any]) -> list[str]:
    """The section of the board pack, every part named also where it is not known."""

    lines = ["## Service outcomes", ""]
    if report["as_of_utc"]:
        lines += [f"_Measured from the service-event ledger as of {report['as_of_utc']}_", ""]
    lines += [
        _throughput_line(report["throughput"]),
        _sla_line("Response SLA attainment", report["response_sla"]),
        _sla_line("Resolution SLA attainment", report["resolution_sla"]),
        _ai_line(report["ai_assisted"]),
    ]
    if report["response_sla"] is not None:
        lines += [
            "",
            "Attainment is measured from the ledger. The SLA breaches in the executive summary are "
            "the requests flagged `sla_breached` in the request log, so the two can differ.",
        ]
    return [*lines, ""]
