"""A hash-chained log of what the rules decided for one request file, and its check.

``legal-function-os audit-trail export`` writes the intake, the routing and who must approve
under the rules for a request file as JSON lines, one record per line. Every record carries
the policy digest, the version of the rules and, for a request, its decision digest
(docs/adr/0016-digests-and-share-approvals.md), and the SHA-256 of the record before it.
The records therefore form a chain: one that is changed, removed, added or moved breaks
it. The first record is a header that counts the records, so records cut from the end
are missed too. ``legal-function-os audit-trail verify`` checks all of this and names
every problem with its line.

There are two layers. ``build_log`` chains the records of any log, and
``build_decision_log`` is the log of the decisions. ``verify_log`` checks either.

The hashes are not signatures: whoever can edit the file can change a record and recompute
the hashes from there to the end, and for the last record that is one hash. The hash of the
last record, the head, is therefore kept apart from the log and given to ``verify_log`` as
``expected_head``. The log records what the rules decided for an input under a policy and a
version of the rules. It does not record that a person approved anything, and it carries no
time: nothing here reads a clock, and the same input gives the same bytes on every run.
docs/AUDIT_TRAIL.md describes the format.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from legal_function_os.bundled import JsonLimitError, RepeatedKeyError, parse_json
from legal_function_os.canonical import canonical_digest, canonical_json, canonical_problems
from legal_function_os.policy import Policy, default_policy, policy_digest
from legal_function_os.rules import RULES_VERSION, decide
from legal_function_os.shared_space import build_shared_space, share_digest
from legal_function_os.validation import Issue

SCHEMA = "legal-function-os.audit-trail.v1"
VERIFICATION_SCHEMA = "legal-function-os.audit-trail-verification.v1"
LOG_FILE = "audit-trail.jsonl"
# The log of the decisions, as its header names it.
DECISION_LOG = "decisions"
HEADER = "header"
# The ten keys of every record, in the order docs/AUDIT_TRAIL.md lists them.
RECORD_KEYS = (
    "schema",
    "sequence",
    "kind",
    "request_id",
    "policy_digest",
    "rules_version",
    "decision_digest",
    "payload",
    "previous_hash",
    "record_hash",
)
# What a routing record copies from a decision, under the decision's own names.
ROUTING_FIELDS = (
    "risk",
    "priority",
    "queue",
    "sla_response_hours",
    "sla_resolution_days",
    "external_counsel",
    "escalations",
    "board_attention",
    "rationale",
)
NOT_CANONICAL = (
    "not the canonical text of its record (other spacing or key order, a repeated key or "
    "an escaped character); only the line ending may differ"
)
_DIGEST = re.compile(r"[0-9a-f]{64}")


class AuditTrailError(ValueError):
    """A log that does not verify; ``problems`` lists every reason, with its line."""

    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        self.problems = [problem_line(problem) for problem in result["problems"]]
        super().__init__("; ".join(self.problems))


def _is_digest(value: Any) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _is_whole(value: Any) -> bool:
    # A boolean is a whole number to Python and none to JSON.
    return type(value) is int


# What the values of a record have to be, whatever its kind: key, check, and the words for
# what is expected. The builder refuses what the check refuses, so every log that is built
# verifies.
_SHAPES: tuple[tuple[str, Callable[[Any], bool], str], ...] = (
    ("kind", lambda value: isinstance(value, str) and bool(value.strip()), "a string that is not empty"),
    ("request_id", lambda value: value is None or isinstance(value, str), "a string or null"),
    ("policy_digest", _is_digest, "64 lower-case hex digits"),
    ("rules_version", _is_whole, "a whole number"),
    ("decision_digest", lambda value: value is None or _is_digest(value), "64 lower-case hex digits or null"),
    ("payload", lambda value: isinstance(value, dict), "an object"),
)


def _kind(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "a string"
    return "an array" if isinstance(value, list) else "an object"


def _show(value: Any) -> str:
    """A value as a problem names it: a short text or a whole number as written, else its type."""

    if isinstance(value, str) and len(value) <= 80:
        return repr(value)
    if _is_whole(value):
        return str(value)
    return _kind(value)


def _shape_problems(record: Mapping[str, Any]) -> list[str]:
    return [
        f"{key}: expected {expected}, got {_show(record[key])}"
        for key, fits, expected in _SHAPES
        if not fits(record[key])
    ]


# --- Building ----------------------------------------------------------------


def build_log(
    log: str,
    policy: Policy,
    entries: Iterable[Mapping[str, Any]],
    header: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Chain ``entries`` into the log named ``log``: the header record, then one record each.

    An entry gives ``kind``, ``request_id`` (text or None), ``decision_digest`` (text or
    None) and ``payload`` (a JSON object). ``header`` adds to the payload of the header;
    its ``log``, ``policy`` and ``record_count`` are always set here. ``record_count``
    counts every record, the header included. Raises ValueError for an entry that is no
    record and for a value that has no canonical form.
    """

    items = list(entries)
    opening: dict[str, Any] = {
        "kind": HEADER,
        "request_id": None,
        "decision_digest": None,
        "payload": {**(header or {}), "log": log, "policy": policy.name, "record_count": len(items) + 1},
    }
    digest = policy_digest(policy)
    records: list[dict[str, Any]] = []
    previous: str | None = None
    for sequence, entry in enumerate([opening, *items], start=1):
        record: dict[str, Any] = {
            "schema": SCHEMA,
            "sequence": sequence,
            "kind": entry["kind"],
            "request_id": entry["request_id"],
            "policy_digest": digest,
            "rules_version": RULES_VERSION,
            "decision_digest": entry["decision_digest"],
            "payload": dict(entry["payload"]),
            "previous_hash": previous,
        }
        flaws = _shape_problems(record)
        if sequence > 1 and record["kind"] == HEADER:
            flaws.append(f"kind: {HEADER!r} is the kind of the first record only")
        if flaws:
            raise ValueError(f"record {sequence} of the log: " + "; ".join(flaws))
        previous = record["record_hash"] = canonical_digest(record)
        records.append(record)
    return records


