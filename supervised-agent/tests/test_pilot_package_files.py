"""A command writes nothing where a stored row it relies on cannot be read, and a file a
manifest lists is one plain file name inside the manifest's own folder.

Two decisions of the owner of 2026-12-01. Until then a command was committed before its
answer was read: `accept_delivery` on a matter whose stored delivery manifest could not be
read closed the matter and recorded the acceptance, and then answered 422. And `pilot
verify` joined the names a stored manifest lists to the manifest's folder as they were
stored, and it and the package route followed a link inside a package folder to a file
outside it.

An export writes files, and no rollback takes a file back. Until 2026-12-08
`export_internal_review` on a matter whose latest revision request could not be read wrote
the files of a draft and was then answered the error, with no manifest and no event for
them. The two exports now read their answer before they write a file.

Until 2026-12-08 a view of the matter went by the delivery alone. For a package whose
manifest lists such a name, or whose page is such a link, the requester read "Ready for
you" and "Accept delivery." while the route and `accept_delivery` refused. Every view now
asks the package as they do. Everything here is synthetic.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from src.pilot import cli
from src.pilot.api import PilotApi
from src.pilot.service import PACKAGE_PAGE, PilotService, UnreadableRowError
from src.pilot.store import PilotStore
from tests.pilot_support import (
    APPROVER_GC,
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
MATTER = "PM-SPECIALIST-002"
FOLDER = f"{MATTER}/v3/delivery"
VIEW, PACKAGE = f"/pilot/api/matters/{MATTER}", f"/pilot/api/matters/{MATTER}/package"
ACCEPTANCE = "Package received and understood by the account team."
REASON = "Customer paused the deal; closing without delivery."
SECTION = {"anchor_kind": "deliverable_section", "anchor_id": "accepted_exceptions"}
SECRET = "<html>NOT-THIS-MATTERS-PACKAGE</html>"
CANNOT = f"a manifest of matter {MATTER} cannot be read from the store: "
IN_THE_FILES = "1 problem(s) in the stored manifest, the first in the field files "
NOT_A_PLAIN_NAME = CANNOT + IN_THE_FILES + "(not_a_plain_file_name_in_the_folder_of_the_manifest)"
A_LINK_OUT = CANNOT + IN_THE_FILES + "(a_link_that_leads_out_of_the_folder_of_the_manifest)"
FILES_MATCH = f"{MATTER}: package files match the stored manifest"
RESTORES = f"{MATTER}: rejecting every tracked change restores the customer draft"
# The detail of that check for the package of the second script, as the dated rehearsal has it.
TRACKED = "12 tracked changes"


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The second script up to its package, built once and copied for every case."""

    root = tmp_path_factory.mktemp("package-files-base")
    service = make_service(root)
    assert run_until(service, "specialist-revision", "B44") == MATTER
    assert state(service, MATTER) == "ready_for_delivery"
    return root


def _copy(base: Path, tmp_path: Path) -> tuple[PilotApi, PilotService]:
    target = tmp_path / "copy"
    shutil.copytree(base, target, symlinks=True)
    service = PilotService(PilotStore(target / "pilot.sqlite3"), export_root=target / "exports")
    return PilotApi(service), service


def _get(api: PilotApi, actor: str, path: str) -> tuple[int, Any]:
    status, answer, _ = api.handle("GET", path, {"X-Pilot-Actor": actor})
    return status, answer


def _post(api: PilotApi, actor: str, command: str, **args: Any) -> tuple[int, Any]:
    body = {"command": command, "expected_revision": revision(api.service, MATTER), "args": args}
    status, answer, _ = api.handle("POST", f"{VIEW}/commands", {"X-Pilot-Actor": actor}, body)
    return status, answer


def _everything(service: PilotService, tmp_path: Path) -> tuple[list[str], list[str]]:
    """The store as SQL text, and every file, folder and link under the test's folder."""

    with service.store.reading() as connection:
        stored = list(connection.iterdump())
    tree = sorted(
        f"{path.relative_to(tmp_path)} {'link' if path.is_symlink() else path.stat().st_size}"
        for path in tmp_path.rglob("*")
    )
    return stored, tree


def _manifest(service: PilotService, kind: str = "delivery_package") -> tuple[int, dict[str, Any]]:
    with service.store.reading() as connection:
        [row] = connection.execute(
            "SELECT manifest_id, body FROM deliverable_manifests WHERE matter_id = ? AND kind = ?",
            (MATTER, kind),
        ).fetchall()
    return int(row["manifest_id"]), json.loads(row["body"])


def _store_body(service: PilotService, manifest_id: int, body: str) -> None:
    with service.store.transaction() as connection:
        connection.execute(
            "UPDATE deliverable_manifests SET body = ? WHERE manifest_id = ?", (body, manifest_id)
        )


def _checks(service: PilotService) -> dict[str, tuple[bool, str]]:
    """What `pilot verify` says of the files of the matter's package: its two checks."""

    checks = cli._verify(service, [scenario("specialist-revision")], [])
    found = {c["check"]: (c["passed"], c["detail"]) for c in checks}
    return {name: found[name] for name in (FILES_MATCH, RESTORES)}


