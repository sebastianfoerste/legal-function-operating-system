"""Command-line entry point.

    legal-function-os                     board pack for the bundled synthetic requests
    legal-function-os triage --input requests.csv
    legal-function-os board-pack --input requests.json --out reports
    legal-function-os validate --input requests.csv --format json
    legal-function-os intake-page --out reports  writes a page that saves a request file
    legal-function-os message-drafts --input export.jsonl --out drafts  request drafts for legal
    legal-function-os request-import --input tickets.csv --out import  a request CSV and a review
    legal-function-os dpa-review --input agreements.json
    legal-function-os capacity --input requests.json --scenarios scenarios.json
    legal-function-os control-tower --input requests.json --events events.json --config config.json
    legal-function-os audit-trail export --input requests.csv --out logs
    legal-function-os audit-trail verify logs/audit-trail.jsonl --head DIGEST
    legal-function-os agents show         the registered AI agents and their limits
    legal-function-os agents log --input requests.csv --registry agents.json --actions actions.json
    legal-function-os init                writes policy.json from a short interview
    legal-function-os triage --policy policy.json --input requests.csv

``python -m legal_function_os`` runs the same commands. Each command prints Markdown,
or JSON with ``--format json``, and ``--out DIR`` writes the same artifacts as files.
``--policy`` applies your own value bands, queues, SLAs and thresholds instead of the
bundled defaults. Without a command, the original all-in-one flags still work unchanged.

Board-attention items are reported, not treated as failures: the exit status is 0
unless --fail-on-breach is given and there are SLA breaches (status 1), or the input
is invalid (status 2).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from legal_function_os import __version__
from legal_function_os.agent_registry import LOG_FILE as ACTION_LOG_FILE
from legal_function_os.agent_registry import (
    AgentFileError,
    AgentRegistry,
    assisted_requests,
    build_action_log,
    build_registry_view,
    load_actions,
    load_registry,
    outcome_counts,
    registry_notes,
    render_registry_markdown,
    write_registry_view,
)
from legal_function_os.agent_run import build_agent_runs
from legal_function_os.approval_matrix import (
    build_approval_matrix,
    render_approval_markdown,
    write_approval_matrix,
)
from legal_function_os.audit_trail import (
    LOG_FILE,
    AuditTrailError,
    build_decision_log,
    log_head,
    render_log,
    render_verification_markdown,
    verify_log,
)
from legal_function_os.board_pack import build_board_pack, render_markdown, render_triage_markdown
from legal_function_os.bundled import (
    JsonLimitError,
    bundled_path,
    not_in_encoding,
    not_utf8,
    parse_json,
    read_utf8,
    unwritable,
)
from legal_function_os.canonical import has_unpaired_surrogate, printable
from legal_function_os.capacity_simulator import (
    build_capacity_simulation,
    render_capacity_markdown,
)
from legal_function_os.collaboration_workspace import build_collaboration_workspace, render_portal
from legal_function_os.contract_intelligence import (
    build_dpa_review,
    check_dpa_documents,
    render_dpa_markdown,
)
from legal_function_os.decision_table import build_decision_table, render_decision_table_markdown
from legal_function_os.intake import InputError, load_requests
from legal_function_os.intake_page import (
    IntakeGuidanceError,
    IntakeQuestionsError,
    add_guidance,
    build_intake_form,
    load_intake_guidance,
    load_intake_questions,
    render_intake_markdown,
    write_intake_page,
)
from legal_function_os.message_drafts import (
    MessageExportError,
    build_message_drafts,
    load_message_export,
    read_messages,
    render_message_drafts_json,
    render_message_drafts_markdown,
    summary_line,
    write_message_drafts,
)
from legal_function_os.outcome_control_tower import (
    build_outcome_control_tower,
    render_outcome_markdown,
    write_outcome_artifacts,
)
from legal_function_os.policy import (
    Policy,
    PolicyError,
    load_policy,
    policy_digest,
    render_policy_json,
    type_notes,
)
from legal_function_os.policy_coverage import build_policy_coverage, render_coverage_markdown
from legal_function_os.policy_init import InterviewError, run_interview
from legal_function_os.request_import import (
    ImportFormatError,
    build_request_import,
    load_export,
    render_review_json,
    render_review_markdown,
    write_request_import,
)
from legal_function_os.request_import import summary_line as import_summary_line
from legal_function_os.rules import RULES_VERSION, decide
from legal_function_os.shared_space import MIN_NOTE_LENGTH, build_shared_space, share_digest
from legal_function_os.validation import ValidationReport, validate_requests
from legal_function_os.value_report import build_value_report
from legal_function_os.visible_text import quoted
from legal_function_os.workspace import build_legal_function_workspace

PROG = "legal-function-os"
INPUT_FORMAT_URL = (
    "https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/"
    "docs/INPUT_FORMAT.md"
)
POLICY_FORMAT_URL = (
    "https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/"
    "docs/CUSTOMIZE.md"
)
TRIAGE_SCHEMA = "legal-function-os.triage.v1"
POLICY_HELP = (
    "Policy JSON with your value bands, queues, SLAs and thresholds (write one with "
    f"'{PROG} init'; see docs/CUSTOMIZE.md). Default: the bundled illustrative policy."
)
INPUT_HELP = (
    "Requests: a JSON array, or a .csv file with one request per row (see "
    "docs/INPUT_FORMAT.md); - reads JSON from standard input. Default: the bundled "
    "synthetic requests."
)
MESSAGES_HELP = (
    "A message export: JSON lines, one message per line, every sender a syn- handle (see "
    "docs/INPUT_FORMAT.md). Default: the bundled synthetic export."
)
EXPORT_HELP = (
    "An export of a form or ticketing tool: a .csv file with a header row, or a JSON array of "
    "objects (see docs/INPUT_FORMAT.md). Default: the bundled synthetic export."
)


class _Failure(Exception):
    """Stop a command with an exit status after its message has been printed."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


def _error(message: str) -> _Failure:
    print(f"error: {message}", file=sys.stderr)
    return _Failure(2)


