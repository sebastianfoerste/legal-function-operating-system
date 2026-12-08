"""Every stored row the pilot reads answers a worded error when it cannot be read.

The store keeps what the application wrote as JSON in one column of eight tables. A row
that is no longer what the application wrote is a fault in the store. It never reaches a
caller as the validation library's own message, as a JSON decoder's message or as an
exception nobody caught: the answer is 422 ``invalid_command`` with one wording, which says
what the row is, counts the problems, names the field of the first one and repeats nothing
of the stored text (``PilotService._stored`` and ``_stored_json``).

The first tests close the class. They take the tables from the store itself, damage the
JSON column of each in several ways and ask every GET route and a command for every role,
on matters in several states. The tests after them hold each reader's own sentence, the
page and the records. Everything here is synthetic.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import runtime_agent.app as runtime_app
from src.pilot import api as api_module
from src.pilot import deliverable
from src.pilot import service as service_module
from src.pilot.api import PilotApi
from src.pilot.cli import main as pilot_cli
from src.pilot.onboarding import SYNTHETIC_ACTORS
from src.pilot.review_room import REVIEW_ROOM_HTML
from src.pilot.scenario_runner import ScenarioRunner
from src.pilot.service import (
    InvalidCommandError,
    PermissionDeniedError,
    PilotError,
    PilotService,
    Stamp,
)
from src.pilot.store import PilotStore
from tests.pilot_support import (
    APPROVER_GC,
    APPROVER_LEAD,
    OTHER_OWNER,
    OWNER,
    REQUESTER,
    SPECIALIST,
    make_service,
    revision,
    run_until,
    scenario,
    state,
)

DOCS = Path(__file__).resolve().parents[1] / "docs"
CANNOT = "cannot be read from the store"
# Words no stored row holds. Each damage that keeps the text JSON writes them into it, as a
# key and as a value, so an answer that repeats stored text is found by them.
MARKER = "Words written into the store by hand"
# What the validation library and the JSON decoder say of their own accord.
LIBRARY_TEXT = (
    "validation error",
    "input_value",
    "pydantic",
    "JSONDecodeError",
    "Traceback",
    "line 1 column",
    "http://",
    "https://",
)
ACTORS = {
    REQUESTER: "business_requester",
    OWNER: "matter_owner",
    OTHER_OWNER: "matter_owner",
    SPECIALIST: "specialist_reviewer",
    APPROVER_LEAD: "final_approver",
    APPROVER_GC: "final_approver",
}
NOTE = "A note of the length every command with a note asks for."
# A command for every role, with arguments the healthy store accepts or refuses in words.
# The owner's four are the commands that read rows no other request reads: the two exports
# read every actor record, `submit_revision` reads the stored revision request, and `assign`
# reads the record of the actor it names.
COMMANDS: dict[str, list[tuple[str, dict[str, Any]]]] = {
    "business_requester": [
        ("accept_delivery", {"note": NOTE}),
        ("answer_snooze", {"answer": NOTE}),
    ],
    "matter_owner": [
        ("export_internal_review", {}),
        ("prepare_delivery", {}),
        ("submit_revision", {"note": NOTE}),
        ("assign", {"role": "final_approver", "assignee_id": APPROVER_LEAD}),
    ],
    "specialist_reviewer": [("specialist_signoff", {"note": NOTE})],
    "final_approver": [("approve", {"note": NOTE})],
}

# Every table of the store. A table either has one column that holds JSON the application
# reads, named here with a top-level field the application wrote into it, or it has none.
JSON_COLUMNS = {
    "actors": ("body", "role"),
    "matter_versions": ("body", "intake"),
    "findings": ("body", "summary"),
    "changes": ("body", "id"),
    "comments": ("body", "body"),
    "decisions": ("payload", "comment_ids"),
    "events": ("payload", "version"),
    "deliverable_manifests": ("body", "folder"),
}
# A second field that is damaged together with the one above. Every event payload holds
# `version`, which no request reads. `comment_id` is the field a request reads for more
# than the audit: the export gate asks the events which comments were written
# (``_comments_not_in_store``), on every reviewer's view and on a requester's status and
# list. Until 2026-11-30 only `version` was damaged here, and a `comment_id` that was no
# text raised a TypeError that nothing caught.
ALSO_DAMAGED = {"events": "comment_id"}
NO_JSON_COLUMN = {
    "meta": "one key and its value, the schema version",
    "matters": "plain columns: identifiers, the state, counters and times",
    "assignments": "plain columns: who is assigned in which role, by whom and when",
    "sqlite_sequence": "SQLite's own counter table for AUTOINCREMENT",
}
# No table with a JSON column is left out of the damage below. One table is asked less of:
# an event payload is under the matter's hash chain, and the audit views that only
# reviewers get show a payload that no longer matches as it is stored, on purpose
# (``timeline.build_timeline`` and ``PilotService.history``). So the text written into an
# event may appear there, and there only: under ``timeline`` in a reviewer's matter view
# and under ``events`` in the history. Every other answer, a requester's included, is held
# to all four assertions, and so are those two views for every other table.
SHOWN_AS_STORED = {"events": {"timeline", "events"}}


class _StepClock:
    """A service clock one second later each time it is read, not the computer's."""

    def __init__(self) -> None:
        self.start, self.reads = datetime(2031, 3, 3, 8, 0, tzinfo=UTC), 0

    def now(self) -> str:
        self.reads += 1
        moment = self.start + timedelta(seconds=self.reads)
        return moment.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _run(service: PilotService, scenario_id: str, matter: str, last: str) -> None:
    """Run a scenario script under another matter ID, up to and including ``last``."""

    script = {**scenario(scenario_id), "matter_id": matter}
    runner = ScenarioRunner(service)
    for step in script["steps"]:
        if step.get("restart"):
            continue
        record = runner.run_step(script, step)
        assert record["passed"], record
        if step.get("id") == last:
            return
    raise AssertionError(f"scenario {scenario_id} has no step {last}")


SPECIALIST_MATTER = "PM-SPECIALIST-002"
# The stores every case starts from: scenario 2, the one with comments, a specialist's
# sign-off, a revision request and an internal review draft, stopped in four states, each
# in a store of its own, and beside it matters of scenarios 1 and 3 in other states. Each
# maps the matters of the store to the state they are in.
STORES = {
    "B28": {
        SPECIALIST_MATTER: "revision_requested",
        "PM-ROUTINE-REVIEW": "review",
        "PM-ROUTINE-SNOOZED": "triage",
        "PM-BLOCKED-003": "triage",
    },
    "B42": {SPECIALIST_MATTER: "approved"},
    "B44": {SPECIALIST_MATTER: "ready_for_delivery"},
    "B45": {SPECIALIST_MATTER: "closed", "PM-ROUTINE-READY": "ready_for_delivery"},
}


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The stores, built once and copied for every case."""

    root = tmp_path_factory.mktemp("stored-rows-base")
    for step, matters in STORES.items():
        service = make_service(root / step, clock=_StepClock())
        run_until(service, "specialist-revision", step)
        if "PM-ROUTINE-REVIEW" in matters:
            _run(service, "routine", "PM-ROUTINE-REVIEW", "A06")
            _run(service, "routine", "PM-ROUTINE-SNOOZED", "A02")
            service.snooze(
                OWNER,
                "PM-ROUTINE-SNOOZED",
                revision(service, "PM-ROUTINE-SNOOZED"),
                reason="Waiting for one fact from the requester.",
                question="Which entity signs for the customer?",
            )
            run_until(service, "blocked", "C02")
        if "PM-ROUTINE-READY" in matters:
            _run(service, "routine", "PM-ROUTINE-READY", "A12")
        assert {matter: state(service, matter) for matter in matters} == matters
    return root


def _copy(base: Path, tmp_path: Path, step: str) -> PilotApi:
    """A copy of one base store and its export folder, with its own service."""

    target = tmp_path / step
    shutil.copytree(base / step, target)
    store = PilotStore(target / "pilot.sqlite3")
    return PilotApi(PilotService(store, clock=_StepClock(), export_root=target / "exports"))


def _tables(service: PilotService) -> dict[str, list[str]]:
    """The tables of the store and their columns, as the store's own schema has them."""

    with service.store.reading() as connection:
        names = [
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            )
        ]
        return {
            name: [row["name"] for row in connection.execute(f"PRAGMA table_info({name})")]
            for name in names
        }