def _refused(message: str) -> tuple[int, Any]:
    return 422, {"error": "invalid_command", "message": message}


def _no_view_offers_the_package(api: PilotApi, manifest_id: int, message: str) -> None:
    """Every view of the matter gives the answer of the route for a package it refuses.

    A reviewer's view still answers. It says that the package may not be opened, with the
    route's message as the reason, and lists the manifest as it is stored. The requester's
    view would hand that manifest on and tell the requester to accept, so it is answered
    the message, and the requester's list keeps the matter and carries the message in
    place of a label. Until 2026-12-08 every view said that the package may be opened,
    and the requester read "Ready for you" and "Accept delivery."
    """

    with api.service.store.reading() as connection:
        stored = json.loads(
            connection.execute(
                "SELECT body FROM deliverable_manifests WHERE manifest_id = ?", (manifest_id,)
            ).fetchone()["body"]
        )
    for actor in (OWNER, SPECIALIST, APPROVER_GC):
        status, view = _get(api, actor, VIEW)
        assert status == 200, (actor, view)
        assert view["package"] == {"may_open": False, "reason": message}, actor
        [listed] = [m for m in view["manifests"] if m["manifest_id"] == manifest_id]
        assert listed["files"] == stored["files"], actor
    assert _get(api, REQUESTER, VIEW) == _refused(message)
    status, matters = _get(api, REQUESTER, "/pilot/api/matters")
    [entry] = matters["matters"]
    assert (status, entry["matter_id"], entry["state"]) == (200, MATTER, state(api.service, MATTER))
    assert entry["requester_status_error"] == message
    assert "requester_status_label" not in entry
    # A reviewer's list shows the pilot state and reads no manifest.
    status, matters = _get(api, OWNER, "/pilot/api/matters")
    assert status == 200 and [m["matter_id"] for m in matters["matters"]] == [MATTER]


# -- a command writes nothing where a row it relies on cannot be read -----------------------

IN_THE_TEXT = "1 problem(s) in the stored manifest, the first in the text as a whole "
UNREADABLE = [
    pytest.param(lambda s: s[:300], IN_THE_TEXT + "(json_invalid)", id="cut"),
    pytest.param(lambda s: "", IN_THE_TEXT + "(json_invalid)", id="empty"),
    pytest.param(lambda s: json.dumps([json.loads(s)]), IN_THE_TEXT + "(dict_type)", id="a list"),
    pytest.param(
        lambda s: json.dumps({**json.loads(s), "folder": {"a": 1}}),
        "1 problem(s) in the stored manifest, the first in the field folder (string_type)",
        id="the folder retyped",
    ),
    pytest.param(
        lambda s: json.dumps({k: v for k, v in json.loads(s).items() if k != "files"}),
        "1 problem(s) in the stored manifest, the first in the field files (missing)",
        id="the files missing",
    ),
    pytest.param(
        lambda s: json.dumps({**json.loads(s), "folder": "../elsewhere"}),
        "1 problem(s) in the stored manifest, the first in the field folder "
        "(not_a_folder_of_the_matter_in_the_export_folder)",
        id="a folder outside the export root",
    ),
    pytest.param(
        lambda s: json.dumps({**json.loads(s), "folder": "PM-OTHER-009/v1/delivery"}),
        "1 problem(s) in the stored manifest, the first in the field folder "
        "(not_a_folder_of_the_matter_in_the_export_folder)",
        id="the folder of another matter",
    ),
]


@pytest.mark.parametrize(("damage", "problem"), UNREADABLE)
def test_an_acceptance_is_not_recorded_where_the_manifest_of_the_package_cannot_be_read(
    base: Path, tmp_path, damage: Callable[[str], str], problem: str
) -> None:
    # Until 2026-12-01 the acceptance was recorded and the matter closed, and the caller
    # was then answered 422, because the view of the closed matter could not be read.
    api, service = _copy(base, tmp_path)
    assert _get(api, REQUESTER, PACKAGE)[0] == 200
    manifest_id, body = _manifest(service)
    stored = json.dumps(body, sort_keys=True)
    _store_body(service, manifest_id, damage(stored))
    before = _everything(service, tmp_path)
    refused = _refused(CANNOT + problem)
    # The command is refused in the words the package route refuses in.
    assert _get(api, REQUESTER, PACKAGE) == refused
    assert _post(api, REQUESTER, "accept_delivery", note=ACCEPTANCE) == refused
    # Nothing was written: no acceptance, no event, no revision, and the matter is open.
    assert _everything(service, tmp_path) == before
    assert state(service, MATTER) == "ready_for_delivery"
    # With the manifest as the application wrote it, the acceptance is recorded.
    _store_body(service, manifest_id, stored)
    status, view = _post(api, REQUESTER, "accept_delivery", note=ACCEPTANCE)
    assert status == 200 and view["matter"]["state"] == "closed"


def _open_note(api: PilotApi) -> str:
    [note] = [
        c["comment_id"] for c in _get(api, OWNER, VIEW)[1]["comments"] if c["state"] == "open"
    ]
    return str(note)