def build_decision_log(
    requests: list[dict[str, Any]],
    policy: Policy | None = None,
    *,
    warnings: Iterable[Issue] = (),
    approvals: dict[str, dict[str, Any]] | None = None,
    period: str = "current period",
) -> list[dict[str, Any]]:
    """The decision log of ``requests``: per request an intake, a routing and an approval record.

    Everything in it is what ``decide`` returns for the request under ``policy`` (the
    bundled default without one). ``warnings`` are the validation warnings of the input
    (``ValidationReport.warnings``), and each request's own go into its intake record.
    With ``approvals``, a fourth record per request says how its share approval stands,
    as ``build_shared_space`` finds it. Who approved and the approver's note are never
    copied. The requests are expected to be valid: a log is written for an input only
    after validation has passed it.
    """

    rules = policy if policy is not None else default_policy()
    noted: dict[int, list[dict[str, Any]]] = {}
    for issue in warnings:
        if issue.index is not None:
            noted.setdefault(issue.index, []).append({"field": issue.field, "message": issue.message})
    shared = (
        build_shared_space(requests, approvals, period=period, policy=rules)["entries"]
        if approvals is not None
        else None
    )
    entries: list[dict[str, Any]] = []
    for index, request in enumerate(requests):
        decision = decide(request, rules)
        payloads: list[tuple[str, dict[str, Any]]] = [
            (
                "intake",
                {
                    "position": index + 1,
                    "title": decision.title,
                    "type": decision.type,
                    "outcome": "accepted",
                    "warnings": noted.get(index, []),
                },
            ),
            ("routing", {name: getattr(decision, name) for name in ROUTING_FIELDS}),
            (
                "approval",
                {
                    "approval_chain": list(decision.approval_chain),
                    "binding_approver": decision.approval_chain[-1],
                },
            ),
        ]
        if shared is not None:
            payloads.append(
                (
                    "share_approval",
                    {
                        "share_digest": share_digest(request, rules),
                        "approval_binding": shared[index]["approval_binding"],
                        "shared": shared[index]["shared"],
                    },
                )
            )
        entries += [
            {
                "kind": kind,
                "request_id": decision.request_id,
                "decision_digest": decision.decision_digest,
                "payload": payload,
            }
            for kind, payload in payloads
        ]
    return build_log(DECISION_LOG, rules, entries, {"period": period, "request_count": len(requests)})


def render_log(records: Iterable[Mapping[str, Any]]) -> str:
    """The log as JSON lines: the canonical text of each record, each line ended by a line feed."""

    return "".join(canonical_json(record) + "\n" for record in records)


def log_head(records: list[dict[str, Any]]) -> str:
    """The head of a log: the ``record_hash`` of its last record."""

    if not records:
        raise ValueError("a log without a record has no head")
    head: str = records[-1]["record_hash"]
    return head