def _json(payload: Any) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _read_json(path: str, what: str, entry: str = "entry") -> Any:
    try:
        return parse_json(read_utf8(path), entry=entry)
    except OSError as exc:
        raise _error(f"cannot read {what} {path}: {exc.strerror or exc}") from None
    except UnicodeDecodeError as exc:
        raise _error(f"cannot read {what} {path}: {not_utf8(exc)}") from None
    except json.JSONDecodeError as exc:
        raise _error(f"{what} {path} is not valid JSON: {exc}") from None
    except JsonLimitError as exc:
        raise _error(f"{what} {path}: {exc}") from None


def _read_log(path: str, what: str) -> str:
    try:
        return read_utf8(path)
    except OSError as exc:
        raise _error(f"cannot read {what} {path}: {exc.strerror or exc}") from None
    except UnicodeDecodeError as exc:
        raise _error(f"cannot read {what} {path}: {not_utf8(exc)}") from None


def _read_side_input(path: str, what: str, entry: str = "entry") -> Any:
    """A JSON file of the all-in-one command other than the requests and the policy."""

    try:
        return parse_json(read_utf8(path), entry=entry)
    except UnicodeDecodeError as exc:
        reason = f"{path}: {not_utf8(exc)}"
    except JsonLimitError as exc:
        reason = f"{path}: {exc}"
    except (OSError, json.JSONDecodeError) as exc:
        reason = str(exc)
    print(f"Invalid {what} input: {reason}", file=sys.stderr)
    raise _Failure(2)


def _build(
    build: Callable[..., dict[str, Any]], what: str, *inputs: Any, refusal: str = "error: invalid"
) -> dict[str, Any]:
    """What ``build`` makes of its ``inputs``. A file it cannot use ends in words.

    It names the field of a wrong value itself, in a ValueError. The other errors are for a
    value that nobody thought of.
    """

    try:
        return build(*inputs)
    except (ValueError, TypeError, LookupError, AttributeError, ArithmeticError, RecursionError) as exc:
        print(f"{refusal} {what} input: {exc}", file=sys.stderr)
        raise _Failure(2) from None


def _check_outputs(folders: list[str | None], files: list[str | None] | None = None) -> None:
    """Refuse an output that cannot be written before anything is."""

    problem = unwritable(folders, files or [])
    if problem:
        raise _error(problem)


def _write_file(path: str, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_json(payload), encoding="utf-8")


def _load_policy(path: str | None) -> Policy:
    """Read and check a policy file, printing every problem; None is the bundled default.

    A request type that would not read as itself is no problem, and it is named in a note.
    """

    try:
        policy = load_policy(path)
    except PolicyError as exc:
        for problem in exc.problems:
            print(f"error: {exc.source}: {problem}", file=sys.stderr)
        print(
            f"The policy cannot be applied. Nothing was written. Policy format: {POLICY_FORMAT_URL}",
            file=sys.stderr,
        )
        raise _Failure(2) from None
    if path is not None:
        print(f"note: applying policy {policy.name!r} from {path}", file=sys.stderr)
        for note in type_notes(policy):
            print(f"note: {note}", file=sys.stderr)
    return policy


def _load_valid_requests(
    path: str | None, policy: Policy | None = None
) -> tuple[list[dict[str, Any]], ValidationReport]:
    """Read and validate requests, printing notes and problems to standard error."""

    try:
        loaded = load_requests(path)
    except InputError as exc:
        raise _error(str(exc)) from None
    for note in loaded.notes:
        print(f"note: {note}", file=sys.stderr)
    report = validate_requests(loaded.requests, policy)
    for line in report.lines(loaded.locate):
        print(line, file=sys.stderr)
    if not report.ok:
        print(
            f"{report.summary()}. Nothing was written. Request format: {INPUT_FORMAT_URL}",
            file=sys.stderr,
        )
        raise _Failure(2)
    return loaded.requests, report


APPROVALS_HELP = (
    "JSON file mapping a request id to a documented share approval: approved_by, a note of at "
    f"least {MIN_NOTE_LENGTH} visible characters and the share_digest that '{PROG} triage' prints "
    "for the request with the same --policy (see docs/CLI.md)."
)


def _load_approvals(path: str) -> dict[str, dict[str, Any]]:
    """Read a share-approvals file. An empty entry means no approval."""

    approvals = _read_json(path, "approvals")
    if not isinstance(approvals, dict) or any(v and not isinstance(v, dict) for v in approvals.values()):
        raise _error(f"approvals {path}: expected an object that maps a request id to an approval object")
    for request_id, approval in approvals.items():
        recorded = approval.get("share_digest") if approval else None
        if recorded in (None, ""):
            continue
        if not isinstance(recorded, str) or not re.fullmatch(r"[0-9a-f]{64}", recorded):
            raise _error(
                f"approvals {path}: {request_id}: share_digest: expected 64 lower-case hex digits, "
                f"as '{PROG} triage' prints them"
            )
    return approvals


def _note_approvals(space: dict[str, Any], approvals: dict[str, dict[str, Any]]) -> None:
    """Name each approval of the file that is used for nothing, and each request that is
    withheld although an approval for it is documented."""

    bindings = {entry["request_id"]: entry["approval_binding"] for entry in space["entries"]}
    for request_id, approval in approvals.items():
        if not approval:
            continue  # an empty entry is no approval
        if request_id not in bindings:
            reason = "no such request in the log"
        elif bindings[request_id] is None:
            reason = f"it needs a name and a note of at least {MIN_NOTE_LENGTH} visible characters"
        else:
            continue
        print(f"note: approval for {quoted(printable(request_id))} is not used: {reason}", file=sys.stderr)
    for entry in space["entries"]:
        if entry["approval_note"]:
            print(f"note: {entry['request_id']} is withheld: {entry['approval_note']}", file=sys.stderr)


def _label(text: str) -> str:
    """A label from the command line. Bytes that are no text there arrive as surrogates."""

    if has_unpaired_surrogate(text):
        raise argparse.ArgumentTypeError(f'"{printable(text)}" is not UTF-8 text')
    return text


def _emit(text: str) -> None:
    sys.stdout.write(text if text.endswith("\n") else text + "\n")