COMMANDS: list[Any] = [
    pytest.param(REQUESTER, "withdraw", lambda api: {"note": REASON}, id="the requester withdraws"),
    pytest.param(OWNER, "withdraw", lambda api: {"note": REASON}, id="the owner withdraws"),
    pytest.param(
        REQUESTER,
        "accept_delivery",
        lambda api: {"note": ACCEPTANCE},
        id="the requester accepts the delivery",
    ),
    pytest.param(
        APPROVER_GC,
        "request_revision",
        lambda api: {
            "comment_ids": [_open_note(api)],
            "note": "The open note has to be answered before delivery.",
        },
        id="a reviewer asks for a revision",
    ),
    pytest.param(
        APPROVER_GC,
        "comment",
        lambda api: {"body": "A late note on this section of the package.", **SECTION},
        id="a reviewer writes a comment",
    ),
    pytest.param(OWNER, "export_internal_review", lambda api: {}, id="the owner exports a draft"),
]
# A row every view of the matter reads, and what the error calls it. The manifest is the
# one of the internal review draft, which no command reads for its own work but the two
# exports: the commands are stopped by their answer, the view.
ROWS = {
    "a manifest": (
        "deliverable_manifests",
        "kind = 'internal_review'",
        f"a manifest of matter {MATTER}",
    ),
    "a comment": ("comments", "comment_id LIKE 'c-%'", f"a comment on matter {MATTER}"),
}


@pytest.mark.parametrize("row", list(ROWS))
@pytest.mark.parametrize(("actor", "command", "arguments"), COMMANDS)
def test_no_command_is_written_where_the_view_it_answers_with_cannot_be_read(
    base: Path, tmp_path, actor: str, command: str, arguments: Callable[[PilotApi], Any], row: str
) -> None:
    # Every command answers with the matter as its actor sees it afterwards. That view is
    # read before the command is committed, so a stored row it cannot read stops the
    # command. Until 2026-12-01 the command was committed first: a withdrawal closed the
    # matter, and the caller was answered that a row cannot be read.
    api, service = _copy(base, tmp_path)
    args = arguments(api)
    table, where, what = ROWS[row]
    with service.store.transaction() as connection:
        rowid, stored = connection.execute(
            f"SELECT rowid, body FROM {table} WHERE matter_id = ? AND {where} ORDER BY rowid",
            (MATTER,),
        ).fetchone()
        connection.execute(f"UPDATE {table} SET body = ? WHERE rowid = ?", (stored[:40], rowid))
    before = _everything(service, tmp_path)
    status, answer = _post(api, actor, command, **args)
    assert (status, answer["error"]) == (422, "invalid_command"), answer
    assert answer["message"].startswith(f"{what} cannot be read from the store: "), answer
    assert _everything(service, tmp_path) == before
    assert state(service, MATTER) == "ready_for_delivery"
    # The row put back, the command is taken.
    with service.store.transaction() as connection:
        connection.execute(f"UPDATE {table} SET body = ? WHERE rowid = ?", (stored, rowid))
    status, view = _post(api, actor, command, **args)
    assert status == 200, view
    assert view["matter"]["revision"] == revision(service, MATTER)


def test_a_command_is_taken_where_its_actor_reads_no_row_that_cannot_be_read(
    base: Path, tmp_path
) -> None:
    # A finding is read by a reviewer's view and by no view of the requester. The
    # requester's withdrawal relies on no finding: it is written and answered. The owner's
    # is answered with the view of the owner, which cannot be read, and is not written.
    api, service = _copy(base, tmp_path)
    with service.store.transaction() as connection:
        rowid, stored = connection.execute(
            "SELECT rowid, body FROM findings WHERE matter_id = ? AND version = 3 LIMIT 1",
            (MATTER,),
        ).fetchone()
        connection.execute("UPDATE findings SET body = ? WHERE rowid = ?", (stored[:40], rowid))
    before = _everything(service, tmp_path)
    status, answer = _post(api, OWNER, "withdraw", note=REASON)
    assert (status, answer["error"]) == (422, "invalid_command")
    assert answer["message"].startswith(
        f"a finding of version 3 of matter {MATTER} cannot be read from the store: "
    )
    assert _everything(service, tmp_path) == before
    status, view = _post(api, REQUESTER, "withdraw", note=REASON)
    assert status == 200 and view["matter"]["state"] == "closed"
    assert view["requester_status"]["label"] == "Closed: withdrawn without delivery"


