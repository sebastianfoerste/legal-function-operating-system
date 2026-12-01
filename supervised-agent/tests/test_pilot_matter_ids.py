"""A matter is opened only under an id that is one folder name.

The id of a matter is the first part of the folder its exports are written into, under the
export root. Until 2026-12-01 the API opened a matter under any text. An export for a
matter whose id is not one folder name was refused since 2026-11-30, so such a matter
could be opened and then never exported. The owner decided on 2026-12-01 that it is not
opened. The rule is asked in one place, by every way a matter is opened: the route of the
API, the service, the script runner and the command line that runs a script. A store that
already holds such a matter keeps it, and its export stays refused. Everything here is
synthetic.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from src.pilot import service as service_module
from src.pilot.api import PilotApi
from src.pilot.cli import main as pilot_cli
from src.pilot.fixtures import build_synthetic_msa
from src.pilot.models import PilotIntake
from src.pilot.review_room import REVIEW_ROOM_HTML
from src.pilot.scenario_runner import ScenarioRunner, load_scenario, scenario_paths
from src.pilot.service import (
    MATTER_ID_RULE,
    InvalidCommandError,
    PilotError,
    PilotService,
    is_one_folder_name,
    new_matter_id_problem,
)
from tests.pilot_support import (
    APPROVER_LEAD,
    OWNER,
    REQUESTER,
    make_service,
    opening_as_until_2026_12_01,
    revision,
    scenario,
)

DOCS = Path(__file__).resolve().parents[1] / "docs"
REFUSED = f"no matter is opened under this id: {MATTER_ID_RULE}"
# What the export guard refuses since 2026-11-30: an id that is not one folder name.
NO_FOLDER_NAME = ["..", ".", "PM-A/B", "PM-A/", "./PM-A", "PM-A/.", "PM-A//", "x/../PM-A", "/PM-A"]
# What else the id of a new matter must not be, and why (`service.MATTER_ID_RULE`).
NOT_PORTABLE = [
    pytest.param(" ", id="one space"),
    pytest.param("   ", id="only spaces"),
    pytest.param("...", id="only dots"),
    pytest.param("PM-A.", id="a dot at the end"),
    pytest.param("PM-A ", id="a space at the end"),
    pytest.param(" PM-A", id="a space at the start"),
    pytest.param("PM A", id="a space inside"),
    pytest.param(".PM-A", id="a dot at the start"),
    pytest.param("-PM-A", id="a hyphen at the start"),
    pytest.param("_PM-A", id="an underscore at the start"),
    pytest.param("PM\\A", id="a backslash"),
    pytest.param("PM\\..\\A", id="backslashes and dots"),
    pytest.param("C:", id="a drive"),
    pytest.param("PM:A", id="a colon"),
    pytest.param("PM\nA", id="a line break"),
    pytest.param("PM-A\n", id="a line break at the end"),
    pytest.param("PM\tA", id="a tab"),
    pytest.param("PM\x00A", id="a null character"),
    pytest.param("PM\x7fA", id="the delete character"),
    pytest.param("PM\u0085A", id="a control character above ASCII"),
    pytest.param("PM‮A", id="a direction override"),
    pytest.param("PM-Ünï-1", id="letters outside A to Z"),
    pytest.param("PM-Ａ", id="a full-width letter"),
    pytest.param("PM<A>", id="angle brackets"),
    pytest.param("PM*", id="an asterisk"),
    pytest.param("P" * 65, id="65 characters"),
    pytest.param("P" * 300, id="300 characters"),
]
NO_TEXT = [
    pytest.param(7, id="a number"),
    pytest.param(0, id="zero"),
    pytest.param(True, id="true"),
    pytest.param(False, id="false"),
    pytest.param(["PM-A"], id="a list"),
    pytest.param([], id="an empty list"),
    pytest.param({"id": "PM-A"}, id="an object"),
]
TAKEN = [
    "PM-ROUTINE-001",
    "PM-SPECIALIST-002",
    "PM-BLOCKED-003",
    "PM-UI-MB3X9K2A",
    "PM-19B36A41",
    "test-matter",
    "M-0",
    "a",
    "7",
    "PM_1.2-x",
    "P" * 64,
]


def _open(api: PilotApi, matter_id: Any, actor: str = REQUESTER) -> tuple[int, Any]:
    body = {"scenario_id": "routine", "matter_id": matter_id}
    status, answer, _ = api.handle("POST", "/pilot/api/matters", {"X-Pilot-Actor": actor}, body)
    return status, answer


def _everything(service: PilotService, tmp_path: Path) -> tuple[list[str], list[str]]:
    """The store as SQL text, and every file and folder under the test's folder."""

    with service.store.reading() as connection:
        stored = list(connection.iterdump())
    return stored, sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*"))