def _write(out_dir: str, files: dict[str, str]) -> None:
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (directory / name).write_text(text, encoding="utf-8")
        print(f"wrote {directory / name}", file=sys.stderr)


# --- Commands ----------------------------------------------------------------


def _triage(args: argparse.Namespace) -> int:
    policy = _load_policy(args.policy)
    requests, report = _load_valid_requests(args.input, policy)
    decisions = [decide(request, policy) for request in requests]
    if args.id:
        known = {decision.request_id for decision in decisions}
        unknown = [request_id for request_id in args.id if request_id not in known]
        if unknown:
            raise _error(f"no request with id {', '.join(unknown)} in the input")
        decisions = [decision for decision in decisions if decision.request_id in args.id]
    shown = {decision.request_id for decision in decisions}
    share_digests = {
        request["id"]: share_digest(request, policy) for request in requests if request["id"] in shown
    }
    if args.format == "json":
        _emit(
            _json(
                {
                    "schema": TRIAGE_SCHEMA,
                    "policy": policy.name,
                    "policy_digest": policy_digest(policy),
                    "rules_version": RULES_VERSION,
                    "request_count": len(decisions),
                    "decisions": [decision.to_dict() for decision in decisions],
                    "share_digests": share_digests,
                    "warnings": [issue.to_dict() for issue in report.warnings],
                }
            )
        )
    else:
        _emit(render_triage_markdown(decisions, policy, share_digests))
    return 0


def _value_report(
    args: argparse.Namespace, requests: list[dict[str, Any]], policy: Policy
) -> dict[str, Any] | None:
    """The service outcomes the board pack was given sources for, or None without any."""

    if (args.events is None) != (args.config is None):
        raise _error("--events and --config must be given together")
    if args.events is None and args.agent_log is None:
        return None
    tower = assisted = None
    if args.events is not None:
        ledger = _read_json(args.events, "service event ledger")
        config = _read_json(args.config, "outcome configuration")
        tower = _build(
            build_outcome_control_tower, "outcome control tower", requests, ledger, config, policy
        )
    if args.agent_log is not None:
        text = _read_log(args.agent_log, "agent action log")
        try:
            assisted = assisted_requests(text, requests, policy)
        except (AuditTrailError, AgentFileError) as exc:
            for problem in exc.problems:
                print(f"error: agent action log {args.agent_log}: {problem}", file=sys.stderr)
            raise _error("the agent action log cannot be used. Nothing was written.") from None
    return build_value_report(requests, tower=tower, assisted=assisted)


def _board_pack(args: argparse.Namespace) -> int:
    policy = _load_policy(args.policy)
    requests, _ = _load_valid_requests(args.input, policy)
    approvals = _load_approvals(args.approvals) if args.approvals is not None else None
    if approvals is not None:
        _note_approvals(build_shared_space(requests, approvals, policy=policy), approvals)
    pack = build_board_pack(
        requests,
        period=args.period,
        policy=policy,
        approvals=approvals,
        value_report=_value_report(args, requests, policy),
    )
    markdown, payload = render_markdown(pack), _json(pack.to_dict())
    if args.out:
        _write(args.out, {"board-pack.md": markdown, "board-pack.json": payload})
    else:
        _emit(payload if args.format == "json" else markdown)
    if args.fail_on_breach and pack.totals["sla_breaches"] > 0:
        return 1
    return 0


def _intake_page(args: argparse.Namespace) -> int:
    policy = _load_policy(args.policy)
    try:
        questions, source = load_intake_questions(args.questions)
        form = build_intake_form(questions, policy, source)
    except IntakeQuestionsError as exc:
        for problem in exc.problems:
            print(f"error: {exc.source}: {problem}", file=sys.stderr)
        print("The intake questions cannot be used. Nothing was written.", file=sys.stderr)
        raise _Failure(2) from None
    except PolicyError as exc:
        for problem in exc.problems:
            print(f"error: {exc.source}: {problem}", file=sys.stderr)
        print("The policy cannot be used for the intake page. Nothing was written.", file=sys.stderr)
        raise _Failure(2) from None
    if args.guidance is not None:
        try:
            guidance, source = load_intake_guidance(args.guidance)
            form = add_guidance(form, guidance, source)
        except IntakeGuidanceError as exc:
            for problem in exc.problems:
                print(f"error: {exc.source}: {problem}", file=sys.stderr)
            print("The intake guidance cannot be used. Nothing was written.", file=sys.stderr)
            raise _Failure(2) from None
    for note in form["notes"]:
        print(f"note: {note}", file=sys.stderr)
    if args.out:
        for path in write_intake_page(form, Path(args.out)).values():
            print(f"wrote {path}", file=sys.stderr)
    else:
        _emit(_json(form) if args.format == "json" else render_intake_markdown(form))
    return 0


def _message_drafts(args: argparse.Namespace) -> int:
    policy = _load_policy(args.policy)
    try:
        text, source = load_message_export(args.input)
        messages = read_messages(text, source)
    except MessageExportError as exc:
        for problem in exc.problems:
            print(f"error: {exc.source}: {problem}", file=sys.stderr)
        print("The message export cannot be read. Nothing was written.", file=sys.stderr)
        raise _Failure(2) from None
    result = build_message_drafts(messages, policy, source)
    for note in result["notes"]:
        print(f"note: {note}", file=sys.stderr)
    for entry in result["messages"]:
        for note in entry["notes"]:
            print(f"note: {entry['draft_id']}: {note}", file=sys.stderr)
    if args.out:
        for path in write_message_drafts(result, Path(args.out)).values():
            print(f"wrote {path}", file=sys.stderr)
    elif args.format == "json":
        _emit(render_message_drafts_json(result))
    else:
        _emit(render_message_drafts_markdown(result))
    print(summary_line(result), file=sys.stderr)
    return 0