@pytest.fixture(scope="module")
def sent_back(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The second script up to its revision request, built once and copied for every case."""

    root = tmp_path_factory.mktemp("package-files-sent-back")
    service = make_service(root)
    assert run_until(service, "specialist-revision", "B28") == MATTER
    assert state(service, MATTER) == "revision_requested"
    return root


@pytest.fixture(scope="module")
def approved(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The second script up to its final approval, built once and copied for every case."""

    root = tmp_path_factory.mktemp("package-files-approved")
    service = make_service(root)
    assert run_until(service, "specialist-revision", "B43") == MATTER
    assert state(service, MATTER) == "approved"
    return root


def _files_of(service: PilotService, folder: str) -> list[str]:
    return sorted(path.name for path in (service.export_root / folder).iterdir())


@pytest.mark.parametrize("actor", [OWNER, SPECIALIST, APPROVER_GC])
def test_an_export_writes_no_file_where_the_view_it_answers_with_cannot_be_read(
    sent_back: Path, tmp_path, actor: str
) -> None:
    # The files of an export are written by the command, and no rollback takes a file
    # back. The latest revision request is a row that a reviewer's view of a matter in
    # `revision_requested` reads and the export does not read for its own work. Until
    # 2026-12-08 the export wrote the three files of a draft and was then answered that
    # the row cannot be read: the files stayed, with no manifest and no event for them.
    api, service = _copy(sent_back, tmp_path)
    with service.store.transaction() as connection:
        decision_id, stored = connection.execute(
            "SELECT decision_id, payload FROM decisions WHERE matter_id = ? AND kind = "
            "'revision_request' ORDER BY decision_id DESC LIMIT 1",
            (MATTER,),
        ).fetchone()
        connection.execute(
            "UPDATE decisions SET payload = '[]' WHERE decision_id = ?", (decision_id,)
        )
    before = _everything(service, tmp_path)
    assert _post(api, actor, "export_internal_review") == _refused(
        f"the latest revision request on matter {MATTER} cannot be read from the store: "
        "1 problem(s) in the stored revision request, the first in the text as a whole "
        "(dict_type)"
    )
    # Nothing was written: no manifest, no event, no revision, and no file or folder.
    assert _everything(service, tmp_path) == before
    # An export that is not allowed is refused as it was, before the view is read.
    status, answer = _post(api, REQUESTER, "export_internal_review")
    assert (status, answer["error"]) == (403, "permission_denied")
    status, answer = _post(api, OWNER, "prepare_delivery")
    assert (status, answer["error"]) == (409, "transition_blocked")
    # A store that met the defect holds the folder it left, which no manifest names.
    folder = f"{MATTER}/v2/internal-review-2"
    (service.export_root / folder).mkdir()
    (service.export_root / folder / "internal-review.md").write_text("left", encoding="utf-8")
    # The row put back, the export is taken. It is written into that folder, and its
    # files are the ones its manifest lists, with the hashes the manifest records.
    with service.store.transaction() as connection:
        connection.execute(
            "UPDATE decisions SET payload = ? WHERE decision_id = ?", (stored, decision_id)
        )
    status, view = _post(api, actor, "export_internal_review")
    assert status == 200, view
    manifest = view["manifests"][-1]
    assert manifest["folder"] == folder
    assert _files_of(service, folder) == [
        "draft-redline.docx",
        "internal-review.md",
        "manifest.json",
    ]
    for listed in manifest["files"]:
        written = (service.export_root / folder / listed["name"]).read_bytes()
        assert hashlib.sha256(written).hexdigest() == listed["sha256"], listed["name"]


@pytest.mark.parametrize(
    ("command", "folder", "files"),
    [
        pytest.param("prepare_delivery", f"{MATTER}/v3/delivery", 5, id="a package"),
        pytest.param("export_internal_review", f"{MATTER}/v3/internal-review", 3, id="a draft"),
    ],
)
def test_an_export_reads_its_answer_before_it_writes_a_file(
    approved: Path, tmp_path, monkeypatch: pytest.MonkeyPatch, command: str, folder: str, files: int
) -> None:
    # Both exports ask in one place, whatever the row is. No stored row is known that the
    # view of an approved matter reads and `prepare_delivery` does not read before it
    # writes, so here the view itself answers what it answers for a row it cannot read.
    api, service = _copy(approved, tmp_path)
    message = f"a row of matter {MATTER} cannot be read from the store: made up for this test"

    def unreadable(self: PilotService, connection: Any, actor_id: str, matter_id: str) -> Any:
        raise UnreadableRowError(message, matter_id)

    before = _everything(service, tmp_path)
    with monkeypatch.context() as patched:
        patched.setattr(PilotService, "_view", unreadable)
        assert _post(api, OWNER, command) == _refused(message)
    assert _everything(service, tmp_path) == before
    assert not (service.export_root / folder).exists()
    # With a view that can be read, the export is taken and writes its files.
    status, view = _post(api, OWNER, command)
    assert status == 200, view
    assert view["manifests"][-1]["folder"] == folder
    assert len(_files_of(service, folder)) == files


def test_the_answer_to_a_command_is_the_view_of_what_it_wrote(base: Path, tmp_path) -> None:
    # The view is read on the connection of the command, after its writes. It is the view
    # a request made afterwards gets, but for what depends on the time of the request.
    api, service = _copy(base, tmp_path)
    for actor, command, args in (
        (APPROVER_GC, "comment", {"body": "A late note on this section.", **SECTION}),
        (REQUESTER, "withdraw", {"note": REASON}),
    ):
        status, answered = _post(api, actor, command, **args)
        assert status == 200, answered
        status, read = _get(api, actor, VIEW)
        assert status == 200
        timed = {"snooze_limits", "timing", "also_open_by"}
        assert {k: v for k, v in answered.items() if k not in timed} == {
            k: v for k, v in read.items() if k not in timed
        }
    assert state(service, MATTER) == "closed"


# -- a file a manifest lists is one plain file name in the manifest's folder -----------------


def _moved_out(tmp_path: Path, service: PilotService, files: list[Any]) -> list[Any]:
    # The file itself is moved out of the folder and the manifest follows it, so the bytes
    # the manifest records are where the name leads. Until 2026-12-01 the check passed.
    target = tmp_path / "elsewhere"
    target.mkdir()
    shutil.move(service.export_root / FOLDER / files[0]["name"], target / "moved.md")
    return [{**files[0], "name": "../../../../elsewhere/moved.md"}, *files[1:]]


def _absolute(tmp_path: Path, service: PilotService, files: list[Any]) -> list[Any]:
    moved = _moved_out(tmp_path, service, files)
    return [{**moved[0], "name": str(tmp_path / "elsewhere" / "moved.md")}, *moved[1:]]


def _in_a_folder_below(tmp_path: Path, service: PilotService, files: list[Any]) -> list[Any]:
    folder = service.export_root / FOLDER
    (folder / "below").mkdir()
    shutil.move(folder / files[0]["name"], folder / "below" / "moved.md")
    return [{**files[0], "name": "below/moved.md"}, *files[1:]]


LISTED = [
    pytest.param(_moved_out, id="a relative path out of the folder"),
    pytest.param(_absolute, id="an absolute path"),
    pytest.param(_in_a_folder_below, id="a name with a separator"),
    pytest.param(lambda t, s, files: [{**files[0], "name": ".."}, *files[1:]], id="two dots"),
    pytest.param(lambda t, s, files: [{**files[0], "name": ""}, *files[1:]], id="an empty name"),
    pytest.param(lambda t, s, files: [{**files[0], "name": 7}, *files[1:]], id="a number"),
    pytest.param(lambda t, s, files: [f["name"] for f in files], id="texts for entries"),
    pytest.param(
        lambda t, s, files: [{"name": files[0]["name"]}, *files[1:]], id="an entry without a hash"
    ),
]


@pytest.mark.parametrize("list_it", LISTED)
def test_a_manifest_that_lists_what_is_no_plain_file_name_is_refused_and_no_file_is_opened(
    base: Path, tmp_path, list_it: Callable[[Path, PilotService, list[Any]], list[Any]]
) -> None:
    api, service = _copy(base, tmp_path)
    manifest_id, body = _manifest(service)
    assert [f["name"] for f in body["files"]][0] == "customer-package.md"
    assert _checks(service) == {FILES_MATCH: (True, FOLDER), RESTORES: (True, TRACKED)}
    body["files"] = list_it(tmp_path, service, body["files"])
    _store_body(service, manifest_id, json.dumps(body, sort_keys=True))
    before = _everything(service, tmp_path)

    refused = _refused(NOT_A_PLAIN_NAME)
    for actor in (REQUESTER, OWNER, APPROVER_GC):
        # The route serves nothing, in the words of a stored row that cannot be read.
        assert _get(api, actor, PACKAGE) == refused, actor
    # The message repeats nothing of the stored name.
    assert "elsewhere" not in NOT_A_PLAIN_NAME and "moved" not in NOT_A_PLAIN_NAME
    # The acceptance asks the package as the route does, and nothing is written.
    assert _post(api, REQUESTER, "accept_delivery", note=ACCEPTANCE) == refused
    assert _everything(service, tmp_path) == before
    # `verify` reports a failing check that names the matter and the manifest. It opens
    # no file by such a name and raises nothing; the reviewed document is still checked.
    assert _checks(service) == {
        FILES_MATCH: (
            False,
            f"manifest {manifest_id} ({FOLDER}) lists a name that is not one plain file name "
            "in its folder",
        ),
        RESTORES: (True, TRACKED),
    }
    # No view offers that package, and a view opens no file and writes nothing.
    _no_view_offers_the_package(api, manifest_id, NOT_A_PLAIN_NAME)
    assert _everything(service, tmp_path) == before
    # The service refuses the list for every reader that opens the files.
    with pytest.raises(UnreadableRowError) as stopped:
        service._listed_files(MATTER, body)
    assert str(stopped.value) == NOT_A_PLAIN_NAME and stopped.value.matter_id == MATTER


def _link(link: Path, target: Path) -> None:
    link.unlink()
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):  # a file system without links
        pytest.skip("this file system makes no symbolic links")