def _holds_json(values: list[Any]) -> bool:
    """Whether every value of a column is the text of a JSON object or list."""

    if not values:
        return False
    for value in values:
        if not isinstance(value, str):
            return False
        try:
            parsed = json.loads(value)
        except ValueError:
            return False
        if not isinstance(parsed, (dict, list)):
            return False
    return True


def test_every_table_of_the_store_is_one_this_file_knows(base: Path, tmp_path) -> None:
    # The tables come from the store, not from a list kept here. A table added later, or a
    # column that begins to hold JSON, fails here until it is damaged below as the others
    # are, or named with the reason why it holds none.
    service = _copy(base, tmp_path, "B45").service
    tables = _tables(service)
    assert set(tables) == set(JSON_COLUMNS) | set(NO_JSON_COLUMN)
    assert not set(JSON_COLUMNS) & set(NO_JSON_COLUMN)
    found = {}
    with service.store.reading() as connection:
        for table, columns in tables.items():
            rows = connection.execute(f"SELECT * FROM {table}").fetchall()
            # A table without a row could hide a JSON column from this test.
            assert rows, table
            for column in columns:
                values = [row[column] for row in rows if row[column] is not None]
                if _holds_json(values):
                    assert table not in found, (table, column)
                    found[table] = column
    assert found == {table: column for table, (column, _) in JSON_COLUMNS.items()}
    # The field named for each table is one the application wrote into a row of it, and
    # so is the second field of a table that has one.
    assert set(ALSO_DAMAGED) <= set(JSON_COLUMNS)
    with service.store.reading() as connection:
        for table, (column, field) in JSON_COLUMNS.items():
            rows = connection.execute(f"SELECT {column} FROM {table}").fetchall()
            for name in filter(None, (field, ALSO_DAMAGED.get(table))):
                assert any(name in json.loads(row[0]) for row in rows), (table, name)


# -- the ways a row is damaged --------------------------------------------------------