# --- Verifying ---------------------------------------------------------------


def _inspect(line: str) -> tuple[dict[str, Any] | None, list[str]]:
    """The record a line holds and what is wrong with it on its own, or None and why the
    line cannot be read as a record."""

    try:
        item = parse_json(line)
    except json.JSONDecodeError as exc:
        return None, [f"not valid JSON: {exc.msg} (column {exc.colno})"]
    except RepeatedKeyError:
        item = json.loads(line)  # a record whose line is not its canonical text, as found below
    except JsonLimitError as exc:
        return None, [str(exc)]
    if not isinstance(item, dict):
        return None, [f"expected a JSON object (one record per line), got {_kind(item)}"]
    missing = [key for key in RECORD_KEYS if key not in item]
    unknown = [key for key in item if key not in RECORD_KEYS]
    if missing or unknown:
        found = [f"missing {', '.join(missing)}"] if missing else []
        found += [f"unknown {', '.join(_show(key) for key in unknown)}"] if unknown else []
        return None, ["expected exactly the ten keys of a record: " + "; ".join(found)]

    problems: list[str] = []
    reasons = canonical_problems(item)
    if reasons:
        problems.append(
            "not the canonical text of its record, which has none: "
            + "; ".join(f"{where}: {reason}" for where, reason in reasons)
        )
    elif canonical_json(item) != line:
        problems.append(NOT_CANONICAL)
    if item["schema"] != SCHEMA:
        problems.append(f"schema: expected {SCHEMA!r}, got {_show(item['schema'])}")
    problems += _shape_problems(item)
    if not reasons:
        content = {key: value for key, value in item.items() if key != "record_hash"}
        if canonical_digest(content) != item["record_hash"]:
            problems.append(
                "record_hash: not the digest of the record's content; the record was changed "
                "after it was written"
            )
    return item, problems