def _do(api: PilotApi, actor: str, matter: str, command: str, **args: Any) -> dict[str, Any]:
    body = {"command": command, "expected_revision": revision(api.service, matter), "args": args}
    status, answer, _ = api.handle(
        "POST", f"/pilot/api/matters/{matter}/commands", {"X-Pilot-Actor": actor}, body
    )
    assert status == 200, (command, answer)
    view: dict[str, Any] = answer
    return view


def _to_review(api: PilotApi, matter: str) -> None:
    _do(api, REQUESTER, matter, "submit_intake")
    _do(api, OWNER, matter, "complete_triage")
    _do(api, OWNER, matter, "assign", role="final_approver", assignee_id=APPROVER_LEAD)
    _do(api, OWNER, matter, "start_review")


@pytest.mark.parametrize(
    "matter_id", [*[pytest.param(m, id=repr(m)) for m in NO_FOLDER_NAME], *NOT_PORTABLE, *NO_TEXT]
)
def test_the_route_opens_no_matter_under_an_id_that_is_not_one_folder_name(
    tmp_path, matter_id: Any
) -> None:
    service = make_service(tmp_path)
    api = PilotApi(service)
    before = _everything(service, tmp_path)
    answer = (400, {"error": "pilot_error", "message": REFUSED})
    assert _open(api, matter_id) == answer
    # The answer says the rule and repeats nothing of the id it was sent.
    assert "PM" not in REFUSED and len(REFUSED) < 300
    # It is the answer to a malformed request, given before the actor is looked up.
    assert _open(api, matter_id, actor="syn-nobody") == answer
    assert _open(api, matter_id, actor=OWNER) == answer
    # Nothing was written: no matter, no event and no folder.
    assert _everything(service, tmp_path) == before
    # The service refuses it for every caller, with the same sentence.
    script = scenario("routine")
    with pytest.raises(PilotError) as refused:
        service.create_matter(
            REQUESTER,
            PilotIntake.model_validate(script["intake"]),
            script["document_name"],
            build_synthetic_msa(script["document_variant"]),
            matter_id=matter_id,
        )
    assert (type(refused.value), str(refused.value)) == (PilotError, REFUSED)
    assert (refused.value.status, refused.value.code) == (400, "pilot_error")
    assert _everything(service, tmp_path) == before


@pytest.mark.parametrize("matter_id", TAKEN)
def test_a_matter_under_an_id_that_is_one_folder_name_is_opened_and_exported(
    tmp_path, matter_id: str
) -> None:
    service = make_service(tmp_path)
    api = PilotApi(service)
    status, opened = _open(api, matter_id)
    assert status == 201 and opened["matter"]["matter_id"] == matter_id
    _to_review(api, matter_id)
    view = _do(api, OWNER, matter_id, "export_internal_review")
    assert [m["folder"] for m in view["manifests"]] == [f"{matter_id}/v1/internal-review"]
    assert (service.export_root / matter_id / "v1" / "internal-review" / "manifest.json").is_file()
    # Its folder lies directly under the export root, by the id as it is written.
    assert [path.name for path in service.export_root.iterdir()] == [matter_id]