def test_the_route_and_the_acceptance_follow_no_link_out_of_the_folder(
    base: Path, tmp_path
) -> None:
    # The package page is replaced by a link to a file outside the folder of the manifest.
    # Until 2026-12-01 the route served that file as the package of the matter.
    api, service = _copy(base, tmp_path)
    manifest_id, _ = _manifest(service)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / PACKAGE_PAGE).write_text(SECRET, encoding="utf-8")
    _link(service.export_root / FOLDER / PACKAGE_PAGE, outside / PACKAGE_PAGE)
    before = _everything(service, tmp_path)

    refused = _refused(A_LINK_OUT)
    for actor in (REQUESTER, OWNER, APPROVER_GC):
        assert _get(api, actor, PACKAGE) == refused, actor
    assert SECRET not in json.dumps(refused)
    assert _post(api, REQUESTER, "accept_delivery", note=ACCEPTANCE) == refused
    assert _everything(service, tmp_path) == before
    assert _checks(service) == {
        FILES_MATCH: (
            False,
            f"manifest {manifest_id} ({FOLDER}) lists {PACKAGE_PAGE}: a link that leads out of "
            "its folder",
        ),
        RESTORES: (True, TRACKED),
    }
    # No view offers that package either, and none follows the link.
    _no_view_offers_the_package(api, manifest_id, A_LINK_OUT)
    assert _everything(service, tmp_path) == before