def _read(text: str, expected_head: str | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Every record that could be read, and the verification result."""

    problems: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    count = 0
    declared: int | None = None
    header_line: int | None = None
    # The record before the one being read: its line, and None once it could not be read.
    before_line: int | None = None
    before: dict[str, Any] | None = None
    # The sequence the next record has to carry.
    step = 1

    def note(line: int | None, record: dict[str, Any] | None, problem: str) -> None:
        sequence = record["sequence"] if record is not None else None
        problems.append(
            {"line": line, "sequence": sequence if _is_whole(sequence) else None, "problem": problem}
        )

    # Only a line feed ends a line. The canonical text writes U+2028, U+2029 and U+0085 as
    # they are, and str.splitlines() would cut a record in two at each of them.
    for number, raw in enumerate(text.removeprefix("\ufeff").split("\n"), start=1):
        line = raw[:-1] if raw.endswith("\r") else raw
        if not line.strip():
            continue
        count += 1
        record, found = _inspect(line)
        for problem in found:
            note(number, record, problem)
        if record is None:
            before_line, before, step = number, None, step + 1
            continue
        records.append(record)

        sequence = record["sequence"]
        if not _is_whole(sequence) or sequence != step:
            note(
                number,
                record,
                f"sequence: expected {step}, got {_show(sequence)}; a record was removed, added or moved",
            )
        step = sequence + 1 if _is_whole(sequence) else step + 1

        previous = record["previous_hash"]
        if before_line is None:
            if previous is not None:
                note(
                    number,
                    record,
                    "previous_hash: expected null in the first record; a record before it was removed",
                )
        elif before is None:
            note(
                number,
                record,
                f"previous_hash: not checked, because the record before it (line {before_line}) "
                "could not be read",
            )
        elif not isinstance(previous, str) or previous != before["record_hash"]:
            note(
                number,
                record,
                f"previous_hash: not the record_hash of the record before it (line {before_line}); "
                "that record was changed and its hash recomputed, or a record was removed, added "
                "or moved",
            )

        if count == 1:
            if record["kind"] != HEADER:
                note(
                    number,
                    record,
                    f"kind: the first record is not the header (expected {HEADER!r}, got "
                    f"{_show(record['kind'])}); the header was removed, or a record was put before it",
                )
            else:
                header_line = number
                payload = record["payload"]
                stated = payload.get("record_count") if isinstance(payload, dict) else None
                if _is_whole(stated):
                    declared = stated
                else:
                    note(
                        number,
                        record,
                        "payload.record_count: expected a whole number, the count of the records "
                        "of the log",
                    )
        elif record["kind"] == HEADER:
            note(number, record, "kind: a header is the first record of a log and stands nowhere else")
        before_line, before = number, record

    head: str | None = None
    if not count:
        note(None, None, "the file holds no record")
    else:
        if declared is not None and declared != count:
            note(
                header_line,
                records[0],
                f"payload.record_count: the header counts {_plural(declared, 'record')} and the "
                f"file holds {count}; records were removed from the end of the log or added to it",
            )
        if before is not None and isinstance(before["record_hash"], str):
            head = before["record_hash"]
        if expected_head is not None and before is None:
            note(
                before_line,
                None,
                "the last record could not be read, so the log has no head to compare with the "
                "expected head",
            )
        elif expected_head is not None and head != expected_head:
            note(
                before_line,
                before,
                "record_hash: the head of the log (the record_hash of its last record) is not the "
                "expected head; the log was rewritten after its head was noted, or it is another log",
            )
    # In the order of the file; what concerns the file as a whole comes last.
    problems.sort(key=lambda problem: (problem["line"] is None, problem["line"] or 0))
    result = {
        "schema": VERIFICATION_SCHEMA,
        "verified": not problems,
        "record_count": count,
        "declared_record_count": declared,
        "head": head,
        "expected_head": expected_head,
        "problems": problems,
    }
    return records, result


def verify_log(text: str, *, expected_head: str | None = None) -> dict[str, Any]:
    """Check the text of a log and report every problem with its line.

    A line ends at a line feed, a carriage return before it is dropped, and blank lines
    are skipped; lines are numbered as an editor shows them. Each line has to be the
    canonical text of a record with exactly the ten keys, each ``record_hash`` the digest
    of its record, each ``previous_hash`` the ``record_hash`` stored in the record before
    it, each ``sequence`` one more than the one before it, and the first record a header
    that counts the records the file holds. ``record_count`` in the result counts the
    lines that are not blank.

    With ``expected_head`` the hash of the last record has to be that value. This is the
    only check that catches a changed record once the hashes from there to the end were
    recomputed.
    """

    return _read(text, expected_head)[1]


def read_verified_log(text: str, *, expected_head: str | None = None) -> list[dict[str, Any]]:
    """The records of a log that verifies, the header first; AuditTrailError otherwise."""

    records, result = _read(text, expected_head)
    if not result["verified"]:
        raise AuditTrailError(result)
    return records


# --- Reporting ---------------------------------------------------------------


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def problem_line(problem: Mapping[str, Any]) -> str:
    """One problem of a verification result as a line of text, led by its line number."""

    if problem["line"] is None:
        return str(problem["problem"])
    return f"line {problem['line']}: {problem['problem']}"


def _md_line(value: Any) -> str:
    return " ".join(str(value).split())


def render_verification_markdown(result: Mapping[str, Any]) -> str:
    """The verification result for a reader: the verdict, every problem, and the head."""

    count, problems = result["record_count"], result["problems"]
    lines = ["# Audit trail verification", ""]
    if result["verified"]:
        lines += [
            f"Verified: {_plural(count, 'record')}. Every line is the canonical text of its "
            "record, every record carries the hash of the record before it, and the header "
            "counts as many records as the file holds.",
        ]
    else:
        lines += [f"Not verified: {_plural(len(problems), 'problem')} in {_plural(count, 'record')}.", ""]
        lines += [f"- {_md_line(problem_line(problem))}" for problem in problems]
    head, expected = result["head"], result["expected_head"]
    lines += ["", f"- Head: `{head}`" if head else "- Head: none, the last record could not be read"]
    if expected is None:
        lines += [
            "- Expected head: not given",
            "",
            "Without an expected head, a changed record passes once the hashes from there to the end are "
            "recomputed, and for the last record that is one hash. Pass `--head` with the head that "
            "was noted when the log was written.",
        ]
        shown = "This check does not show who wrote the file."
    else:
        lines += [f"- Expected head: `{_md_line(expected)}` ({'the same' if head == expected else 'not the same'})"]
        shown = (
            "This check shows whether the file is the one that was written; it does not show who "
            "wrote it."
        )
    lines += [
        "",
        f"The hashes are not signatures. {shown} The log records what the rules decided for an "
        "input under a policy and a version of the rules, not that a person approved anything.",
    ]
    return "\n".join(lines) + "\n"