def test_an_id_that_is_left_out_or_empty_is_made_by_the_service(tmp_path) -> None:
    service = make_service(tmp_path)
    api = PilotApi(service)
    made = []
    for body in ({"scenario_id": "routine"}, {"scenario_id": "blocked", "matter_id": ""}):
        status, opened, _ = api.handle(
            "POST", "/pilot/api/matters", {"X-Pilot-Actor": REQUESTER}, body
        )
        assert status == 201, opened
        made.append(opened["matter"]["matter_id"])
    status, opened, _ = api.handle(
        "POST",
        "/pilot/api/matters",
        {"X-Pilot-Actor": REQUESTER},
        {"scenario_id": "specialist-revision", "matter_id": None},
    )
    assert status == 201
    made.append(opened["matter"]["matter_id"])
    assert len(set(made)) == 3
    for matter_id in made:
        assert re.fullmatch(r"PM-[0-9A-F]{8}", matter_id), matter_id
        assert new_matter_id_problem(matter_id) is None


def test_the_ids_the_room_and_the_scripts_use_are_taken() -> None:
    # The room names a matter it opens "PM-UI-" and the time in base 36, in upper case.
    assert '"PM-UI-" + Date.now().toString(36).toUpperCase()' in REVIEW_ROOM_HTML
    assert new_matter_id_problem("PM-UI-" + "Z" * 11) is None
    scripts = [load_scenario(path)["matter_id"] for path in scenario_paths()]
    assert scripts == ["PM-ROUTINE-001", "PM-SPECIALIST-002", "PM-BLOCKED-003"]
    for matter_id in scripts:
        assert new_matter_id_problem(matter_id) is None


def test_the_script_runner_and_the_command_line_open_no_such_matter(tmp_path) -> None:
    # A script names the id of its matter. The runner opens the matter through the service,
    # so the refusal is the outcome of the step, and the store holds no matter.
    service = make_service(tmp_path)
    script = {**scenario("routine"), "matter_id": "PM-A/B"}
    first = script["steps"][0]
    assert first["command"] == "create_matter"
    record = ScenarioRunner(service).run_step(script, first)
    assert (record["outcome"], record["message"], record["passed"]) == (
        "pilot_error",
        REFUSED,
        False,
    )
    assert (record["state_after"], record["version_after"]) == (None, None)
    with service.store.reading() as connection:
        assert connection.execute("SELECT COUNT(*) FROM matters").fetchone()[0] == 0

    # `run-segment`, which `rehearse` starts for each part of a script, writes the same
    # record into its report and opens nothing.
    path = tmp_path / "script.json"
    path.write_text(json.dumps({**script, "matter_id": ".."}), encoding="utf-8")
    report = tmp_path / "segment.json"
    db = str(service.store.path)
    assert (
        pilot_cli(
            [
                "run-segment",
                "--db",
                db,
                "--scenario",
                str(path),
                "--start",
                "0",
                "--end",
                "1",
                "--report",
                str(report),
            ]
        )
        == 0
    )
    [written] = json.loads(report.read_text(encoding="utf-8"))
    assert (written["command"], written["outcome"], written["message"], written["passed"]) == (
        "create_matter",
        "pilot_error",
        REFUSED,
        False,
    )
    with service.store.reading() as connection:
        assert connection.execute("SELECT COUNT(*) FROM matters").fetchone()[0] == 0
    assert not (tmp_path / "exports").exists()