def _list_a_path(service: PilotService) -> int:
    """The manifest of the package now lists its first file by a path. Its number."""

    manifest_id, body = _manifest(service)
    body["files"] = [{**body["files"][0], "name": "../customer-package.md"}, *body["files"][1:]]
    _store_body(service, manifest_id, json.dumps(body, sort_keys=True))
    return manifest_id


def test_a_package_that_cannot_be_opened_is_offered_again_by_no_view_until_a_new_one_stands(
    base: Path, tmp_path
) -> None:
    # The manifest of the package that is offered lists a path. Nobody is offered that
    # package. A reviewer's view still answers, so a reviewer can reopen the review from
    # the room. That ends the delivery of the package, and from then on the manifest is a
    # stored record that no view asks to open: the requester's view answers again.
    api, service = _copy(base, tmp_path)
    manifest_id = _list_a_path(service)
    _no_view_offers_the_package(api, manifest_id, NOT_A_PLAIN_NAME)
    status, view = _post(api, APPROVER_GC, "reopen_review", reason="The package cannot be opened.")
    assert status == 200 and view["matter"]["state"] == "review"
    assert view["package"] == {
        "may_open": False,
        "reason": "The package prepared earlier is no longer approved: the review was reopened "
        "after it was prepared.",
    }
    status, told = _get(api, REQUESTER, VIEW)
    assert status == 200 and told["requester_status"]["label"] == "In review"
    assert told["package"] == view["package"] and told["delivery"] == []
    # A new approval and a new package follow. The new package has a folder and a manifest
    # of its own, it is the one that is offered, and the requester accepts it.
    status, view = _post(api, APPROVER_GC, "approve", note="Approved again, as reviewed before.")
    assert status == 200, view
    status, view = _post(api, OWNER, "prepare_delivery")
    assert status == 200 and view["package"] == {"may_open": True, "reason": None}
    assert view["manifests"][-1]["folder"] == f"{FOLDER}-2"
    status, told = _get(api, REQUESTER, VIEW)
    assert status == 200 and told["requester_status"]["label"] == "Ready for you"
    assert [m["folder"] for m in told["delivery"]] == [f"{FOLDER}-2"]
    assert _get(api, REQUESTER, PACKAGE)[0] == 200
    status, view = _post(api, REQUESTER, "accept_delivery", note=ACCEPTANCE)
    assert status == 200 and view["matter"]["state"] == "closed"
    # The earlier manifest is still stored as it was changed, for the record.
    earlier = [m for m in _get(api, OWNER, VIEW)[1]["manifests"] if m["manifest_id"] == manifest_id]
    assert earlier[0]["files"][0]["name"] == "../customer-package.md"


def test_the_package_of_an_accepted_delivery_is_asked_in_the_same_way(base: Path, tmp_path) -> None:
    # After the acceptance the package stays offered, and a closed matter takes no command.
    # A manifest that is changed then is answered as before the acceptance: by the route,
    # by every view and by the requester's list. `verify` still reports and does not stop,
    # and the matter owner's view, which it reads for the shared contract, answers.
    api, service = _copy(base, tmp_path)
    status, view = _post(api, REQUESTER, "accept_delivery", note=ACCEPTANCE)
    assert status == 200 and view["matter"]["state"] == "closed"
    assert view["package"] == {"may_open": True, "reason": None}
    assert view["requester_status"]["label"] == "Closed: delivered locally and accepted"
    manifest_id = _list_a_path(service)
    assert _get(api, REQUESTER, PACKAGE) == _refused(NOT_A_PLAIN_NAME)
    _no_view_offers_the_package(api, manifest_id, NOT_A_PLAIN_NAME)
    assert _checks(service)[FILES_MATCH] == (
        False,
        f"manifest {manifest_id} ({FOLDER}) lists a name that is not one plain file name in its "
        "folder",
    )


def test_verify_follows_no_link_out_of_the_folder_for_any_listed_file(base: Path, tmp_path) -> None:
    # The reviewed document is replaced by a link to a copy of itself outside the folder.
    # The bytes are the ones the manifest records, so until 2026-12-01 both checks passed
    # on a file that is not in the package.
    api, service = _copy(base, tmp_path)
    manifest_id, _ = _manifest(service)
    name = "reviewed-document.docx"
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    shutil.copy(service.export_root / FOLDER / name, outside / name)
    _link(service.export_root / FOLDER / name, outside / name)
    named = f"manifest {manifest_id} ({FOLDER})"
    assert _checks(service) == {
        FILES_MATCH: (False, f"{named} lists {name}: a link that leads out of its folder"),
        RESTORES: (False, f"{named}: {name} is not a file in its folder"),
    }
    # The route opens the page, which is a plain file in the folder, and serves it.
    assert _get(api, REQUESTER, PACKAGE)[0] == 200