def _request_import(args: argparse.Namespace) -> int:
    policy = _load_policy(args.policy)
    try:
        result = build_request_import(load_export(args.input), policy)
    except ImportFormatError as exc:
        for problem in exc.problems:
            print(f"error: {exc.source}: {problem}", file=sys.stderr)
        print("The export cannot be read. Nothing was written.", file=sys.stderr)
        raise _Failure(2) from None
    review = result["review"]
    for note in review["notes"]:
        print(f"note: {note}", file=sys.stderr)
    if args.out:
        for path in write_request_import(result, Path(args.out)):
            print(f"wrote {path}", file=sys.stderr)
    else:
        _emit(render_review_json(review) if args.format == "json" else render_review_markdown(review))
    print(import_summary_line(review), file=sys.stderr)
    return 0


def _validate(args: argparse.Namespace) -> int:
    policy = _load_policy(args.policy)
    coverage = build_policy_coverage(policy) if args.coverage else None
    if coverage is not None and args.input is None:
        # The coverage depends only on the policy; the bundled sample requests use the
        # default value bands and would be reported as mistakes of another policy.
        print("note: no --input given, so only the policy is checked", file=sys.stderr)
        _emit(_json(coverage) if args.format == "json" else render_coverage_markdown(coverage))
        return 0
    try:
        loaded = load_requests(args.input)
    except InputError as exc:
        raise _error(str(exc)) from None
    report = validate_requests(loaded.requests, policy)
    if args.format == "json":
        _emit(
            _json(
                {
                    **report.to_dict(),
                    "source": printable(loaded.source),
                    "policy": policy.name,
                    "notes": loaded.notes,
                    **({"coverage": coverage} if coverage is not None else {}),
                }
            )
        )
    else:
        for note in loaded.notes:
            _emit(f"note: {note}")
        for line in report.lines(loaded.locate):
            _emit(line)
        verdict = "valid" if report.ok else "not valid"
        _emit(f"{printable(loaded.source)}: {verdict} ({report.summary()})")
        if coverage is not None:
            _emit("\n" + render_coverage_markdown(coverage))
    return 0 if report.ok else 2


def _load_dpa_documents(path: str) -> list[dict[str, Any]]:
    documents = _read_json(path, "DPA documents", "agreement")
    problems = check_dpa_documents(documents)
    if problems:
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        print(f"{path} is not a usable list of DPA documents. Nothing was written.", file=sys.stderr)
        raise _Failure(2)
    return documents


def _dpa_review(args: argparse.Namespace) -> int:
    documents = _load_dpa_documents(args.input or str(bundled_path("dpa_documents.json")))
    review = build_dpa_review(documents)
    markdown, payload = render_dpa_markdown(review), _json(review)
    if args.out:
        _write(args.out, {"dpa-review.md": markdown, "dpa-review.json": payload})
    else:
        _emit(payload if args.format == "json" else markdown)
    return 0


def _demo_default(args: argparse.Namespace, option: str, value: str | None, bundled: str) -> str:
    """Fall back to bundled synthetic data only for a pure demo run without --input."""

    if value:
        return value
    if args.input is not None:
        raise _error(
            f"{option} is required with --input: the bundled synthetic file only fits "
            "the bundled synthetic requests"
        )
    return str(bundled_path(bundled))


def _capacity(args: argparse.Namespace) -> int:
    scenarios_path = _demo_default(args, "--scenarios", args.scenarios, "capacity_scenarios.json")
    policy = _load_policy(args.policy)
    requests, _ = _load_valid_requests(args.input, policy)
    scenarios = _read_json(scenarios_path, "capacity scenarios", "scenario")
    simulation = _build(
        build_capacity_simulation, "capacity simulation", requests, scenarios, policy
    )
    markdown, payload = render_capacity_markdown(simulation), _json(simulation)
    if args.out:
        _write(
            args.out,
            {"legal-capacity-simulation.md": markdown, "legal-capacity-simulation.json": payload},
        )
    else:
        _emit(payload if args.format == "json" else markdown)
    return 0


def _control_tower(args: argparse.Namespace) -> int:
    events_path = _demo_default(args, "--events", args.events, "service_events.json")
    config_path = _demo_default(args, "--config", args.config, "outcome_config.json")
    policy = _load_policy(args.policy)
    requests, _ = _load_valid_requests(args.input, policy)
    ledger = _read_json(events_path, "service event ledger")
    config = _read_json(config_path, "outcome configuration")
    tower = _build(
        build_outcome_control_tower, "outcome control tower", requests, ledger, config, policy
    )
    if args.out:
        for path in write_outcome_artifacts(tower, Path(args.out)).values():
            print(f"wrote {path}", file=sys.stderr)
    else:
        _emit(_json(tower) if args.format == "json" else render_outcome_markdown(tower))
    return 0


NOT_UTF8_ANSWERS = "the answers on standard input are not UTF-8 text; save them as UTF-8. Nothing was written."