def test_an_id_that_differs_from_a_stored_one_only_in_case_is_refused(tmp_path) -> None:
    # Two ids that differ only in upper and lower case name one folder where the file
    # system ignores case, and the export of one matter would be written over the files a
    # manifest of the other names.
    service = make_service(tmp_path)
    api = PilotApi(service)
    assert _open(api, "PM-Case-1")[0] == 201
    before = _everything(service, tmp_path)
    assert _open(api, "PM-Case-1") == (
        422,
        {"error": "invalid_command", "message": "matter PM-Case-1 already exists"},
    )
    for other in ("pm-case-1", "PM-CASE-1", "Pm-cASE-1"):
        assert _open(api, other) == (
            422,
            {
                "error": "invalid_command",
                "message": f"matter PM-Case-1 already exists, and {other} differs from it only "
                "in upper and lower case: the two would share one export folder where the "
                "file system ignores case",
            },
        ), other
    assert _everything(service, tmp_path) == before
    # Another id is opened beside it.
    assert _open(api, "PM-Case-2")[0] == 201


@pytest.mark.parametrize("matter_id", ["..", "PM-A/B", "PM A", "P" * 65])
def test_a_store_that_already_holds_such_a_matter_keeps_it(tmp_path, matter_id: str) -> None:
    # A store written before 2026-12-01 can hold a matter under any text. Nothing is done
    # to it: it is listed, read and worked on as before, and what was refused for it is
    # still refused.
    service = make_service(tmp_path)
    api = PilotApi(service)
    script = scenario("routine")
    with opening_as_until_2026_12_01():
        service.create_matter(
            REQUESTER,
            PilotIntake.model_validate(script["intake"]),
            script["document_name"],
            build_synthetic_msa(script["document_variant"]),
            matter_id=matter_id,
        )
    # The rule is back in force after the block.
    assert _open(api, matter_id) == (400, {"error": "pilot_error", "message": REFUSED})
    assert [entry["matter_id"] for entry in service.list_matters(REQUESTER)] == [matter_id]
    service.submit_intake(REQUESTER, matter_id, revision(service, matter_id))
    service.complete_triage(OWNER, matter_id, revision(service, matter_id))
    service.assign(
        OWNER,
        matter_id,
        revision(service, matter_id),
        role="final_approver",
        assignee_id=APPROVER_LEAD,
    )
    view = service.start_review(OWNER, matter_id, revision(service, matter_id))
    assert view["matter"]["state"] == "review" and view["audit_chain"]["verified"] is True
    if is_one_folder_name(matter_id):
        # One folder name, though not one a new matter may have: its export is written.
        view = service.export_internal_review(OWNER, matter_id, revision(service, matter_id))
        assert [m["folder"] for m in view["manifests"]] == [f"{matter_id}/v1/internal-review"]
    else:
        with pytest.raises(InvalidCommandError) as refused:
            service.export_internal_review(OWNER, matter_id, revision(service, matter_id))
        assert str(refused.value) == (
            f"no export is written for matter {matter_id}: the folder it would be written "
            "into is not a folder of the matter under the export root"
        )
        assert not service.export_root.exists()
    # It is closed as every matter is.
    closed = service.withdraw(
        REQUESTER,
        matter_id,
        revision(service, matter_id),
        note="Opened under an id that is no folder name; opened again under another.",
    )
    assert closed["matter"]["state"] == "closed"


def test_the_rule_is_asked_in_one_place() -> None:
    # The export guard and the opening of a matter ask the same function whether an id is
    # one folder name, and the opening asks more of a new id in the function beside it.
    source = Path(service_module.__file__).read_text(encoding="utf-8")
    assert source.count("Path(matter_id).name") == 1
    assert source.count("is_one_folder_name(matter_id)") == 2
    assert source.count("new_matter_id_problem(matter_id)") == 1
    assert source.count("_NEW_MATTER_ID.fullmatch(") == 1
    # Every id a new matter may have is one the export guard takes.
    for matter_id in TAKEN:
        assert is_one_folder_name(matter_id) and new_matter_id_problem(matter_id) is None
    for matter_id in NO_FOLDER_NAME:
        assert not is_one_folder_name(matter_id)
        assert new_matter_id_problem(matter_id) == REFUSED
    assert MATTER_ID_RULE == (
        "a matter id is one folder name of 1 to 64 characters, made of the letters A to Z and "
        "a to z, the digits, the hyphen, the underscore and the dot; it begins with a letter or "
        "a digit and does not end with a dot"
    )