def test_a_link_that_stays_in_the_folder_is_followed(base: Path, tmp_path) -> None:
    # Only a link out of the folder is refused. A page that is a link to a file beside it
    # is a file of the folder, and the bytes are compared as for every file.
    api, service = _copy(base, tmp_path)
    folder = service.export_root / FOLDER
    page = (folder / PACKAGE_PAGE).read_text(encoding="utf-8")
    shutil.copy(folder / PACKAGE_PAGE, folder / "page-beside-it.html")
    _link(folder / PACKAGE_PAGE, folder / "page-beside-it.html")
    assert _get(api, REQUESTER, PACKAGE) == (200, page)
    assert _checks(service) == {FILES_MATCH: (True, FOLDER), RESTORES: (True, TRACKED)}


def test_a_package_file_that_is_gone_fails_the_checks_in_words(base: Path, tmp_path) -> None:
    # Until 2026-12-01 `verify` stopped with the operating system's error where the
    # reviewed document was missing. Both checks fail and name the manifest.
    api, service = _copy(base, tmp_path)
    manifest_id, _ = _manifest(service)
    (service.export_root / FOLDER / "reviewed-document.docx").unlink()
    assert _checks(service) == {
        FILES_MATCH: (False, FOLDER),
        RESTORES: (
            False,
            f"manifest {manifest_id} ({FOLDER}): reviewed-document.docx is not a file in its "
            "folder",
        ),
    }
    # The page is there, so the route serves it. A page that is gone is answered 404.
    assert _get(api, REQUESTER, PACKAGE)[0] == 200
    (service.export_root / FOLDER / PACKAGE_PAGE).unlink()
    assert _get(api, REQUESTER, PACKAGE) == (
        404,
        {
            "error": "not_found",
            "message": "the package file of this delivery is missing from the export folder: "
            f"{FOLDER}/{PACKAGE_PAGE}",
        },
    )


# -- the records -------------------------------------------------------------------------