def _cut(stored: str, field: str) -> str:
    return stored[: len(stored) * 2 // 3]


def _empty(stored: str, field: str) -> str:
    return ""


def _wrong_type(stored: str, field: str) -> str:
    # No field the application writes holds an object whose key and values are these.
    return json.dumps({**json.loads(stored), field: {MARKER: [MARKER]}})


def _missing_field(stored: str, field: str) -> str:
    return json.dumps({k: v for k, v in json.loads(stored).items() if k != field})


def _extra_field(stored: str, field: str) -> str:
    return json.dumps({**json.loads(stored), MARKER: MARKER})


def _a_list(stored: str, field: str) -> str:
    return json.dumps([MARKER, {MARKER: MARKER}])


def _other_keys(stored: str, field: str) -> str:
    return json.dumps({MARKER: MARKER})


# The damage, and whether the row can still be read after it. A model ignores a field it
# does not declare, and so does the reader of a manifest and of a payload.
DAMAGES: dict[str, tuple[Callable[[str, str], str], bool]] = {
    "cut text": (_cut, False),
    "empty text": (_empty, False),
    "wrong type": (_wrong_type, False),
    "missing field": (_missing_field, False),
    "extra field": (_extra_field, True),
    "JSON of another shape, a list": (_a_list, False),
    "JSON of another shape, other keys": (_other_keys, False),
}


def _damage(service: PilotService, table: str, how: str, only: str | None = None) -> list[str]:
    """Damage the JSON column of every row of ``table`` (of one actor, for ``only``).

    Returns the texts that were written, for the check that no answer repeats them.
    """

    column, field = JSON_COLUMNS[table]
    written = []
    with service.store.transaction() as connection:
        where, args = ("WHERE actor_id = ?", (only,)) if only else ("", ())
        rows = connection.execute(f"SELECT rowid, {column} FROM {table} {where}", args).fetchall()
        assert rows
        for rowid, stored in rows:
            damaged = DAMAGES[how][0](stored, field)
            if table in ALSO_DAMAGED:
                damaged = DAMAGES[how][0](damaged, ALSO_DAMAGED[table])
            if damaged != stored:  # a row without the field loses nothing with it
                connection.execute(
                    f"UPDATE {table} SET {column} = ? WHERE rowid = ?", (damaged, rowid)
                )
                written.append(damaged)
    assert written, (table, how)
    return written


# -- every request ----------------------------------------------------------------------

GET_ROUTES = (
    "/pilot",
    "/pilot/api/actors",
    "/pilot/api/matters",
    "/pilot/api/matters/{matter}",
    "/pilot/api/matters/{matter}/history",
    "/pilot/api/matters/{matter}/package",
)


def test_the_routes_asked_here_are_every_get_route_of_the_api() -> None:
    # The API names each route once, in one function. A GET route added later fails here
    # until it is asked below.
    source = Path(api_module.__file__).read_text(encoding="utf-8")
    assert source.count('method == "GET"') == len(GET_ROUTES)


def _documented() -> set[tuple[int, str]]:
    """The answers to a refused request that the API guide lists: status and ``error``."""

    guide = (DOCS / "API.md").read_text(encoding="utf-8")
    table = guide.split("Answers to a refused request or command:", 1)[1].split("\n\n")[1]
    rows = [re.match(r"\| (\d{3}) \| `(\w+)` \|", line) for line in table.splitlines()[2:]]
    assert all(rows) and len(rows) == len(DOCUMENTED)
    return {(int(row[1]), row[2]) for row in rows if row}


# Every answer to a refused request or command that the API gives, as the guide lists them.
# 400 `pilot_error` was answered and not listed until 2026-11-30.
DOCUMENTED = {
    (400, "pilot_error"),
    (401, "actor_required"),
    (403, "host_not_allowed"),
    (403, "origin_not_allowed"),
    (403, "permission_denied"),
    (404, "not_found"),
    (409, "stale_submission"),
    (409, "transition_blocked"),
    (409, "export_blocked"),
    (422, "invalid_command"),
}
# A command the API cannot take as it is: the revision it was made against is missing.
MALFORMED = {"command": "approve", "args": {"note": NOTE}}


def test_the_guide_lists_every_answer_to_a_refused_request() -> None:
    assert _documented() == DOCUMENTED
    # Each error class of the service has the status and the word the guide lists for it.
    classes = {(error.status, error.code) for error in _error_classes(PilotError)}
    assert classes == DOCUMENTED - {
        (401, "actor_required"),
        (403, "host_not_allowed"),
        (403, "origin_not_allowed"),
        (409, "export_blocked"),
    }


def _error_classes(base: type[PilotError]) -> Iterator[type[PilotError]]:
    yield base
    for sub in base.__subclasses__():
        yield from _error_classes(sub)


def _body_refused(api: PilotApi, path: str, actor: str, body: dict[str, Any]) -> str:
    """The message of the 400 `pilot_error` this body gets."""

    status, payload, _ = api.handle("POST", path, {"X-Pilot-Actor": actor}, body)
    assert (status, payload["error"], sorted(payload)) == (
        400,
        "pilot_error",
        ["error", "message"],
    ), payload
    return str(payload["message"])


def test_a_request_body_the_route_cannot_take_is_answered_400_as_the_guide_says(
    base: Path, tmp_path
) -> None:
    # When 400 `pilot_error` is answered: each case of the guide's row, and no other place
    # in the API raises the plain error.
    api = _copy(base, tmp_path, "B28")
    matter = SPECIALIST_MATTER
    with api.service.store.reading() as connection:
        stored = list(connection.iterdump())
    current = revision(api.service, matter)
    commands, presence = (
        f"/pilot/api/matters/{matter}/{tail}" for tail in ("commands", "presence")
    )
    needs = "a command needs: command, expected_revision (integer) and args"
    command = {"command": "approve", "expected_revision": current, "args": {"note": NOTE}}
    for body in (
        MALFORMED,
        {**command, "command": 7},
        {**command, "expected_revision": str(current)},
        # True and false are no revision, although Python counts them as 1 and 0.
        {**command, "expected_revision": True},
        {**command, "expected_revision": False},
        {**command, "args": ["note"]},
        # Nor is an empty list, a number, a text or false an object. Each was read as a
        # command without arguments and dispatched until 2026-11-30.
        {**command, "args": []},
        {**command, "args": 0},
        {**command, "args": ""},
        {**command, "args": False},
        {},
    ):
        assert _body_refused(api, commands, APPROVER_GC, body) == needs, body
    # A command is answered so before the actor is looked up.
    assert _body_refused(api, commands, "syn-nobody", MALFORMED) == needs
    opened = "/pilot/api/matters"
    assert _body_refused(api, opened, REQUESTER, {"scenario_id": "no-such"}) == (
        "unknown scenario no-such"
    )
    for facts in ({"not_a_required_fact": "text"}, {"business_owner": 7}, ["business_owner"]):
        body = {"scenario_id": "routine", "facts": facts}
        assert _body_refused(api, opened, REQUESTER, body) == (
            "facts must map required fact names to text"
        )
    intake = scenario("routine")["intake"]
    not_base64 = {"intake": intake, "document_base64": "not base64!"}
    assert _body_refused(api, opened, REQUESTER, not_base64) == (
        "document_base64 is not valid base64"
    )
    # An id that is not one a new matter may have, since 2026-12-01. The service refuses
    # it, for every way a matter is opened (tests/test_pilot_matter_ids.py).
    for matter_id in ("..", "PM-A/B", "PM A", 7):
        body = {"scenario_id": "routine", "matter_id": matter_id}
        assert _body_refused(api, opened, REQUESTER, body) == (
            f"no matter is opened under this id: {service_module.MATTER_ID_RULE}"
        )
    loaded = "presence needs the revision you loaded (an integer)"
    for body in (
        {},
        {"revision": "1"},
        {"revision": True},
        {"revision": -1},
        {"revision": current + 1},
    ):
        assert _body_refused(api, presence, OWNER, body) == loaded, body
    # Nothing was written: no matter was opened and no refusal was logged on the matter.
    with api.service.store.reading() as connection:
        assert list(connection.iterdump()) == stored
    # A command without arguments may leave `args` out or send null. It is dispatched, and
    # here the command itself says which argument it misses.
    for body in ({**command, "args": None}, {k: v for k, v in command.items() if k != "args"}):
        status, answer, _ = api.handle("POST", commands, {"X-Pilot-Actor": APPROVER_GC}, body)
        assert (status, answer["error"]) == (422, "invalid_command"), body
        assert answer["message"].startswith("invalid arguments for approve: "), body

    guide = (DOCS / "API.md").read_text(encoding="utf-8")
    [row] = [line for line in guide.splitlines() if line.startswith("| 400 | `pilot_error` |")]
    assert row == (
        "| 400 | `pilot_error` | A request body the route cannot take as it is: a command "
        "whose `command` is not text, whose `expected_revision` is not an integer (`true` and "
        "`false` are not integers here) or whose `args` is not an object (a command without "
        "arguments may leave `args` out or send `null`); a matter opened with an unknown "
        "`scenario_id`, with `facts` "
        "that do not map required fact names to text, with a `document_base64` that is not "
        "base64, or with a `matter_id` that is not one a new matter may have; or a presence "
        "check-in whose `revision` is not an integer from 0 to the "
        "matter's current revision. A command is answered so before the actor is looked up, "
        "and nothing is written |"
    )
    # The plain error is raised where a body is read, in the API, and in the one place of
    # the service that takes the id of a new matter, and nowhere else.
    api_source = Path(api_module.__file__).read_text(encoding="utf-8")
    service_source = Path(service_module.__file__).read_text(encoding="utf-8")
    assert api_source.count("raise PilotError(") == 5
    assert service_source.count("raise PilotError(") == 1
    assert "            if problem is not None:\n                raise PilotError(problem)\n" in (
        service_source
    )
    # What the server itself refuses before the API sees a body is said below the table.
    flat = " ".join(guide.split())
    assert (
        "The server refuses a POST that it cannot read before the pilot API sees it, with "
        "`error` alone: 415 `unsupported_media_type` unless the content type is "
        "`application/json`, 400 `invalid_content_length`, 413 `payload_too_large` for a body "
        "above 1 MiB, and 400 `invalid_json` for a body that is not a JSON object."
    ) in flat
    assert runtime_app.MAX_BODY_BYTES == 1 << 20


EFFORT_SENTENCES = (
    "`effort_minutes` is recorded with the event of a command, and with the event of a matter "
    "that is opened, where it is an integer from 0 to 1440.",
    "Any other value is left out and the request is served without it, `true` and `false` "
    "among them, which are not integers here either.",
)


@pytest.mark.parametrize(
    "minutes", [True, False, "7", 7.5, -1, 1441, None], ids=lambda value: repr(value)
)
def test_an_effort_that_is_no_integer_in_range_is_left_out_and_the_chain_verifies(
    base: Path, tmp_path, minutes: Any
) -> None:
    # True and false are no minutes, although Python counts them as 1 and 0. Until
    # 2026-12-01 they were recorded: the event was hashed over the JSON value true while
    # the store kept the integer 1, so the chain of the matter failed at that event from
    # then on, the export gate with it, and nothing repairs an event.
    api = _copy(base, tmp_path, "B28")
    matter = "PM-EFFORT"
    opened = {"scenario_id": "routine", "matter_id": matter, "effort_minutes": minutes}
    status, view, _ = api.handle("POST", "/pilot/api/matters", {"X-Pilot-Actor": REQUESTER}, opened)
    assert status == 201, view
    commands = f"/pilot/api/matters/{matter}/commands"
    body = {"command": "submit_intake", "expected_revision": view["matter"]["revision"]}
    status, view, _ = api.handle(
        "POST", commands, {"X-Pilot-Actor": REQUESTER}, {**body, "effort_minutes": minutes}
    )
    assert (status, view["matter"]["state"]) == (200, "triage")
    # An integer in range is recorded as it is given, as before.
    body = {"command": "complete_triage", "expected_revision": view["matter"]["revision"]}
    status, view, _ = api.handle(
        "POST", commands, {"X-Pilot-Actor": OWNER}, {**body, "effort_minutes": 7}
    )
    assert (status, view["matter"]["state"]) == (200, "assignment")
    with api.service.store.reading() as connection:
        recorded = [
            (row["event_type"], row["effort_minutes"], row["kind"])
            for row in connection.execute(
                "SELECT event_type, effort_minutes, typeof(effort_minutes) AS kind FROM events "
                "WHERE matter_id = ? ORDER BY seq",
                (matter,),
            )
        ]
        chain = api.service.store.verify_chain(connection, matter)
    assert recorded == [
        ("matter_created", None, "null"),
        ("intake_submitted", None, "null"),
        ("triage_completed", 7, "integer"),
    ]
    assert (chain.verified, chain.event_count) == (True, 3), chain.reason
    assert view["audit_chain"]["verified"] is True
    assert "audit_chain_verified" not in {
        check["check_id"] for check in view["eligibility"]["checks"] if check["status"] == "fail"
    }
    # The guide says which values are recorded.
    guide = " ".join((DOCS / "API.md").read_text(encoding="utf-8").split())
    assert " ".join(EFFORT_SENTENCES) + " Scripted fixture timestamps cannot be set" in guide


def _strings(value: Any) -> Iterator[str]:
    """Every text of an answer: each key and each value, at any depth."""

    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _requests(
    service: PilotService, matters: list[str]
) -> Iterator[tuple[str, str, str, dict[str, Any] | None]]:
    """Every GET route for every actor and matter, then a command for every role."""

    yield "GET", "/pilot", "", None
    yield "GET", "/pilot/api/actors", "", None
    for actor in ACTORS:
        yield "GET", "/pilot/api/matters", actor, None
    for matter in matters:
        for actor in ACTORS:
            for route in GET_ROUTES[3:]:
                yield "GET", route.format(matter=matter), actor, None
    for matter in matters:
        for actor, role in ACTORS.items():
            for command, args in COMMANDS[role]:
                body = {
                    "command": command,
                    "expected_revision": revision(service, matter),
                    "args": args,
                }
                yield "POST", f"/pilot/api/matters/{matter}/commands", actor, body
    # A command without the revision it was made against, which no row of the store decides.
    for matter in matters:
        yield "POST", f"/pilot/api/matters/{matter}/commands", OWNER, dict(MALFORMED)


def _ask_everything(
    base: Path, tmp_path: Path, table: str | None, how: str | None, only: str | None = None
) -> list[tuple[Any, ...]]:
    """In a copy of each base store, damage the table and ask every request.

    Each answer is held to the four assertions. Returns the answers of all stores.
    """

    answers: list[tuple[Any, ...]] = []
    for step, matters in STORES.items():
        api = _copy(base, tmp_path, step)
        written = _damage(api.service, table, how, only) if table and how else []
        answers += _ask(api, list(matters), table, written)
    return answers


def _ask(
    api: PilotApi, matters: list[str], table: str | None, written: list[str]
) -> list[tuple[Any, ...]]:
    documented = _documented()
    shown_as_stored = SHOWN_AS_STORED.get(table or "", set())
    # The beginning of each damaged text, which the library's message quoted. It opens
    # with a brace and a quoted key, so no answer holds it for another reason. Its end can
    # be words the application shows elsewhere and is not looked for.
    fragments = {MARKER} | {text[:24] for text in written if len(text) >= 24}
    answers = []
    for method, path, actor, body in _requests(api.service, matters):
        asked = (method, path, actor, (body or {}).get("command"))
        try:
            status, payload, _ = api.handle(method, path, {"X-Pilot-Actor": actor}, body)
        except Exception as error:  # noqa: BLE001 - the assertion is that nothing is raised
            raise AssertionError(f"{asked} raised {type(error).__name__}: {error}") from error
        if status not in (200, 201):
            assert (status, payload["error"]) in documented, (asked, status, payload)
        read = payload
        if isinstance(payload, dict) and actor and ACTORS[actor] != "business_requester":
            read = {key: item for key, item in payload.items() if key not in shown_as_stored}
        for text in _strings(read):
            for words in LIBRARY_TEXT:
                assert words not in text, (asked, words, text[:300])
            for fragment in fragments:
                assert fragment not in text, (asked, fragment, text[:300])
        answers.append((*asked, status, payload))
    _the_requesters_list_says_what_each_view_says(answers)
    return answers


def _the_requesters_list_says_what_each_view_says(answers: list[tuple[Any, ...]]) -> None:
    """Where the requester's list answers, each entry agrees with their view of the matter.

    An entry has the label of the status in the view, or, where the view answers that a
    stored row cannot be read or that the version row is missing, that message as
    ``requester_status_error`` and no label. Whatever was damaged, the two never differ.
    """

    asked = {
        (path, actor): (status, payload)
        for _, path, actor, command, status, payload in answers
        if not command
    }
    status, listed = asked[("/pilot/api/matters", REQUESTER)]
    if status != 200:
        return
    for entry in listed["matters"]:
        status, view = asked[(f"/pilot/api/matters/{entry['matter_id']}", REQUESTER)]
        if status == 200:
            assert "requester_status_error" not in entry, entry
            assert entry["requester_status_label"] == view["requester_status"]["label"], entry
        else:
            assert "requester_status_label" not in entry, entry
            assert entry["requester_status_error"] == view["message"], (entry, view)


def _worded(answers: list[tuple[Any, ...]]) -> list[str]:
    return [
        payload["message"]
        for *_, status, payload in answers
        if status == 422 and CANNOT in payload["message"]
    ]


def test_the_healthy_store_answers_every_request_in_documented_words(base: Path, tmp_path) -> None:
    # What the damaged stores are compared with. Nothing here says that a row cannot be
    # read, every state is reached, and each kind of answer the cases below can get occurs.
    answers = _ask_everything(base, tmp_path, None, None)
    assert _worded(answers) == []
    statuses = {status for *_, status, _ in answers}
    assert statuses == {200, 400, 403, 409, 422}
    opened = [path for _, path, _, _, status, _ in answers if path.endswith("/package")]
    assert opened and len(answers) > 200


MATTER_TABLES = [table for table in JSON_COLUMNS if table != "actors"]


@pytest.mark.parametrize("how", list(DAMAGES))
@pytest.mark.parametrize("table", MATTER_TABLES)
def test_a_damaged_row_of_any_table_is_answered_in_words(
    base: Path, tmp_path, table: str, how: str
) -> None:
    answers = _ask_everything(base, tmp_path, table, how)
    worded = _worded(answers)
    readable = DAMAGES[how][1]
    # No damage to a matter's row stops a matter list, a requester's included: their list
    # keeps the matter and gives the error in its entry, which the check in ``_ask`` compares
    # with the matter's view. Four stores, six actors.
    lists = [status for _, path, _, _, status, _ in answers if path == "/pilot/api/matters"]
    assert lists == [200] * (len(STORES) * len(ACTORS))
    kept = [
        entry
        for _, path, actor, _, _, payload in answers
        if path == "/pilot/api/matters" and actor == REQUESTER
        for entry in payload["matters"]
        if "requester_status_error" in entry
    ]
    # Of the rows a requester's status reads, those of four tables can stop it.
    assert bool(kept) == (
        not readable
        and table in {"matter_versions", "changes", "comments", "deliverable_manifests"}
    ), (table, how, kept)
    if table == "events":
        # An event payload is read for the audit, and for the comments the events name.
        # It never stops a request. The chain check reports it, in its own words, to the
        # reviewers.
        assert worded == []
        chains = [
            payload["audit_chain"]["verified"]
            for _, path, _, _, status, payload in answers
            if status == 200 and path.endswith("/history")
        ]
        assert chains and not any(chains)
    elif readable:
        assert worded == [], worded[:3]
    else:
        # Each such answer names a matter of the store and the kind of row.
        assert worded, (table, how)
        for message in worded:
            assert re.match(r"(a|the|version) .*\bmatter PM-[A-Z0-9-]+ " + CANNOT, message), message


@pytest.mark.parametrize("how", list(DAMAGES))
@pytest.mark.parametrize("actor", list(ACTORS))
def test_a_damaged_actor_record_is_answered_in_words(
    base: Path, tmp_path, actor: str, how: str
) -> None:
    # One record at a time: every request reads the record of the actor who makes it, so
    # with every record damaged no request would get past its first read.
    answers = _ask_everything(base, tmp_path, "actors", how, only=actor)
    worded = _worded(answers)
    if DAMAGES[how][1]:
        assert worded == [], worded[:3]
        return
    # The actor list stops, and names the actor. So does every request the actor makes.
    named = f"the record of actor {actor} {CANNOT}: "
    by_request = {
        (path, who): payload for _, path, who, command, _, payload in answers if not command
    }
    assert by_request[("/pilot/api/actors", "")]["message"].startswith(named)
    assert by_request[("/pilot/api/matters", actor)]["message"].startswith(named)
    # Where the record is read because the actor decided on a matter, the matter is named.
    for message in worded:
        assert message.startswith(named) or re.match(
            r"the record of an actor who decided on matter PM-[A-Z0-9-]+ " + CANNOT, message
        ), message


# -- each reader's own sentence ---------------------------------------------------------


def _get(api: PilotApi, actor: str, path: str) -> tuple[int, Any]:
    status, answer, _ = api.handle("GET", path, {"X-Pilot-Actor": actor})
    return status, answer


def _post(api: PilotApi, actor: str, matter: str, command: str, **args: Any) -> tuple[int, Any]:
    body = {"command": command, "expected_revision": revision(api.service, matter), "args": args}
    status, answer, _ = api.handle(
        "POST", f"/pilot/api/matters/{matter}/commands", {"X-Pilot-Actor": actor}, body
    )
    return status, answer


def _cannot(what: str, noun: str, problem: str) -> tuple[int, Any]:
    message = f"{what} {CANNOT}: {problem.format(noun=noun)}"
    return 422, {"error": "invalid_command", "message": message}


def _rewrite(service: PilotService, table: str, column: str, where: str, change: Any) -> str:
    """Write ``change(stored)`` over the one row ``where`` finds; return what was stored."""

    with service.store.transaction() as connection:
        [(rowid, stored)] = connection.execute(
            f"SELECT rowid, {column} FROM {table} WHERE {where}"
        ).fetchall()
        connection.execute(
            f"UPDATE {table} SET {column} = ? WHERE rowid = ?", (change(stored), rowid)
        )
    return str(stored)


def _retype(field: str, value: Any) -> Callable[[str], str]:
    return lambda stored: json.dumps({**json.loads(stored), field: value})


NO_TEXT = [
    pytest.param("comment_added", ["c-009"], id="written, a list"),
    pytest.param("comment_added", {MARKER: 1}, id="written, an object"),
    pytest.param("comment_added", 7, id="written, a number"),
    pytest.param("change_decided", [], id="decided, an empty list"),
]


@pytest.mark.parametrize(("event_type", "comment_id"), NO_TEXT)
def test_an_event_whose_comment_id_is_no_text_stops_no_request(
    base: Path, tmp_path, capsys, monkeypatch, event_type: str, comment_id: Any
) -> None:
    # The export gate asks the events which comments were written, to find one the store
    # lost. It counted what every such payload held under `comment_id`, so a list or an
    # object there, in an edited store, raised a TypeError that nothing caught: on every
    # view of the matter, on the package route and on the requester's whole matter list.
    # Such a payload names no comment. It stays what it was before: a payload that no
    # longer matches, which the chain check reports to the reviewers.
    api = _copy(base, tmp_path, "B44")
    matter = SPECIALIST_MATTER
    view, package = f"/pilot/api/matters/{matter}", f"/pilot/api/matters/{matter}/package"
    assert _get(api, REQUESTER, package)[0] == 200

    def write_it(service: PilotService) -> None:
        with service.store.transaction() as connection:
            rowid, stored = connection.execute(
                "SELECT rowid, payload FROM events WHERE matter_id = ? AND event_type = ? "
                "ORDER BY seq LIMIT 1",
                (matter, event_type),
            ).fetchone()
            connection.execute(
                "UPDATE events SET payload = ? WHERE rowid = ?",
                (json.dumps({**json.loads(stored), "comment_id": comment_id}), rowid),
            )

    write_it(api.service)
    # The requester's list keeps the matter, and their view answers. The delivery no
    # longer stands, because the gate fails on the chain, so no package is opened.
    status, listed = _get(api, REQUESTER, "/pilot/api/matters")
    assert status == 200 and [entry["requester_status_label"] for entry in listed["matters"]] == [
        "In review"
    ]
    status, told = _get(api, REQUESTER, view)
    assert status == 200 and told["package"]["may_open"] is False
    for actor in (REQUESTER, OWNER, SPECIALIST, APPROVER_GC):
        status, answer = _get(api, actor, package)
        assert (status, answer["error"]) == (403, "permission_denied"), actor
    for actor in (OWNER, SPECIALIST, APPROVER_GC):
        status, seen = _get(api, actor, view)
        assert status == 200 and seen["audit_chain"]["verified"] is False, actor
        failing = [c["check_id"] for c in seen["eligibility"]["checks"] if c["status"] == "fail"]
        assert failing == ["audit_chain_verified"], actor
        # No comment is reported as lost: the payload names none, and none was lost.
        assert not any("is not in the store" in c["detail"] for c in seen["eligibility"]["checks"])
    with api.service.store.reading() as connection:
        assert api.service._comments_not_in_store(connection, matter) == []
    # `pilot verify` asks the same of every matter of the store, after its checks of the
    # three scripted matters, and it stops on the first of those that the store does not
    # hold. So it is run on a store that holds all three, each at the end of its script,
    # with the same payload written into it. Until 2026-12-01 it was run on the store
    # above, where it stopped on "unknown matter PM-ROUTINE-001" before it read a payload.
    # It writes its report and no traceback. No step record is given, so the three checks
    # on the processes fail as well; the one other failing check is the event chain of the
    # matter, and no comment is listed as lost.
    full = _copy(base, tmp_path, "B45").service
    run_until(full, "routine", "A13")
    run_until(full, "blocked", "C10")
    write_it(full)
    monkeypatch.delenv("PILOT_EXPORT_ROOT", raising=False)
    out_folder = tmp_path / "reports"
    out_folder.mkdir()
    (out_folder / "rehearsal-steps.json").write_text("[]", encoding="utf-8")
    assert pilot_cli(["verify", "--db", str(full.store.path), "--out", str(out_folder)]) == 1
    said, errors = capsys.readouterr()
    assert errors == "" and said.startswith("rehearsal failed: ") and "Traceback" not in said
    report = json.loads((out_folder / "rehearsal-report.json").read_text(encoding="utf-8"))
    assert [check["check"] for check in report["checks"] if not check["passed"]] == [
        "PM-ROUTINE-001: steps ran in more than one process",
        f"{matter}: steps ran in more than one process",
        f"{matter}: event chain intact",
        "PM-BLOCKED-003: steps ran in more than one process",
    ]
    assert not any("is in the store" in check["check"] for check in report["checks"])


IN_THE_TEXT = "1 problem(s) in the stored {noun}, the first in the text as a whole ({kind})"
IN_THE_FIELD = "1 problem(s) in the stored {noun}, the first in the field {field} ({kind})"
A_MANIFEST = [
    pytest.param(
        lambda s: s[:300], IN_THE_TEXT.format(noun="{noun}", kind="json_invalid"), id="cut"
    ),
    pytest.param(lambda s: "", IN_THE_TEXT.format(noun="{noun}", kind="json_invalid"), id="empty"),
    pytest.param(
        lambda s: json.dumps([json.loads(s)]),
        IN_THE_TEXT.format(noun="{noun}", kind="dict_type"),
        id="a list",
    ),
    pytest.param(
        _retype("folder", {MARKER: 1}),
        IN_THE_FIELD.format(noun="{noun}", field="folder", kind="string_type"),
        id="the folder retyped",
    ),
    pytest.param(
        lambda s: json.dumps({k: v for k, v in json.loads(s).items() if k != "files"}),
        IN_THE_FIELD.format(noun="{noun}", field="files", kind="missing"),
        id="the files missing",
    ),
    pytest.param(
        lambda s: json.dumps({**json.loads(s), "synthetic": 1, "matter_version": True}),
        "2 problem(s) in the stored {noun}, the first in the field matter_version (int_type)",
        id="two fields retyped",
    ),
    pytest.param(
        lambda s: json.dumps({MARKER: MARKER}),
        f"{len(deliverable.MANIFEST_FIELDS)} problem(s) in the stored {{noun}}, the first in "
        "the field schema (missing)",
        id="other keys",
    ),
]


@pytest.mark.parametrize(("damage", "problem"), A_MANIFEST)
def test_a_manifest_that_cannot_be_read_names_the_matter(
    base: Path, tmp_path, damage: Callable[[str], str], problem: str
) -> None:
    # A stored manifest that cannot be read raised the JSON decoder's error, a KeyError or
    # a TypeError, which nothing caught. It is answered as every other stored row is.
    api = _copy(base, tmp_path, "B44")
    matter = SPECIALIST_MATTER
    refused = _cannot(f"a manifest of matter {matter}", "manifest", problem)
    view, package = f"/pilot/api/matters/{matter}", f"/pilot/api/matters/{matter}/package"
    for actor in (REQUESTER, OWNER):
        assert _get(api, actor, view)[0] == 200 and _get(api, actor, package)[0] == 200

    # The manifest of the package that may be opened: every view of the matter reads every
    # manifest of it, and the package route reads this one for the folder of the file.
    stored = _rewrite(
        api.service, "deliverable_manifests", "body", "kind = 'delivery_package'", damage
    )
    for actor in (REQUESTER, OWNER):
        assert _get(api, actor, view) == refused, actor
        assert _get(api, actor, package) == refused, actor
    assert MARKER not in refused[1]["message"] and stored[:12] not in refused[1]["message"]
    # The requester's list reads what their view reads. It keeps the matter and gives the
    # view's message in the entry, where the label "Ready for you" was.
    status, listed = _get(api, REQUESTER, "/pilot/api/matters")
    [entry] = listed["matters"]
    assert status == 200 and "requester_status_label" not in entry
    assert entry["requester_status_error"] == refused[1]["message"]
    assert _get(api, OWNER, "/pilot/api/matters")[0] == 200
    _rewrite(
        api.service, "deliverable_manifests", "body", "kind = 'delivery_package'", lambda s: stored
    )

    # The manifest of the internal review draft, which no requester is shown: the views
    # stop as well, and the package, whose own manifest can be read, still opens.
    _rewrite(api.service, "deliverable_manifests", "body", "kind = 'internal_review'", damage)
    for actor in (REQUESTER, OWNER):
        assert _get(api, actor, view) == refused, actor
        assert _get(api, actor, package)[0] == 200, actor


def test_a_manifest_is_read_by_the_fields_the_application_writes(base: Path, tmp_path) -> None:
    # The reader and the writer share one list. Every stored manifest, of an internal
    # review draft and of a package, has exactly these fields, each of this JSON type.
    api = _copy(base, tmp_path, "B44")
    with api.service.store.reading() as connection:
        rows = connection.execute("SELECT kind, body FROM deliverable_manifests").fetchall()
    assert sorted(row["kind"] for row in rows) == ["delivery_package", "internal_review"]
    for row in rows:
        written = json.loads(row["body"])
        assert {key: type(value) for key, value in written.items()} == deliverable.MANIFEST_FIELDS

    # A key written into the store by hand is not passed on, as a model ignores a field
    # it does not declare. The view gives the manifest as it gave it before.
    view = f"/pilot/api/matters/{SPECIALIST_MATTER}"
    before = {actor: _get(api, actor, view) for actor in (REQUESTER, OWNER)}
    assert len(before[OWNER][1]["manifests"]) == 2 and len(before[REQUESTER][1]["delivery"]) == 1
    _rewrite(
        api.service,
        "deliverable_manifests",
        "body",
        "kind = 'delivery_package'",
        lambda s: json.dumps({**json.loads(s), MARKER: MARKER}, sort_keys=True),
    )
    after = {actor: _get(api, actor, view) for actor in (REQUESTER, OWNER)}
    assert after[REQUESTER] == before[REQUESTER]
    assert after[OWNER][1]["manifests"] == before[OWNER][1]["manifests"]


A_REQUEST = [
    pytest.param(lambda s: s[:8], IN_THE_TEXT.format(noun="{noun}", kind="json_invalid"), id="cut"),
    pytest.param(
        lambda s: json.dumps(json.loads(s)["comment_ids"]),
        IN_THE_TEXT.format(noun="{noun}", kind="dict_type"),
        id="a list",
    ),
    pytest.param(
        lambda s: "{}",
        IN_THE_FIELD.format(noun="{noun}", field="comment_ids", kind="missing"),
        id="no comment named",
    ),
    pytest.param(
        _retype("comment_ids", MARKER),
        IN_THE_FIELD.format(noun="{noun}", field="comment_ids", kind="list_type"),
        id="the comments as one text",
    ),
    pytest.param(
        _retype("comment_ids", [{MARKER: 1}]),
        IN_THE_FIELD.format(noun="{noun}", field="comment_ids", kind="string_type"),
        id="a comment that is no text",
    ),
]


@pytest.mark.parametrize(("damage", "problem"), A_REQUEST)
def test_a_revision_request_that_cannot_be_read_names_the_matter(
    base: Path, tmp_path, damage: Callable[[str], str], problem: str
) -> None:
    # The stored revision request names the comments the matter owner has to answer.
    # `submit_revision` reads it, and so does a reviewer's view while the matter is in
    # `revision_requested`, where it says whether that command is open. A payload that is no
    # JSON raised the decoder's error; one of another shape was read as naming no comment,
    # or as naming each letter of a text.
    api = _copy(base, tmp_path, "B28")
    matter = SPECIALIST_MATTER
    view = f"/pilot/api/matters/{matter}"
    assert _post(api, OWNER, matter, "submit_revision", note=NOTE)[0] == 409
    _rewrite(api.service, "decisions", "payload", "kind = 'revision_request'", damage)
    refused = _cannot(
        f"the latest revision request on matter {matter}", "revision request", problem
    )
    assert _get(api, OWNER, view) == refused
    assert _get(api, APPROVER_GC, view) == refused
    assert _post(api, OWNER, matter, "submit_revision", note=NOTE) == refused
    assert MARKER not in refused[1]["message"]
    # A requester's view and list do not read it, and no list does.
    status, told = _get(api, REQUESTER, view)
    assert status == 200 and told["requester_status"]["label"] == "In review"
    assert _get(api, REQUESTER, "/pilot/api/matters")[0] == 200
    assert _get(api, OWNER, "/pilot/api/matters")[0] == 200


def test_a_stored_actor_record_that_cannot_be_read_stops_seeding_in_words(
    base: Path, tmp_path, capsys, monkeypatch
) -> None:
    # `pilot seed` registers each synthetic actor and compares it with the stored record.
    # A record it cannot read is named, and the command ends without a traceback.
    monkeypatch.delenv("PILOT_EXPORT_ROOT", raising=False)
    api = _copy(base, tmp_path, "B42")
    db = api.service.store.path
    _rewrite(api.service, "actors", "body", f"actor_id = '{OTHER_OWNER}'", lambda s: s[:40])
    named = (
        f"the record of actor {OTHER_OWNER} {CANNOT}: 1 problem(s) in the stored record, the "
        "first in the text as a whole (json_invalid)"
    )
    synthetic = {actor.actor_id: actor for actor in SYNTHETIC_ACTORS}
    assert api.service.register_actor(synthetic[OWNER]).actor_id == OWNER
    with pytest.raises(InvalidCommandError) as refused:
        api.service.register_actor(synthetic[OTHER_OWNER])
    assert str(refused.value) == named
    assert pilot_cli(["seed", "--db", str(db)]) == 2
    out, err = capsys.readouterr()
    assert (out, err) == ("", f"refusing to seed {db}: {named}\n")


def test_a_refusal_is_not_recorded_under_a_role_that_cannot_be_read(base: Path, tmp_path) -> None:
    # A refused command is recorded on the matter's chain with the role of the actor who
    # sent it. If that record cannot be read when the refusal is written, no role is made
    # up: the error names the record and no event is written.
    api = _copy(base, tmp_path, "B42")
    service, matter = api.service, SPECIALIST_MATTER
    refusal = PermissionDeniedError("not assigned")

    def events() -> int:
        with service.store.reading() as connection:
            (count,) = connection.execute("SELECT COUNT(*) FROM events").fetchone()
        return int(count)

    before = events()
    service._record_refusal(APPROVER_LEAD, matter, "approve", refusal, Stamp())
    service._record_refusal("syn-nobody", matter, "approve", refusal, Stamp())
    assert events() == before + 2
    with service.store.reading() as connection:
        roles = [
            row["role"]
            for row in connection.execute("SELECT role FROM events ORDER BY event_id DESC LIMIT 2")
        ]
    assert roles == ["unverified", "final_approver"]
    _rewrite(service, "actors", "body", f"actor_id = '{APPROVER_LEAD}'", _retype("role", MARKER))
    with pytest.raises(InvalidCommandError) as refused:
        service._record_refusal(APPROVER_LEAD, matter, "approve", refusal, Stamp())
    assert str(refused.value) == (
        f"the record of actor {APPROVER_LEAD} {CANNOT}: 1 problem(s) in the stored record, the "
        "first in the field role (literal_error)"
    )
    assert events() == before + 2


def test_the_server_serves_a_store_whose_actor_records_cannot_be_read(
    base: Path, tmp_path, monkeypatch
) -> None:
    # The server seeds the synthetic actors into a store that has none. It asked by reading
    # every record, so one record that could not be read stopped every request before the
    # API existed, the page included. It now asks whether a record exists.
    import runtime_agent.app as app

    damaged = _copy(base, tmp_path, "B42").service
    _rewrite(damaged, "actors", "body", f"actor_id = '{OTHER_OWNER}'", lambda s: s[:40])
    with damaged.store.reading() as connection:
        before = list(connection.iterdump())
    monkeypatch.delenv("PILOT_EXPORT_ROOT", raising=False)
    monkeypatch.setenv("PILOT_DB", str(damaged.store.path))
    monkeypatch.setattr(app, "_pilot_api", None)
    api = app.pilot_api()
    assert api.handle("GET", "/pilot", {})[:2] == (200, REVIEW_ROOM_HTML)
    status, answer, _ = api.handle("GET", "/pilot/api/actors", {})
    assert (status, answer["error"]) == (422, "invalid_command")
    assert answer["message"].startswith(f"the record of actor {OTHER_OWNER} {CANNOT}: ")
    # Nothing was seeded over the store, and nothing else was written.
    with damaged.store.reading() as connection:
        assert list(connection.iterdump()) == before
    assert damaged.has_actors()

    # A store without any actor is seeded as before.
    monkeypatch.setenv("PILOT_DB", str(tmp_path / "fresh" / "pilot.sqlite3"))
    monkeypatch.setattr(app, "_pilot_api", None)
    fresh = app.pilot_api()
    assert not PilotService(PilotStore(tmp_path / "empty" / "pilot.sqlite3")).has_actors()
    status, answer, _ = fresh.handle("GET", "/pilot/api/actors", {})
    assert status == 200
    assert [actor["actor_id"] for actor in answer["actors"]] == sorted(ACTORS)


def test_the_reports_stop_in_words_on_a_row_that_cannot_be_read(
    base: Path, tmp_path, capsys, monkeypatch
) -> None:
    # `pilot metrics` and `pilot verify` read the current version of every matter and its
    # proposed changes. They read them as the service does, so a row that cannot be read
    # ends the command with the service's sentence and without a traceback.
    monkeypatch.delenv("PILOT_EXPORT_ROOT", raising=False)
    service = _copy(base, tmp_path, "B45").service
    db = str(service.store.path)
    assert pilot_cli(["metrics", "--db", db]) == 0
    out, err = capsys.readouterr()
    assert out.startswith("# Pilot measurement report") and err == ""

    with service.store.reading() as connection:
        version = service._matter(connection, SPECIALIST_MATTER)["current_version"]
    this_version = f"matter_id = '{SPECIALIST_MATTER}' AND version = {version}"
    stored = _rewrite(service, "matter_versions", "body", this_version, lambda s: s[:200])
    assert pilot_cli(["metrics", "--db", db]) == 2
    out, err = capsys.readouterr()
    assert (out, err) == (
        "",
        f"metrics stopped on {db}: version {version} of matter {SPECIALIST_MATTER} {CANNOT}: "
        "1 problem(s) in the stored version, the first in the text as a whole (json_invalid)\n",
    )
    _rewrite(service, "matter_versions", "body", this_version, lambda s: stored)

    with service.store.transaction() as connection:
        cut = connection.execute(
            f"UPDATE changes SET body = substr(body, 1, 30) WHERE {this_version}"
        ).rowcount
    assert cut > 0
    assert pilot_cli(["metrics", "--db", db]) == 2
    out, err = capsys.readouterr()
    assert (out, err) == (
        "",
        f"metrics stopped on {db}: a proposed change of version {version} of matter "
        f"{SPECIALIST_MATTER} {CANNOT}: 1 problem(s) in the stored change, the first in the "
        "text as a whole (json_invalid)\n",
    )

    # `verify` reads the matters of the three scripts. In a store without one of them it
    # says so and writes no report.
    out_folder = tmp_path / "reports"
    out_folder.mkdir()
    (out_folder / "rehearsal-steps.json").write_text("[]", encoding="utf-8")
    assert pilot_cli(["verify", "--db", db, "--out", str(out_folder)]) == 2
    out, err = capsys.readouterr()
    assert (out, err) == ("", f"verify stopped on {db}: unknown matter PM-ROUTINE-001\n")
    assert [path.name for path in out_folder.iterdir()] == ["rehearsal-steps.json"]


# -- the page ---------------------------------------------------------------------------


def test_the_room_looks_at_the_answer_before_it_reads_the_actors() -> None:
    # The page read `payload.actors` whatever the status was. On an answer that is not the
    # actor list it now shows the alert with the server's message and stops: no role to
    # choose, no matter list. The browser test reads it on the page
    # (tests/test_review_room_browser.py).
    not_loaded = '"The actors could not be loaded."'
    assert REVIEW_ROOM_HTML.count(not_loaded) == 1
    start = REVIEW_ROOM_HTML.split("async function start() {", 1)[1].split("\nstart();", 1)[0]
    check = start.index("if (response.status !== 200) {")
    assert (
        check < start.index(not_loaded) < start.index("return; }") < start.index("state.actors =")
    )
    assert start.count("await loadList()") == 2 and start.index("return; }") < start.index(
        "await loadList()"
    )
    assert 'payload.message || "The server gave no reason."' in start
    assert "innerHTML" not in REVIEW_ROOM_HTML


# -- the records --------------------------------------------------------------------------


def _what_the_service_calls_each_row(base: Path, tmp_path: Path) -> list[str]:
    """The opening of each error, as the service gives it for a damaged row of each kind.

    The matter is written as X, the version as N and the actor as A, as the records do.
    """

    cut = lambda stored: stored[:9]  # noqa: E731
    api = _copy(base, tmp_path, "B28")
    view = f"/pilot/api/matters/{SPECIALIST_MATTER}"
    with api.service.store.reading() as connection:
        version = api.service._matter(connection, SPECIALIST_MATTER)["current_version"]
    said = []
    stored = _rewrite(api.service, "decisions", "payload", "kind = 'revision_request'", cut)
    said.append(_get(api, OWNER, view))
    _rewrite(api.service, "decisions", "payload", "kind = 'revision_request'", lambda s: stored)
    _rewrite(api.service, "deliverable_manifests", "body", "kind = 'internal_review'", cut)
    said.append(_get(api, OWNER, view))
    with api.service.store.transaction() as connection:
        connection.execute("DELETE FROM deliverable_manifests")
        connection.execute(
            "UPDATE findings SET body = substr(body, 1, 9) WHERE matter_id = ? AND version = ?",
            (SPECIALIST_MATTER, version),
        )
    said.append(_get(api, OWNER, view))
    _rewrite(api.service, "actors", "body", f"actor_id = '{OTHER_OWNER}'", cut)
    said.append(_get(api, "", "/pilot/api/actors"))
    names = []
    for status, answer in said:
        assert status == 422, answer
        what, _ = answer["message"].split(f" {CANNOT}: ")
        what = what.replace(SPECIALIST_MATTER, "X").replace(f"version {version}", "version N")
        names.append(what.replace(OTHER_OWNER, "A"))
    return names


def test_the_records_say_what_every_other_stored_row_answers(base: Path, tmp_path) -> None:
    request, manifest, finding, record = (
        f'"{name}"' for name in _what_the_service_calls_each_row(base, tmp_path)
    )
    assert (finding, manifest, request, record) == (
        '"a finding of version N of matter X"',
        '"a manifest of matter X"',
        '"the latest revision request on matter X"',
        '"the record of actor A"',
    )
    # The sentence of the page, as its script writes it. The browser test reads it on the
    # page (tests/test_review_room_browser.py).
    not_loaded = '"The actors could not be loaded."'
    assert REVIEW_ROOM_HTML.count(not_loaded) == 1

    guide = " ".join((DOCS / "API.md").read_text(encoding="utf-8").split())
    room = guide.split("## Pilot review-room API ", 1)[1].split(" ## ", 1)[0]
    for sentence in (
        "Every other stored row the pilot reads answers in the same words, and none answers "
        "with the validation library's own message or a JSON decoder's.",
        f"A finding of the current version, which no requester's view reads, is named {finding}.",
        f"A stored manifest is named {manifest}: every view of the matter reads every manifest "
        "of it, and the package route reads the manifest of the package it opens.",
        "A manifest is read at its top level: each field the application writes has to be "
        "there with its JSON type, and a key the application does not write is not passed on.",
        "The stored revision request, which `submit_revision` and a reviewer's view of a matter "
        f"in `revision_requested` read, is named {request}.",
        "Where every actor record is read at once, the message names the record that cannot be "
        f"read, {record}.",
        "`GET /pilot/api/actors` stops with it and gives no actors, because an actor record is "
        "installation data and the fault must be seen.",
        f"The review room then shows {not_loaded} and that message, and loads nothing else.",
        "`prepare_delivery` and `export_internal_review`, which read every actor record for the "
        "names in the files they write, stop with it too and write nothing; for the record of "
        "an actor who signed off or approved they are answered with the message on an actor "
        "who decided, which the gate gives first.",
    ):
        assert sentence in room, sentence

    # The runbook's row on the page: one row, in full, below the two rows on a matter's rows.
    runbook = (DOCS / "pilot" / "RUNBOOK.md").read_text(encoding="utf-8")
    rows = runbook.split("## 9. Recovery and troubleshooting", 1)[1].splitlines()
    [row] = [line for line in rows if line.startswith(f"| The room shows {not_loaded} |")]
    own = f'"{record[1:-1]} {CANNOT}"'
    assert row == (
        f"| The room shows {not_loaded} | The store holds an actor record which the application "
        "cannot read. The actor list (`GET /pilot/api/actors`), which the room loads first, "
        f"stops with {own}. The message names the actor and repeats nothing of the stored "
        "text. The room shows it under that heading and loads nothing else: no role can be "
        "chosen and no matter is listed. An actor record is installation data, so the list is "
        "not given without it and no record is made up. The server still starts on such a "
        "store and does not seed the synthetic actors over it. Preserve the store file and "
        "inform the pilot lead. |"
    )
    assert rows[rows.index(row) - 1].startswith('| A matter view answers "a comment on matter X", ')
    for name in (finding, manifest, request):
        assert name in rows[rows.index(row) - 1], name