# -- the records -------------------------------------------------------------------------

# The paragraph of the API guide on the id, below the table of routes. The tests above
# run each sentence.
GUIDE = (
    "`POST /pilot/api/matters` takes an optional `matter_id`.",
    "Where it is left out or empty, the service makes the id (`PM-` and eight characters).",
    "An id that is given has to be one folder name, because the exports of the matter are "
    "written into the folder by that name under the export root: 1 to 64 characters from the "
    "letters A to Z and a to z, the digits, the hyphen, the underscore and the dot, beginning "
    "with a letter or a digit and not ending with a dot.",
    "Any other id is answered 400 `pilot_error` with a message that says this rule and "
    "repeats nothing of the id, before the actor is looked up, and no matter is opened: `..`, "
    "an id with a slash, a backslash, a colon, a space, a control character or a letter "
    "outside A to Z, an id of more than 64 characters, and a value that is not text.",
    "An id that differs from the id of a matter in the store only in upper and lower case is "
    "answered 422 `invalid_command`, as an id that exists is: the two would share one export "
    "folder where the file system ignores case.",
    "A store written before 2026-12-01 can hold a matter under another id.",
    "It keeps the matter, and an export for a matter whose id is not one folder name stays "
    "refused.",
)
# The row of the runbook's troubleshooting table on a stored matter with such an id.
ROW = (
    '| An export is refused with "no export is written for matter X: the folder it would be '
    'written into is not a folder of the matter under the export root" |',
    "The store holds a matter whose id is not one folder name, such as `..` or an id with a "
    "slash.",
    "Until 2026-12-01 the API opened a matter under any text.",
    "The room and the scripts never named a matter so, so a request sent to the API by hand "
    "opened it.",
    "The store keeps the matter and its record, and it is read and worked on as before, but "
    "no export is written for it and so no package is prepared.",
    "Withdraw it and open the matter again under an id that is one folder name (section 7).",
    "Since that day a request to open a matter under such an id is answered 400 "
    "`pilot_error` with the rule in the message, and nothing is written. |",
)


def test_the_records_say_which_id_a_new_matter_may_have() -> None:
    guide = (DOCS / "API.md").read_text(encoding="utf-8")
    paragraphs = [" ".join(paragraph.split()) for paragraph in guide.split("\n\n")]
    assert paragraphs.count(" ".join(GUIDE)) == 1
    # It stands directly below the table of routes.
    table = paragraphs[paragraphs.index(" ".join(GUIDE)) - 1]
    assert table.startswith("| Method and path | Purpose |") and table.endswith(
        '`{"command", "expected_revision", "args", "effort_minutes"}` |'
    )
    # The words of the rule in the guide are the words of the service's message.
    said = "the letters A to Z and a to z, the digits, the hyphen, the underscore and the dot"
    assert said in " ".join(GUIDE) and said in MATTER_ID_RULE
    assert "1 to 64 characters" in " ".join(GUIDE) and "1 to 64 characters" in MATTER_ID_RULE

    runbook = (DOCS / "pilot" / "RUNBOOK.md").read_text(encoding="utf-8")
    rows = runbook.split("## 9. Recovery and troubleshooting", 1)[1].splitlines()
    assert rows.count(" ".join(ROW)) == 1
    # The sentence the row quotes is the one the service answers with.
    quoted = ROW[0].split('"')[1]
    source = " ".join(Path(service_module.__file__).read_text(encoding="utf-8").split())
    assert quoted.replace("matter X", "matter {ctx.matter_id}") in source.replace('" "', "")
    # Section 7 says the rule where it says what the export guard refuses
    # (tests/test_pilot_export_folders.py holds that paragraph in full).
    exports = runbook.split("## 7. Exports", 1)[1].split("\n## ", 1)[0]
    assert "Since 2026-12-01 no matter is opened under such an id." in exports
    assert MATTER_ID_RULE.split("; ")[1] in exports