def _init(args: argparse.Namespace) -> int:
    target = Path(args.out)
    if target.exists() and not args.force:
        raise _error(f"{target} already exists; pass --force to overwrite it")
    _check_outputs([], [args.out])
    if args.defaults:
        policy = run_interview(lambda _prompt: "", lambda _line: None)
    else:

        def ask(prompt: str) -> str:
            try:
                answer = input(prompt)
            except EOFError:
                raise _error(
                    f"the interview needs an answer on standard input; run '{PROG} init "
                    "--defaults' to write the bundled default values instead"
                ) from None
            except UnicodeDecodeError:
                raise _error(NOT_UTF8_ANSWERS) from None
            # Under a C or UTF-8-mode locale, bytes that are not UTF-8 arrive as surrogates.
            if any("\ud800" <= c <= "\udfff" for c in answer):
                raise _error(NOT_UTF8_ANSWERS)
            return answer

        try:
            policy = run_interview(ask, print)
        except InterviewError as exc:
            raise _error(f"{exc}. Nothing was written.") from None
    # Encoded before the file is opened, so a policy that cannot be written leaves no
    # empty file behind (a second init would then refuse to overwrite it).
    data = render_policy_json(policy).encode("utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    print(f"wrote {target}", file=sys.stderr)
    print(
        f"Next: {PROG} validate --policy {target} --input requests.csv, then "
        f"{PROG} board-pack --policy {target} --input requests.csv",
        file=sys.stderr,
    )
    return 0


# --- Parsers -----------------------------------------------------------------

Handler = Callable[[argparse.Namespace], int]


def _approval_matrix(args: argparse.Namespace) -> int:
    policy = _load_policy(args.policy)
    if args.input is None and args.policy is not None:
        # The matrix depends only on the policy; the bundled sample requests use the
        # default value bands, so they are not placed in another policy's matrix.
        print("note: no --input given, so no request is placed in the matrix", file=sys.stderr)
        requests: list[dict[str, Any]] = []
    else:
        requests, _ = _load_valid_requests(args.input, policy)
    matrix = build_approval_matrix(requests, policy)
    if args.out:
        for path in write_approval_matrix(matrix, Path(args.out)).values():
            print(f"wrote {path}", file=sys.stderr)
    else:
        _emit(_json(matrix) if args.format == "json" else render_approval_markdown(matrix))
    return 0


def _policy_show(args: argparse.Namespace) -> int:
    table = build_decision_table(_load_policy(args.policy))
    markdown, payload = render_decision_table_markdown(table), _json(table)
    if args.out:
        _write(args.out, {"decision-table.md": markdown, "decision-table.json": payload})
    else:
        _emit(payload if args.format == "json" else markdown)
    return 0


def _print_head(records: list[dict[str, Any]]) -> None:
    print(
        f"head: {log_head(records)} ({len(records)} records); keep it apart from the log and "
        f"pass it to '{PROG} audit-trail verify --head'",
        file=sys.stderr,
    )


def _audit_trail_export(args: argparse.Namespace) -> int:
    policy = _load_policy(args.policy)
    requests, report = _load_valid_requests(args.input, policy)
    approvals = _load_approvals(args.approvals) if args.approvals is not None else None
    if approvals is not None:
        _note_approvals(build_shared_space(requests, approvals, policy=policy), approvals)
    try:
        records = build_decision_log(
            requests, policy, warnings=report.warnings, approvals=approvals, period=args.period
        )
        text = render_log(records)
    except ValueError as exc:
        # A period label that is not text every program reads the same has no digest.
        raise _error(f"the audit trail cannot be written: {exc}. Nothing was written.") from None
    if args.out:
        _write(args.out, {LOG_FILE: text})
    else:
        _emit(text)
    _print_head(records)
    return 0


def _audit_trail_verify(args: argparse.Namespace) -> int:
    if args.log == "-":
        raise _error("standard input is not read; save the audit trail as a file and pass its path")
    if args.head is not None and not re.fullmatch(r"[0-9a-f]{64}", args.head):
        raise _error(
            f"--head: expected 64 lower-case hex digits, as '{PROG} audit-trail export' prints them"
        )
    result = verify_log(_read_log(args.log, "audit trail"), expected_head=args.head)
    _emit(_json(result) if args.format == "json" else render_verification_markdown(result))
    return 0 if result["verified"] else 2


def _audit_trail(args: argparse.Namespace) -> int:
    return _audit_trail_verify(args) if args.action == "verify" else _audit_trail_export(args)


def _own_file(args: argparse.Namespace, option: str, value: str | None) -> str | None:
    """A file of the agents commands, or None for the bundled one of a pure demo run."""

    if value is None and args.input is not None:
        raise _error(
            f"{option} is required with --input: the bundled synthetic file only fits "
            "the bundled synthetic requests"
        )
    return value


def _agents(args: argparse.Namespace) -> int:
    registry_path = _own_file(args, "--registry", args.registry)
    actions_path = _own_file(args, "--actions", args.actions) if args.action == "log" else None
    policy = _load_policy(args.policy)
    try:
        registry = load_registry(registry_path)
        actions = load_actions(actions_path) if args.action == "log" else []
    except AgentFileError as exc:
        for problem in exc.problems:
            print(f"error: {exc.source}: {problem}", file=sys.stderr)
        print("Nothing was written. File formats: docs/AGENT_REGISTRY.md", file=sys.stderr)
        raise _Failure(2) from None
    for note in registry_notes(registry, policy):
        print(f"note: {note}", file=sys.stderr)
    requests, _ = _load_valid_requests(args.input, policy)
    if args.action == "log":
        return _agents_log(args, registry, actions, requests, policy)
    view = build_registry_view(registry, requests, policy)
    if args.out:
        for path in write_registry_view(view, Path(args.out)):
            print(f"wrote {path}", file=sys.stderr)
    else:
        _emit(_json(view) if args.format == "json" else render_registry_markdown(view))
    return 0


def _agents_log(
    args: argparse.Namespace,
    registry: AgentRegistry,
    actions: list[dict[str, Any]],
    requests: list[dict[str, Any]],
    policy: Policy,
) -> int:
    records = build_action_log(registry, actions, requests, policy)
    if args.out:
        _write(args.out, {ACTION_LOG_FILE: render_log(records)})
    else:
        _emit(render_log(records))
    counts = outcome_counts(records)
    print(
        f"{len(actions)} action{'' if len(actions) == 1 else 's'}: {counts['approved']} approved, "
        f"{counts['awaiting_approval']} awaiting approval, {counts['refused']} refused",
        file=sys.stderr,
    )
    _print_head(records)
    return 0


# name: (one-line summary, handler). The order is the order of the help and docs.
COMMANDS: dict[str, tuple[str, Handler]] = {
    "triage": (
        "Decide risk, priority, queue, SLA, approval chain and external counsel for each request, with the reasons.",
        _triage,
    ),
    "board-pack": (
        "Roll the decisions up into a board operations pack.",
        _board_pack,
    ),
    "validate": (
        "Check requests against the request format without deciding anything.",
        _validate,
    ),
    "intake-page": (
        "Write a page that helps a requester prepare a request file; it sends and decides nothing.",
        _intake_page,
    ),
    "message-drafts": (
        "Turn a synthetic message export into request drafts for legal to complete; it sends and decides nothing.",
        _message_drafts,
    ),
    "request-import": (
        "Turn an export of a form or ticketing tool into a request CSV and a review for legal to check.",
        _request_import,
    ),
    "dpa-review": (
        "Check data processing agreements for the Art. 28(3) GDPR (DSGVO) clauses.",
        _dpa_review,
    ),
    "capacity": (
        "Compare legal capacity scenarios and name the binding constraint.",
        _capacity,
    ),
    "control-tower": (
        "Measure business-time SLAs, waiting time and value from a service-event ledger.",
        _control_tower,
    ),
    "approval-matrix": (
        "Show who must sign off for each value band and risk level, from the rules and policy.",
        _approval_matrix,
    ),
    "policy": (
        "Show the rules a policy applies as a table to sign off, with the policy's digest.",
        _policy_show,
    ),
    "audit-trail": (
        "Export the decisions as a hash-chained log, or verify such a log.",
        _audit_trail,
    ),
    "agents": (
        "Show the registered AI agents and their limits, or log the actions they asked for.",
        _agents,
    ),
    "init": (
        "Write a policy file (value bands, queues, SLAs, thresholds) from a short interview.",
        _init,
    ),
}


def _add_input(parser: argparse.ArgumentParser, input_help: str = INPUT_HELP) -> None:
    parser.add_argument("--input", metavar="PATH", help=input_help)
    parser.add_argument("--policy", metavar="PATH", help=POLICY_HELP)


def _add_format(parser: argparse.ArgumentParser, *, out: str | None) -> None:
    parser.add_argument(
        "--format",
        choices=("md", "json"),
        default="md",
        help="Output format on standard output: Markdown (default) or JSON.",
    )
    if out:
        parser.add_argument(
            "--out",
            metavar="DIR",
            help=f"Write {out} to this directory instead of printing.",
        )


def command_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=(
            "Legal front door rules: intake, triage, routing, SLA, approval tier and a "
            "board pack, from tested rules with no LLM in the decision path. Synthetic "
            "data only; every consequential decision requires human review."
        ),
        epilog=(
            "Without a command, legal-function-os prints the board pack for the bundled "
            "synthetic requests, and the original all-in-one flags (--input, --out, "
            "--capacity-scenarios, --dpa-input and the rest) still work. Reference: "
            "docs/CLI.md."
        ),
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", title="commands")
    parsers = {
        name: commands.add_parser(name, help=summary, description=summary)
        for name, (summary, _handler) in COMMANDS.items()
    }

    triage = parsers["triage"]
    _add_input(triage)
    triage.add_argument(
        "--id",
        action="append",
        metavar="ID",
        help="Only show this request. Repeat for several.",
    )
    _add_format(triage, out=None)

    board = parsers["board-pack"]
    _add_input(board)
    board.add_argument("--period", type=_label, default="current period", help="Reporting period label.")
    board.add_argument(
        "--approvals",
        metavar="PATH",
        help=(
            "Count the documented share approvals of requests in the log: released, not matching "
            "the current digest, or without a digest. An approval in the file that is not counted "
            "is named on standard error. " + APPROVALS_HELP
        ),
    )
    board.add_argument(
        "--events",
        metavar="PATH",
        help=(
            "Service-event ledger JSON, as for control-tower: adds throughput and SLA attainment. "
            "Needs --config."
        ),
    )
    board.add_argument(
        "--config", metavar="PATH", help="Business calendar JSON, as for control-tower. Needs --events."
    )
    board.add_argument(
        "--agent-log",
        metavar="PATH",
        help=(
            f"Log written by '{PROG} agents log' with the same --policy: adds the AI-assisted "
            "share. A request without an approved action in it counts as unknown, not as zero. The "
            "log is checked without its head here: run 'audit-trail verify --head' on it first."
        ),
    )
    _add_format(board, out="board-pack.md and board-pack.json")
    board.add_argument(
        "--fail-on-breach",
        action="store_true",
        help="Exit 1 if any request has a missed SLA (to gate a reporting pipeline).",
    )

    validate = parsers["validate"]
    _add_input(validate)
    validate.add_argument(
        "--coverage",
        action="store_true",
        help=(
            "Also list each queue, approval tier, referral and escalation that no request can "
            "reach under the policy. Without --input only the policy is checked."
        ),
    )
    _add_format(validate, out=None)

    intake = parsers["intake-page"]
    intake.add_argument("--policy", metavar="PATH", help=POLICY_HELP)
    intake.add_argument(
        "--questions",
        metavar="PATH",
        help="Intake questions JSON (see docs/CUSTOMIZE.md). Default: the bundled synthetic questions.",
    )
    intake.add_argument(
        "--guidance",
        metavar="PATH",
        help=(
            "Guidance from legal per request type, each text with a record of who reviewed it "
            "(see docs/CUSTOMIZE.md). Default: none; no guidance is bundled."
        ),
    )
    _add_format(intake, out="intake-page.html")

    drafts = parsers["message-drafts"]
    _add_input(drafts, MESSAGES_HELP)
    _add_format(drafts, out="message-drafts.json and message-drafts.md")

    imported = parsers["request-import"]
    _add_input(imported, EXPORT_HELP)
    _add_format(imported, out="imported-requests.csv, import-review.md and import-review.json")

    dpa = parsers["dpa-review"]
    dpa.add_argument(
        "--input",
        metavar="PATH",
        help=(
            "A JSON array of agreements, each with an id, a title and a clauses object "
            "(see src/legal_function_os/data/dpa_documents.json). Default: the two "
            "bundled synthetic agreements."
        ),
    )
    _add_format(dpa, out="dpa-review.md and dpa-review.json")

    capacity = parsers["capacity"]
    _add_input(capacity)
    capacity.add_argument(
        "--scenarios",
        metavar="PATH",
        help=(
            "JSON array of at least two capacity scenarios. Required with --input; "
            "without --input the bundled synthetic scenarios are used."
        ),
    )
    _add_format(capacity, out="legal-capacity-simulation.md and .json")

    tower = parsers["control-tower"]
    _add_input(tower)
    tower.add_argument(
        "--events",
        metavar="PATH",
        help="Versioned service-event ledger JSON. Required with --input.",
    )
    tower.add_argument(
        "--config",
        metavar="PATH",
        help="Business calendar and value assumptions JSON. Required with --input.",
    )
    _add_format(tower, out="legal-outcome-control-tower.md, .json and .html")

    matrix = parsers["approval-matrix"]
    _add_input(matrix, INPUT_HELP.removesuffix(".") + ", or none with --policy.")
    _add_format(matrix, out="approval-matrix.md, .json and .html")

    actions = parsers["policy"].add_subparsers(dest="action", metavar="ACTION", required=True)
    summary = (
        "Print the approval matrix, risk, routing, SLA and escalation rules, and the rules that "
        "stay in code, with the SHA-256 digest of the policy."
    )
    show = actions.add_parser("show", help=summary, description=summary)
    show.add_argument("--policy", metavar="PATH", help=POLICY_HELP)
    _add_format(show, out="decision-table.md and decision-table.json")

    trail = parsers["audit-trail"].add_subparsers(dest="action", metavar="ACTION", required=True)
    summary = (
        "Write the intake, the routing and who must approve under the rules for a request file as "
        "JSON lines, each record with the policy digest and the SHA-256 of the record before it."
    )
    export = trail.add_parser("export", help=summary, description=summary)
    _add_input(export)
    export.add_argument("--period", default="current period", help="Reporting period label.")
    export.add_argument(
        "--approvals",
        metavar="PATH",
        help="Also record how the share approval of each request stands. " + APPROVALS_HELP,
    )
    export.add_argument(
        "--out", metavar="DIR", help=f"Write {LOG_FILE} to this directory instead of printing."
    )
    summary = (
        "Check a log written by 'audit-trail export' or 'agents log' for records that were "
        "changed, removed, added or moved, some of them only with --head. Exit status 2 if it does "
        "not verify."
    )
    verify = trail.add_parser("verify", help=summary, description=summary)
    verify.add_argument("log", metavar="LOG", help="The log to check, a file of JSON lines.")
    verify.add_argument(
        "--head",
        metavar="DIGEST",
        help=(
            "The hash of the last record, as printed when the log was written. Without it, a "
            "changed record passes once the hashes from there to the end are recomputed, and for "
            "the last record that is one hash."
        ),
    )
    _add_format(verify, out=None)

    registered = parsers["agents"].add_subparsers(dest="action", metavar="ACTION", required=True)
    registry_help = (
        "Agent registry JSON (see docs/AGENT_REGISTRY.md). Required with --input. Default: the "
        "bundled synthetic registry."
    )
    summary = "Check the agent registry and print it with the agents that may act on each request."
    show = registered.add_parser("show", help=summary, description=summary)
    _add_input(show)
    show.add_argument("--registry", metavar="PATH", help=registry_help)
    _add_format(show, out="agent-registry.md and agent-registry.json")
    summary = (
        "Decide each action an agent asked for against the registry and write the outcomes as "
        "JSON lines, chained like the audit trail."
    )
    log = registered.add_parser("log", help=summary, description=summary)
    _add_input(log)
    log.add_argument("--registry", metavar="PATH", help=registry_help)
    log.add_argument(
        "--actions",
        metavar="PATH",
        help=(
            "JSON file of the actions, each with an agent, a request and the approval it has. "
            "Required with --input. Default: the bundled synthetic actions."
        ),
    )
    log.add_argument(
        "--out", metavar="DIR", help=f"Write {ACTION_LOG_FILE} to this directory instead of printing."
    )

    init = parsers["init"]
    init.add_argument(
        "--out",
        metavar="PATH",
        default="policy.json",
        help="Where to write the policy (default: policy.json).",
    )
    init.add_argument(
        "--defaults",
        action="store_true",
        help="Do not ask; write the bundled default values under the default name.",
    )
    init.add_argument("--force", action="store_true", help="Overwrite an existing file.")
    return parser


def legacy_parser() -> argparse.ArgumentParser:
    """The original single-command interface, kept so existing scripts keep working."""

    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Legal function operating system: board pack.",
        epilog=f"Commands: {', '.join(COMMANDS)}. Run '{PROG} --help' for them.",
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")
    parser.add_argument(
        "--input",
        default=None,
        help=(
            "Path to a JSON array of legal requests, or a .csv file with one request per "
            "row (see docs/INPUT_FORMAT.md); - reads JSON from standard input. Defaults to "
            "the bundled synthetic set."
        ),
    )
    parser.add_argument("--policy", default=None, help=POLICY_HELP)
    parser.add_argument("--out", default=None, help="Output directory for the board pack.")
    parser.add_argument("--period", type=_label, default="current period", help="Reporting period label.")
    parser.add_argument(
        "--workspace-output",
        default=None,
        help="Optional path for the request vault, triage workflows and GC command center JSON.",
    )
    parser.add_argument(
        "--collaboration-output-dir",
        default=None,
        help="Optional directory for operational Lists, workflow runs and local knowledge portal.",
    )
    parser.add_argument(
        "--capacity-scenarios",
        default=None,
        help="Optional JSON file containing at least two illustrative capacity scenarios.",
    )
    parser.add_argument(
        "--capacity-output",
        default=None,
        help="Optional directory for the capacity simulation Markdown and JSON.",
    )
    parser.add_argument(
        "--events-input",
        default=None,
        help="Optional versioned legal-service event ledger JSON.",
    )
    parser.add_argument(
        "--outcome-config",
        default=None,
        help="Optional business calendar and value-assumption JSON.",
    )
    parser.add_argument(
        "--outcome-output",
        default=None,
        help="Optional directory for outcome control tower JSON, Markdown, and HTML.",
    )
    parser.add_argument(
        "--approval-matrix-output",
        default=None,
        help="Optional directory for the approval matrix Markdown, JSON and HTML.",
    )
    parser.add_argument(
        "--agent-runs-output",
        default=None,
        help="Optional path for the supervised matter agent runs JSON.",
    )
    parser.add_argument(
        "--shared-space-output",
        default=None,
        help="Optional path for the approval-gated requester shared space JSON.",
    )
    parser.add_argument(
        "--approvals",
        default=None,
        help="Optional, read with --shared-space-output: " + APPROVALS_HELP,
    )
    parser.add_argument(
        "--dpa-input",
        default=None,
        help="Optional JSON array of DPA documents for the Art. 28(3) GDPR clause review.",
    )
    parser.add_argument(
        "--dpa-output",
        default=None,
        help="Optional path for the DPA clause review JSON.",
    )
    parser.add_argument("--quiet", action="store_true", help="Do not print the markdown pack.")
    parser.add_argument(
        "--fail-on-breach",
        action="store_true",
        help="Exit non-zero if there are SLA breaches (use to gate a reporting pipeline).",
    )
    return parser


def _legacy_main(argv: list[str]) -> int:
    args = legacy_parser().parse_args(argv)

    try:
        policy = _load_policy(args.policy)
        requests, _ = _load_valid_requests(args.input, policy)
    except _Failure as failure:
        return failure.status

    if args.dpa_output and not args.dpa_input:
        print("error: --dpa-output requires --dpa-input", file=sys.stderr)
        return 2
    if args.dpa_input and not args.dpa_output:
        print(
            "error: --dpa-input requires --dpa-output PATH (the review is written as JSON); "
            f"or run '{PROG} dpa-review --input PATH' to print it",
            file=sys.stderr,
        )
        return 2
    if bool(args.capacity_scenarios) != bool(args.capacity_output):
        print("--capacity-scenarios and --capacity-output must be supplied together.", file=sys.stderr)
        return 2
    outcome_args = (args.events_input, args.outcome_config, args.outcome_output)
    if any(outcome_args) and not all(outcome_args):
        print(
            "--events-input, --outcome-config, and --outcome-output must be supplied together.",
            file=sys.stderr,
        )
        return 2
    dpa_documents: list[dict[str, Any]] = []
    approvals: dict[str, dict[str, Any]] | None = None
    simulation: dict[str, Any] | None = None
    tower: dict[str, Any] | None = None
    # Before anything is written, so a file that cannot be used leaves no outputs.
    try:
        if args.dpa_input:
            dpa_documents = _load_dpa_documents(args.dpa_input)
        # An empty path, as from a shell variable that is not set, is not "no approvals".
        if args.approvals == "" or (args.approvals and args.shared_space_output):
            approvals = _load_approvals(args.approvals)
        if args.capacity_scenarios:
            scenarios = _read_side_input(args.capacity_scenarios, "capacity simulation", "scenario")
            simulation = _build(
                build_capacity_simulation,
                "capacity simulation",
                requests,
                scenarios,
                policy,
                refusal="Invalid",
            )
        if all(outcome_args):
            ledger = _read_side_input(args.events_input, "outcome control tower")
            config = _read_side_input(args.outcome_config, "outcome control tower")
            tower = _build(
                build_outcome_control_tower,
                "outcome control tower",
                requests,
                ledger,
                config,
                policy,
                refusal="Invalid",
            )
        _check_outputs(
            [
                args.out,
                args.collaboration_output_dir,
                args.capacity_output,
                args.outcome_output,
                args.approval_matrix_output,
            ],
            [
                args.workspace_output,
                args.agent_runs_output,
                args.shared_space_output,
                args.dpa_output,
            ],
        )
    except _Failure as failure:
        return failure.status

    pack = build_board_pack(requests, period=args.period, policy=policy, approvals=approvals)
    markdown = render_markdown(pack)

    if not args.quiet:
        print(markdown)

    if args.out:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "board-pack.md").write_text(markdown, encoding="utf-8")
        (out_dir / "board-pack.json").write_text(
            json.dumps(pack.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    if args.workspace_output:
        _write_file(
            args.workspace_output,
            build_legal_function_workspace(requests, period=args.period, policy=policy),
        )

    if args.collaboration_output_dir:
        output_dir = Path(args.collaboration_output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        collaboration = build_collaboration_workspace(requests, args.period, policy)
        (output_dir / "collaboration-workspace.json").write_text(
            json.dumps(collaboration, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        render_portal(collaboration["knowledge_portal"], output_dir / "knowledge-portal.html")

    if simulation is not None:
        capacity_output = Path(args.capacity_output)
        capacity_output.mkdir(parents=True, exist_ok=True)
        (capacity_output / "legal-capacity-simulation.json").write_text(
            json.dumps(simulation, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (capacity_output / "legal-capacity-simulation.md").write_text(
            render_capacity_markdown(simulation),
            encoding="utf-8",
        )

    if tower is not None:
        write_outcome_artifacts(tower, Path(args.outcome_output))

    if args.approval_matrix_output:
        write_approval_matrix(
            build_approval_matrix(requests, policy), Path(args.approval_matrix_output)
        )

    if args.agent_runs_output:
        _write_file(
            args.agent_runs_output, build_agent_runs(requests, period=args.period, policy=policy)
        )

    if args.shared_space_output:
        space = build_shared_space(requests, approvals or {}, period=args.period, policy=policy)
        _note_approvals(space, approvals or {})
        _write_file(args.shared_space_output, space)

    if args.dpa_input and args.dpa_output:
        _write_file(args.dpa_output, build_dpa_review(dpa_documents))

    # Board-attention items are normal management signal, not a failure. Only an
    # explicit --fail-on-breach gates the pipeline on missed SLAs.
    if args.fail_on_breach and pack.totals["sla_breaches"] > 0:
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        if not arguments or arguments[0] not in {*COMMANDS, "-h", "--help"}:
            return _legacy_main(arguments)
        args = command_parser().parse_args(arguments)
        _summary, handler = COMMANDS[args.command]
        if args.command != "init":  # its --out is a file, which it checks itself
            _check_outputs([getattr(args, "out", None)])
        return handler(args)
    except _Failure as failure:
        return failure.status
    except UnicodeEncodeError as exc:
        if exc.encoding == "utf-8":  # it holds every character, so the fault is not the output's
            raise
        return _error(not_in_encoding(exc)).status
    except OSError as exc:
        if exc.filename is None:  # not about a file, such as a closed pipe
            raise
        # What no look beforehand shows, such as a report whose name a folder already has.
        return _error(f"cannot write {exc.filename}: {exc.strerror}").status


if __name__ == "__main__":
    sys.exit(main())