# The paragraph of the API guide, above the table of answers. The tests above run each
# sentence.
GUIDE = (
    "A command writes nothing where a stored row it relies on cannot be read.",
    "The answer to a command is the matter as its actor sees it afterwards, and the service "
    "reads that view before the command is committed.",
    "A row the view cannot read stops the command with the 422 `invalid_command` of that row, "
    "and no event, decision or revision is written and no state changes.",
    "Until 2026-12-01 the command was committed first and the caller was then answered the "
    "error: an acceptance or a withdrawal closed the matter all the same.",
    "`prepare_delivery` and `export_internal_review` write files, which a command that is "
    "stopped does not take back, so they read that view once before they write a file, and no "
    "file is written either.",
    "Until 2026-12-08 `export_internal_review` on a matter in `revision_requested` whose latest "
    "revision request could not be read wrote the files of a draft before it was answered the "
    "error.",
    "A row that the view of the actor does not read, such as a finding for a requester, stops no "
    "command of that actor.",
    "`accept_delivery` also asks the package as the package route does, before it records the "
    "acceptance.",
    "The route and that command read the files the manifest of the package lists: each has to be "
    "listed by one plain file name with its hash, and the package page must not be a link that "
    "leads out of the folder of the manifest.",
    'Otherwise both answer 422 `invalid_command`, "a manifest of matter X cannot be read from '
    'the store" with the problem in the field `files`, the route serves nothing and the '
    "acceptance is not recorded.",
    "Since 2026-12-08 no view offers such a package either.",
    "A reviewer's view of the matter still answers: its `package` is "
    '`{"may_open": false, "reason": "<that message>"}`, and its `manifests` lists the manifest '
    "as it is stored.",
    "The requester's view is answered the same 422, and the requester's list keeps the matter "
    "and carries the message as `requester_status_error`.",
    'Until that day every view said `"may_open": true` for such a package, and the requester '
    'of a matter in `ready_for_delivery` read "Ready for you" and "Accept delivery."',
    "A view opens no file.",
)
# The paragraph of the runbook's section 7 on the files a manifest lists.
LISTED_FILES = (
    "A file a manifest lists has to be one plain file name in the folder of that manifest.",
    "The package route, `accept_delivery` and the rehearsal's check read the list so, and none "
    "of them follows a link out of that folder.",
    "A manifest that lists anything else, such as a path or `..`, and a package page that is "
    "such a link are answered by the route and by `accept_delivery` as a manifest that cannot be "
    "read, with the problem in the field `files`: the route serves nothing and the acceptance is "
    "not recorded.",
    "Since 2026-12-08 no view offers such a package either: a reviewer's view of the matter "
    "shows the message of the route where the link was, and the requester's view is answered "
    "that message, so the requester is not told to accept a delivery that would be refused.",
    'The check "package files match the stored manifest" does not stop.',
    "It fails for such a manifest and names it by its number and its folder, and it fails in the "
    "same way for a link in place of any file the manifest lists.",
    "A package file that is gone fails the check as well.",
    "Until 2026-12-01 the check joined each listed name to the folder as it was stored, and it "
    "and the route followed a link (section 9).",
)
# The two rows of the runbook's troubleshooting table.
ROW_ON_THE_FILES = (
    "| The package route, `accept_delivery` or the requester's view of a matter answers "
    '"a manifest of matter X cannot be read from the store" with the problem "in the field files '
    '(not_a_plain_file_name_in_the_folder_of_the_manifest)" or "in the field files '
    '(a_link_that_leads_out_of_the_folder_of_the_manifest)", or a reviewer reads that message '
    "where the link to the package was | The stored manifest of the package "
    "lists a file by something that is not one plain file name in its folder, such as a path, "
    "`..` or an entry without a name and a hash, or the package page in that folder is a link to "
    "a file outside it.",
    "The application writes plain files and lists them by their names, so the store or the "
    "export folder was changed by hand.",
    "The route serves nothing and the acceptance is not recorded.",
    "Since 2026-12-08 no view offers that package.",
    "A reviewer's view of the matter still answers and shows the message in place of the link.",
    "The requester's view is answered the message, and the requester's matter list keeps the "
    'matter and shows "Cannot be read" for it.',
    "Until that day the requester of a matter that was `ready_for_delivery` read "
    '"Ready for you" and "Accept delivery." for such a package.',
    "Once the delivery of that package has ended, for example after a reviewer ran "
    "`reopen_review`, the requester's view answers again, and a new final approval and "
    "`prepare_delivery` write a new package into a folder of its own.",
    "A view opens no file.",
    'The rehearsal\'s check "package files match the stored manifest" fails for that manifest '
    "and names it, for a link in place of any file it lists as well, and it opens no file "
    "outside the folder.",
    "Preserve the store file and the export folder and inform the pilot lead. |",
)
ROW_ON_A_COMMAND = (
    '| A command answers that a stored row "cannot be read from the store" | Nothing was '
    "written.",
    "The answer to a command is the matter as its actor sees it afterwards, and since 2026-12-01 "
    "the service reads that view before it commits the command.",
    "A stored row the view cannot read stops the command: no event, decision or revision is "
    "recorded and the state of the matter is as it was.",
    "Until that day the command was recorded first, so an acceptance or a withdrawal closed the "
    "matter although the caller read the error.",
    "No file was written either: `prepare_delivery` and `export_internal_review` read that view "
    "before they write one.",
    "Until 2026-12-08 `export_internal_review` on a matter in `revision_requested` whose latest "
    "revision request could not be read left the three files of a draft in a folder of their "
    "own, with no manifest in the store and no event for them.",
    "Such a folder can stay: the next draft exported for that version is written into it.",
    "The rows of this table on a version, a comment, a manifest and an actor record say what "
    "each message means.",
    "A command of an actor whose view does not read the row is still taken: a requester can "
    "withdraw a matter one of whose findings cannot be read.",
    "Preserve the store file and inform the pilot lead. |",
)


def test_the_records_say_what_a_command_writes_and_which_files_a_manifest_lists() -> None:
    guide = (DOCS / "API.md").read_text(encoding="utf-8")
    paragraphs = [" ".join(paragraph.split()) for paragraph in guide.split("\n\n")]
    assert paragraphs.count(" ".join(GUIDE)) == 1
    # It stands directly above the table of answers to a refused request or command.
    after = paragraphs[paragraphs.index(" ".join(GUIDE)) + 1]
    assert after == "Answers to a refused request or command:"

    runbook = (DOCS / "pilot" / "RUNBOOK.md").read_text(encoding="utf-8")
    exports = runbook.split("## 7. Exports", 1)[1].split("\n## ", 1)[0].split("\n\n")
    assert exports.count(" ".join(LISTED_FILES)) == 1
    # It follows the paragraph on the folder a manifest names.
    before = exports[exports.index(" ".join(LISTED_FILES)) - 1]
    assert before.startswith("The folder a manifest names has to be a folder of its matter ")
    rows = runbook.split("## 9. Recovery and troubleshooting", 1)[1].splitlines()
    assert rows.count(" ".join(ROW_ON_THE_FILES)) == 1
    assert rows.count(" ".join(ROW_ON_A_COMMAND)) == 1
    # The row on the files stands below the row on the folder, and the two problems it
    # quotes are the ones the service gives.
    above = rows[rows.index(" ".join(ROW_ON_THE_FILES)) - 1]
    assert above.startswith(
        '| A matter view or the package route answers "a manifest of matter X cannot be read '
    )
    quoted = ROW_ON_THE_FILES[0].split('"')
    assert quoted[1].replace("matter X", f"matter {MATTER}") + ": " == CANNOT
    assert NOT_A_PLAIN_NAME.endswith(quoted[3]) and A_LINK_OUT.endswith(quoted[5])
    assert ROW_ON_A_COMMAND[0].split('"')[1] in CANNOT
