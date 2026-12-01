"""A folder that a stored manifest names is never written again.

The first package of a version is written into ``<matter>/v<n>/delivery``, as it always
was. Until 2026-11-30 a second package for the same version (after a revision request
without a new version, a new final approval and a new ``prepare_delivery``) wrote its files
into that folder too, in place of the first, and the first manifest stayed in the store with
the hashes of files that were gone. The owner decided on 2026-11-25 that a later package
gets a folder of its own beside the first (``delivery-2``, ``delivery-3``), that its
manifest names that folder, and that the room and the package route open the package that
stands from the folder its manifest names. The same holds for internal review exports.

The folder a stored manifest names is joined to the export root in one place, which refuses
a folder that is not one of the matter's own under the export root. Everything here is
synthetic.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from src.pilot import cli
from src.pilot.api import PilotApi
from src.pilot.fixtures import build_synthetic_msa
from src.pilot.models import PilotIntake
from src.pilot.scenario_runner import ScenarioRunner, load_scenario, scenario_paths
from src.pilot.service import InvalidCommandError, PilotService, UnreadableRowError
from tests.pilot_support import (
    APPROVER_LEAD,
    OWNER,
    REQUESTER,
    change_id,
    make_service,
    opening_as_until_2026_12_01,
    revision,
    run_until,
    scenario,
    state,
)

MATTER = "PM-ROUTINE-001"
APPROVAL = "Both deviations are settled and evidenced; approved for return to the customer."
ACCEPTANCE = "Package received and understood by the account team."
SECTION = {"anchor_kind": "deliverable_section", "anchor_id": "accepted_exceptions"}
PACKAGE_FILES = [
    "customer-package.html",
    "customer-package.md",
    "issue-list.json",
    "manifest.json",
    "reviewed-document.docx",
]
DATED_REHEARSAL = Path(__file__).resolve().parents[1] / "examples/pilot/rehearsal-2026-10-06"
NOT_A_FOLDER_OF_THE_MATTER = (
    f"a manifest of matter {MATTER} cannot be read from the store: 1 problem(s) in the stored "
    "manifest, the first in the field folder (not_a_folder_of_the_matter_in_the_export_folder)"
)


def _post(api: PilotApi, actor: str, matter: str, command: str, **args: Any) -> tuple[int, Any]:
    status, answer, _ = api.handle(
        "POST",
        f"/pilot/api/matters/{matter}/commands",
        {"X-Pilot-Actor": actor},
        {"command": command, "expected_revision": revision(api.service, matter), "args": args},
    )
    return status, answer


def _do(api: PilotApi, actor: str, matter: str, command: str, **args: Any) -> dict[str, Any]:
    status, answer = _post(api, actor, matter, command, **args)
    assert status == 200, (actor, command, answer)
    view: dict[str, Any] = answer
    return view


def _get(api: PilotApi, actor: str, path: str) -> tuple[int, Any]:
    status, payload, _ = api.handle("GET", path, {"X-Pilot-Actor": actor})
    return status, payload


def _manifests(service: PilotService, matter: str, kind: str) -> list[dict[str, Any]]:
    """The stored manifests of one kind, oldest first, as the store holds them."""

    with service.store.reading() as connection:
        rows = connection.execute(
            "SELECT body FROM deliverable_manifests WHERE matter_id = ? AND kind = ? "
            "ORDER BY manifest_id",
            (matter, kind),
        ).fetchall()
    return [json.loads(row["body"]) for row in rows]


def _files(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(folder.iterdir())}


def _tree(root: Path) -> list[str]:
    """Every file under ``root``, by its path from there."""

    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def _matches_its_own_folder(service: PilotService, manifest: dict[str, Any]) -> None:
    """Each file the manifest lists is in the folder it names, with the hash it records.

    The copy of the manifest in that folder is the stored manifest.
    """

    folder = service.export_root / manifest["folder"]
    for entry in manifest["files"]:
        payload = (folder / entry["name"]).read_bytes()
        assert hashlib.sha256(payload).hexdigest() == entry["sha256"], entry["name"]
        assert len(payload) == entry["bytes"], entry["name"]
    assert json.loads((folder / "manifest.json").read_text(encoding="utf-8")) == manifest
    assert sorted(path.name for path in folder.iterdir()) == sorted(
        [*(f["name"] for f in manifest["files"]), "manifest.json"]
    )


def _ready(tmp_path: Path) -> tuple[PilotApi, PilotService]:
    service = make_service(tmp_path)
    assert run_until(service, "routine", "A12") == MATTER
    assert state(service, MATTER) == "ready_for_delivery"
    return PilotApi(service), service


def _another_package(api: PilotApi, round_: int) -> None:
    """A revision request without a new version, a new final approval and a new package."""

    view = _do(
        api,
        APPROVER_LEAD,
        MATTER,
        "comment",
        body=f"A late note, round {round_}, written after the package was prepared.",
        **SECTION,
    )
    note = view["comments"][-1]["comment_id"]
    _do(
        api,
        APPROVER_LEAD,
        MATTER,
        "request_revision",
        comment_ids=[note],
        note="The late note has to be answered before delivery.",
    )
    _do(api, OWNER, MATTER, "respond_comment", comment_id=note, body="Answered; no change.")
    _do(api, OWNER, MATTER, "submit_revision", note="The late note is answered.")
    _do(api, APPROVER_LEAD, MATTER, "resume_review")
    _do(api, APPROVER_LEAD, MATTER, "approve", note=APPROVAL)
    _do(api, OWNER, MATTER, "prepare_delivery")
    assert state(api.service, MATTER) == "ready_for_delivery"


def _integrity(service: PilotService) -> list[tuple[bool, str]]:
    """What the pilot's integrity check says of each stored package of the matter.

    The check of ``verify`` that compares the files with the stored manifest: whether it
    passed, and the folder it names.
    """

    checks = cli._verify(service, [scenario("routine")], [])
    name = f"{MATTER}: package files match the stored manifest"
    return [(check["passed"], check["detail"]) for check in checks if check["check"] == name]


# -- delivery packages -------------------------------------------------------------------


def test_a_second_package_for_one_version_gets_a_folder_of_its_own(tmp_path) -> None:
    api, service = _ready(tmp_path)
    first_folder = service.export_root / MATTER / "v1" / "delivery"
    first_files = _files(first_folder)
    assert sorted(first_files) == PACKAGE_FILES
    [first] = _manifests(service, MATTER, "delivery_package")
    assert first["folder"] == f"{MATTER}/v1/delivery"

    _another_package(api, 2)
    stored = _manifests(service, MATTER, "delivery_package")
    assert [m["folder"] for m in stored] == [f"{MATTER}/v1/delivery", f"{MATTER}/v1/delivery-2"]
    assert [m["matter_version"] for m in stored] == [1, 1] and stored[0] == first
    second_folder = service.export_root / MATTER / "v1" / "delivery-2"
    # Both folders exist, and no other. The first is as it was written, byte for byte.
    assert sorted(p.name for p in (service.export_root / MATTER / "v1").iterdir()) == [
        "delivery",
        "delivery-2",
    ]
    assert _files(first_folder) == first_files
    second_files = _files(second_folder)
    assert sorted(second_files) == PACKAGE_FILES
    assert second_files["customer-package.html"] != first_files["customer-package.html"]
    # Each manifest's hashes match the files in its own folder.
    for manifest in stored:
        _matches_its_own_folder(service, manifest)
    # The integrity check compares each manifest with its own folder, and passes for both.
    assert _integrity(service) == [(True, stored[0]["folder"]), (True, stored[1]["folder"])]

    # While the second stands, the route serves it, from the folder its manifest names, to
    # the requester and to the reviewers. The requester's view lists that manifest alone.
    def served() -> None:
        for actor in (REQUESTER, OWNER, APPROVER_LEAD):
            status, page = _get(api, actor, f"/pilot/api/matters/{MATTER}/package")
            assert status == 200, (actor, page)
            assert page.encode("utf-8") == second_files["customer-package.html"], actor
        status, view = _get(api, REQUESTER, f"/pilot/api/matters/{MATTER}")
        assert status == 200 and view["package"] == {"may_open": True, "reason": None}
        assert [m["folder"] for m in view["delivery"]] == [stored[1]["folder"]]
        status, view = _get(api, OWNER, f"/pilot/api/matters/{MATTER}")
        assert [m["folder"] for m in view["manifests"]] == [m["folder"] for m in stored]

    served()
    # And after the requester accepted that delivery.
    _do(api, REQUESTER, MATTER, "accept_delivery", note=ACCEPTANCE)
    assert state(service, MATTER) == "closed"
    served()
    # The first package is still on disk and unchanged, and so is the second.
    assert _files(first_folder) == first_files and _files(second_folder) == second_files
    assert _integrity(service) == [(True, stored[0]["folder"]), (True, stored[1]["folder"])]


def test_a_third_package_follows_the_numbering(tmp_path) -> None:
    api, service = _ready(tmp_path)
    _another_package(api, 2)
    kept = {
        name: _files(service.export_root / MATTER / "v1" / name)
        for name in ("delivery", "delivery-2")
    }
    _another_package(api, 3)
    stored = _manifests(service, MATTER, "delivery_package")
    assert [m["folder"] for m in stored] == [
        f"{MATTER}/v1/delivery",
        f"{MATTER}/v1/delivery-2",
        f"{MATTER}/v1/delivery-3",
    ]
    for manifest in stored:
        _matches_its_own_folder(service, manifest)
    for name, files in kept.items():
        assert _files(service.export_root / MATTER / "v1" / name) == files, name
    assert _integrity(service) == [(True, m["folder"]) for m in stored]
    third = service.export_root / MATTER / "v1" / "delivery-3" / "customer-package.html"
    status, page = _get(api, REQUESTER, f"/pilot/api/matters/{MATTER}/package")
    assert status == 200 and page == third.read_text(encoding="utf-8")


def test_a_package_for_a_new_version_starts_with_the_plain_folder_again(tmp_path) -> None:
    # The number counts the packages of one version. A new version has had none.
    api, service = _ready(tmp_path)
    _another_package(api, 2)
    _do(
        api,
        REQUESTER,
        MATTER,
        "amend_matter",
        reason="Customer moved the signature date.",
        facts={"signature_target_date": "2026-12-15"},
    )
    _do(api, OWNER, MATTER, "resume_review")
    _do(api, APPROVER_LEAD, MATTER, "approve", note=APPROVAL)
    _do(api, OWNER, MATTER, "prepare_delivery")
    stored = _manifests(service, MATTER, "delivery_package")
    assert [m["folder"] for m in stored] == [
        f"{MATTER}/v1/delivery",
        f"{MATTER}/v1/delivery-2",
        f"{MATTER}/v2/delivery",
    ]
    for manifest in stored:
        _matches_its_own_folder(service, manifest)


def test_one_export_per_version_writes_exactly_the_folders_it_wrote_before(tmp_path) -> None:
    # The three scripts export each version at most once per kind. Their export tree is the
    # one the dated rehearsal holds: the same folders and the same file names.
    service = make_service(tmp_path)
    for script in map(load_scenario, scenario_paths()):
        runner = ScenarioRunner(service)
        for step in script["steps"]:
            if not step.get("restart"):
                assert runner.run_step(script, step)["passed"], step.get("id")
    assert _tree(service.export_root) == _tree(DATED_REHEARSAL / "exports")
    assert _tree(service.export_root) == [
        *(f"{MATTER}/v1/delivery/{name}" for name in PACKAGE_FILES),
        "PM-SPECIALIST-002/v2/internal-review/draft-redline.docx",
        "PM-SPECIALIST-002/v2/internal-review/internal-review.md",
        "PM-SPECIALIST-002/v2/internal-review/manifest.json",
        *(f"PM-SPECIALIST-002/v3/delivery/{name}" for name in PACKAGE_FILES),
    ]
    # Each stored manifest names the folder the dated manifest of that export names.
    with service.store.reading() as connection:
        named = [
            json.loads(row["body"])["folder"]
            for row in connection.execute("SELECT body FROM deliverable_manifests")
        ]
    dated = [
        json.loads(path.read_text(encoding="utf-8"))["folder"]
        for path in sorted((DATED_REHEARSAL / "exports").rglob("manifest.json"))
    ]
    assert sorted(named) == dated


# -- a store written before, and a store that was edited ---------------------------------


def _name_the_folder(service: PilotService, manifest_number: int, folder: str) -> None:
    """Write ``folder`` into a stored delivery manifest of the matter, as an edit would."""

    with service.store.transaction() as connection:
        rows = connection.execute(
            "SELECT manifest_id, body FROM deliverable_manifests WHERE matter_id = ? AND "
            "kind = 'delivery_package' ORDER BY manifest_id",
            (MATTER,),
        ).fetchall()
        row = rows[manifest_number - 1]
        body = {**json.loads(row["body"]), "folder": folder}
        connection.execute(
            "UPDATE deliverable_manifests SET body = ? WHERE manifest_id = ?",
            (json.dumps(body, sort_keys=True), row["manifest_id"]),
        )


def test_two_manifests_of_an_older_store_that_name_one_folder_are_both_left_alone(
    tmp_path,
) -> None:
    # A store written before 2026-11-30: the second package of the version was written into
    # the folder of the first, in place of its files, and both manifests name that folder.
    # The next package gets the next number, and the folder both manifests name is not
    # written again.
    api, service = _ready(tmp_path)
    _another_package(api, 2)
    first, second = (
        service.export_root / MATTER / "v1" / name for name in ("delivery", "delivery-2")
    )
    for path in second.iterdir():
        shutil.copy(path, first / path.name)
    shutil.rmtree(second)
    _name_the_folder(service, 2, f"{MATTER}/v1/delivery")
    as_stored = _manifests(service, MATTER, "delivery_package")[1]
    (first / "manifest.json").write_text(json.dumps(as_stored, indent=2) + "\n", encoding="utf-8")
    shared = _files(first)

    _another_package(api, 3)
    stored = _manifests(service, MATTER, "delivery_package")
    assert [m["folder"] for m in stored] == [
        f"{MATTER}/v1/delivery",
        f"{MATTER}/v1/delivery",
        f"{MATTER}/v1/delivery-3",
    ]
    assert _files(first) == shared and not second.exists()
    _matches_its_own_folder(service, stored[1])
    _matches_its_own_folder(service, stored[2])
    # The integrity check says which manifest lost its files under the earlier rule: the
    # first, whose folder holds the files of the second.
    assert _integrity(service) == [
        (False, f"{MATTER}/v1/delivery"),
        (True, f"{MATTER}/v1/delivery"),
        (True, f"{MATTER}/v1/delivery-3"),
    ]
    # The package that stands is the third, and the route serves it.
    status, page = _get(api, REQUESTER, f"/pilot/api/matters/{MATTER}/package")
    third = service.export_root / MATTER / "v1" / "delivery-3" / "customer-package.html"
    assert status == 200 and page == third.read_text(encoding="utf-8")


def test_a_folder_that_a_stored_manifest_names_is_passed_over(tmp_path) -> None:
    # The number is one more than the stored packages of the version. Where a stored
    # manifest already names the folder of that number, the next free one is taken.
    api, service = _ready(tmp_path)
    (service.export_root / MATTER / "v1" / "delivery").rename(
        service.export_root / MATTER / "v1" / "delivery-2"
    )
    _name_the_folder(service, 1, f"{MATTER}/v1/delivery-2")
    kept = _files(service.export_root / MATTER / "v1" / "delivery-2")
    _another_package(api, 2)
    stored = _manifests(service, MATTER, "delivery_package")
    assert [m["folder"] for m in stored] == [f"{MATTER}/v1/delivery-2", f"{MATTER}/v1/delivery-3"]
    assert _files(service.export_root / MATTER / "v1" / "delivery-2") == kept
    _matches_its_own_folder(service, stored[1])


def test_a_manifest_that_cannot_be_read_stops_a_new_package_before_anything_is_written(
    tmp_path,
) -> None:
    # Which folders the stored manifests name is not known, so nothing is written. Until
    # 2026-11-30 the package was written and the matter moved on before the view stopped.
    api, service = _ready(tmp_path)
    view = _do(
        api, APPROVER_LEAD, MATTER, "comment", body="A late note on this section.", **SECTION
    )
    note = view["comments"][-1]["comment_id"]
    _do(
        api,
        APPROVER_LEAD,
        MATTER,
        "request_revision",
        comment_ids=[note],
        note="The late note has to be answered first.",
    )
    _do(api, OWNER, MATTER, "respond_comment", comment_id=note, body="Answered; no change.")
    _do(api, OWNER, MATTER, "submit_revision", note="The late note is answered.")
    _do(api, APPROVER_LEAD, MATTER, "resume_review")
    _do(api, APPROVER_LEAD, MATTER, "approve", note=APPROVAL)
    with service.store.transaction() as connection:
        connection.execute(
            "UPDATE deliverable_manifests SET body = substr(body, 1, 20) WHERE matter_id = ?",
            (MATTER,),
        )
    before = _tree(service.export_root)
    for command in ("prepare_delivery", "export_internal_review"):
        status, answer = _post(api, OWNER, MATTER, command)
        assert (status, answer["error"]) == (422, "invalid_command"), command
        assert answer["message"] == (
            f"a manifest of matter {MATTER} cannot be read from the store: 1 problem(s) in the "
            "stored manifest, the first in the text as a whole (json_invalid)"
        )
    assert _tree(service.export_root) == before and state(service, MATTER) == "approved"
    assert len(_manifests_raw(service)) == 1


def _manifests_raw(service: PilotService) -> list[str]:
    with service.store.reading() as connection:
        return [row["body"] for row in connection.execute("SELECT body FROM deliverable_manifests")]


# -- a folder outside the matter's own, under the export root or not -----------------------

SECRET = "<html>NOT-THIS-MATTERS-PACKAGE</html>"


def _elsewhere(tmp_path: Path, service: PilotService) -> str:
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "customer-package.html").write_text(SECRET, encoding="utf-8")
    return os.path.relpath(target, service.export_root)


def _absolute(tmp_path: Path, service: PilotService) -> str:
    _elsewhere(tmp_path, service)
    return str(tmp_path / "elsewhere")


def _another_matter(tmp_path: Path, service: PilotService) -> str:
    # Inside the export root, and the folder of another matter.
    target = service.export_root / "PM-OTHER-009" / "v1" / "delivery"
    target.mkdir(parents=True)
    (target / "customer-package.html").write_text(SECRET, encoding="utf-8")
    return "PM-OTHER-009/v1/delivery"


def _the_export_root(tmp_path: Path, service: PilotService) -> str:
    (service.export_root / "customer-package.html").write_text(SECRET, encoding="utf-8")
    return ""


def _the_matters_folder_itself(tmp_path: Path, service: PilotService) -> str:
    (service.export_root / MATTER / "customer-package.html").write_text(SECRET, encoding="utf-8")
    return f"{MATTER}/v1/.."


def _a_link_out_of_the_matters_folder(tmp_path: Path, service: PilotService) -> str:
    _elsewhere(tmp_path, service)
    link = service.export_root / MATTER / "v1" / "linked"
    try:
        link.symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    except (OSError, NotImplementedError):  # a file system without links
        pytest.skip("this file system makes no symbolic links")
    return f"{MATTER}/v1/linked"


def _no_path_at_all(tmp_path: Path, service: PilotService) -> str:
    return f"{MATTER}/v1/deli\x00very"


OUTSIDE = [
    pytest.param(_elsewhere, id="a relative path out of the export root"),
    pytest.param(_absolute, id="an absolute path"),
    pytest.param(_another_matter, id="the folder of another matter"),
    pytest.param(_the_export_root, id="the export root itself"),
    pytest.param(_the_matters_folder_itself, id="the matter's folder itself"),
    pytest.param(_a_link_out_of_the_matters_folder, id="a link that leaves the matter's folder"),
    pytest.param(_no_path_at_all, id="text that is no path"),
]


@pytest.mark.parametrize("point_it", OUTSIDE)
def test_a_manifest_whose_folder_is_not_the_matters_own_is_refused_and_serves_no_file(
    tmp_path, point_it: Callable[[Path, PilotService], str]
) -> None:
    api, service = _ready(tmp_path)
    package, view = f"/pilot/api/matters/{MATTER}/package", f"/pilot/api/matters/{MATTER}"
    for actor in (REQUESTER, OWNER):
        assert _get(api, actor, package)[0] == 200 and _get(api, actor, view)[0] == 200
    named = point_it(tmp_path, service)
    _name_the_folder(service, 1, named)
    with service.store.reading() as connection:
        stored = list(connection.iterdump())
    files = _tree(tmp_path)

    refused = (422, {"error": "invalid_command", "message": NOT_A_FOLDER_OF_THE_MATTER})
    for actor in (REQUESTER, OWNER):
        # The package route serves no file, and says which stored row is at fault.
        assert _get(api, actor, package) == refused, actor
        # Every view of the matter reads every manifest of it, and stops in the same words.
        assert _get(api, actor, view) == refused, actor
    # Nothing of the stored text or of the file it points to is in the answer.
    assert SECRET not in json.dumps(refused) and "elsewhere" not in json.dumps(refused)
    # The requester's list keeps the matter and gives the error in its entry.
    status, listed = _get(api, REQUESTER, "/pilot/api/matters")
    [entry] = listed["matters"]
    assert status == 200 and entry["requester_status_error"] == NOT_A_FOLDER_OF_THE_MATTER
    assert "requester_status_label" not in entry
    # The integrity check stops with the same error and opens no file either.
    with pytest.raises(UnreadableRowError) as stopped:
        cli._verify(service, [scenario("routine")], [])
    assert str(stopped.value) == NOT_A_FOLDER_OF_THE_MATTER
    # No export is written beside such a manifest: which folders are taken is not known.
    assert _post(api, OWNER, MATTER, "export_internal_review") == refused
    # Nothing changed, in the store or on disk.
    with service.store.reading() as connection:
        assert list(connection.iterdump()) == stored
    assert _tree(tmp_path) == files


def test_a_matter_whose_id_is_no_folder_name_gets_no_export_outside_the_export_root(
    tmp_path,
) -> None:
    # The id of a matter is the first part of its export folder. An id that leads out of
    # the export root wrote its export beside the export root until 2026-11-30. The export
    # is refused and nothing is written. Until 2026-12-01 the API opened a matter under
    # such an id, and a store written before that day keeps it: the matter is opened here
    # as it was opened then (tests/test_pilot_matter_ids.py holds that it no longer is).
    service = make_service(tmp_path)
    api = PilotApi(service)
    with opening_as_until_2026_12_01():
        status, opened, _ = api.handle(
            "POST",
            "/pilot/api/matters",
            {"X-Pilot-Actor": REQUESTER},
            {"scenario_id": "routine", "matter_id": ".."},
        )
    assert status == 201 and opened["matter"]["matter_id"] == ".."
    _do(api, REQUESTER, "..", "submit_intake")
    _do(api, OWNER, "..", "complete_triage")
    _do(api, OWNER, "..", "assign", role="final_approver", assignee_id=APPROVER_LEAD)
    _do(api, OWNER, "..", "start_review")
    before = _tree(tmp_path)
    status, answer = _post(api, OWNER, "..", "export_internal_review")
    assert (status, answer) == (
        422,
        {
            "error": "invalid_command",
            "message": "no export is written for matter ..: the folder it would be written "
            "into is not a folder of the matter under the export root",
        },
    )
    assert _tree(tmp_path) == before and not (tmp_path / "v1").exists()
    assert _manifests(service, "..", "internal_review") == []


@pytest.mark.parametrize(
    "matter",
    ["PM-A/B", ".", "PM-A/../..", "PM-A/", "./PM-A", "PM-A/.", "PM-A//", "x/../PM-A"],
)
def test_a_matter_whose_id_is_no_single_folder_name_gets_no_export_at_all(
    tmp_path, matter: str
) -> None:
    # No route of the API reaches a matter with a slash in its id, so these are run on the
    # service. A manifest names its folder by the last three parts of the path. For an id
    # with a slash that is not where the files would be, so nothing is written. The last
    # five ids lead to the folder of matter PM-A. They are refused as text: the path each
    # resolves to is a folder directly under the export root. Each matter is opened as a
    # store written before 2026-12-01 holds it; since that day none is opened under such
    # an id.
    service = make_service(tmp_path)
    script = scenario("routine")
    with opening_as_until_2026_12_01():
        service.create_matter(
            REQUESTER,
            PilotIntake.model_validate(script["intake"]),
            script["document_name"],
            build_synthetic_msa(script["document_variant"]),
            matter_id=matter,
        )
    service.submit_intake(REQUESTER, matter, revision(service, matter))
    service.complete_triage(OWNER, matter, revision(service, matter))
    service.assign(
        OWNER, matter, revision(service, matter), role="final_approver", assignee_id=APPROVER_LEAD
    )
    service.start_review(OWNER, matter, revision(service, matter))
    before = _tree(tmp_path)
    with pytest.raises(InvalidCommandError) as refused:
        service.export_internal_review(OWNER, matter, revision(service, matter))
    assert str(refused.value) == (
        f"no export is written for matter {matter}: the folder it would be written into is "
        "not a folder of the matter under the export root"
    )
    assert _tree(tmp_path) == before
    assert _manifests(service, matter, "internal_review") == []
    assert service.view_matter(OWNER, matter)["manifests"] == []


# -- internal review exports -------------------------------------------------------------


def test_a_second_internal_review_export_of_one_version_gets_a_folder_of_its_own(
    tmp_path,
) -> None:
    service = make_service(tmp_path)
    api = PilotApi(service)
    assert run_until(service, "routine", "A06") == MATTER
    _do(api, OWNER, MATTER, "export_internal_review")
    first_folder = service.export_root / MATTER / "v1" / "internal-review"
    first_files = _files(first_folder)
    assert sorted(first_files) == ["draft-redline.docx", "internal-review.md", "manifest.json"]
    # A change is decided, so the second draft of the same version differs from the first.
    _do(
        api,
        OWNER,
        MATTER,
        "decide_change",
        change_id=change_id(service, MATTER, "payment-terms"),
        outcome="accepted",
        source_support_confirmed=True,
    )
    _do(api, OWNER, MATTER, "export_internal_review")
    _do(api, OWNER, MATTER, "export_internal_review")
    stored = _manifests(service, MATTER, "internal_review")
    assert [m["folder"] for m in stored] == [
        f"{MATTER}/v1/internal-review",
        f"{MATTER}/v1/internal-review-2",
        f"{MATTER}/v1/internal-review-3",
    ]
    assert _files(first_folder) == first_files
    for manifest in stored:
        _matches_its_own_folder(service, manifest)
    second = _files(service.export_root / MATTER / "v1" / "internal-review-2")
    assert second["draft-redline.docx"] != first_files["draft-redline.docx"]
    # The two kinds are numbered apart: the first package of the version has the plain folder.
    _do(
        api,
        OWNER,
        MATTER,
        "decide_change",
        change_id=change_id(service, MATTER, "audit-right"),
        outcome="accepted",
        source_support_confirmed=True,
    )
    _do(api, APPROVER_LEAD, MATTER, "approve", note=APPROVAL)
    _do(api, OWNER, MATTER, "prepare_delivery")
    [package] = _manifests(service, MATTER, "delivery_package")
    assert package["folder"] == f"{MATTER}/v1/delivery"
    for manifest in stored:
        _matches_its_own_folder(service, manifest)


# -- the records -------------------------------------------------------------------------

DOCS = Path(__file__).resolve().parents[1] / "docs"
# The two paragraphs of the runbook's section 7 on the folders. The tests above run each
# sentence.
FOLDERS = (
    "A folder that a stored manifest names is never written again.",
    "The first export of a kind for a version is written into the folder the table names.",
    "A later export of that kind for the same version gets a folder of its own beside it, "
    "numbered in the order of preparation: `delivery-2` for the second package of a version, "
    "then `delivery-3`, and `internal-review-2` for its second internal review export.",
    "The manifest of each export names its own folder, so every stored manifest keeps the "
    'files it lists, and the rehearsal\'s check "package files match the stored manifest" '
    "compares each manifest with the files in the folder it names.",
    "A matter that is exported once per version and kind writes the folders it always wrote.",
    "Until 2026-11-30 a later export wrote into the folder of the first, in place of its "
    "files, and the earlier manifest stayed in the store with the hashes of files that were "
    "gone.",
    "A store written before that day keeps such a manifest as it is: the check fails for it, "
    "and the next package of that version gets the next number.",
    "The owner decided the change on 2026-11-25 "
    "(`docs/adr/0013-approval-bound-to-the-reviewed-state.md` in the parent repository, note "
    "of 2026-11-30).",
)
OWN_FOLDER = (
    "The folder a manifest names has to be a folder of its matter under the export root.",
    "The application joins it to the export root in one place and follows `..`, an absolute "
    "path and a link before it opens anything.",
    "A stored manifest that names another folder, outside the export root or of another "
    "matter, cannot be read: the package route, every view of the matter and the rehearsal's "
    'check answer "a manifest of matter X cannot be read from the store" with the problem in '
    "the field `folder`, and no file is opened (section 9).",
    "`prepare_delivery` and `export_internal_review` read the stored manifests of the matter "
    "first, to know which folders are taken, and write nothing where one of them cannot be "
    "read.",
    "An export for a matter whose id is not one folder name, such as `..` or an id with a "
    "slash, is refused in the same place, and nothing is written.",
    # Since 2026-12-01; tests/test_pilot_matter_ids.py runs these four.
    "Since 2026-12-01 no matter is opened under such an id.",
    "The id of a new matter is one folder name of 1 to 64 characters, made of the letters A "
    "to Z and a to z, the digits, the hyphen, the underscore and the dot; it begins with a "
    "letter or a digit and does not end with a dot, so that the folder is the same on every "
    "file system the pilot runs on and its back-up is copied to.",
    "The room and the scripts name their matters so.",
    "A store written before that day keeps a matter it holds under another id (section 9).",
)
ROW = (
    'A matter view or the package route answers "a manifest of matter X cannot be read from '
    'the store" with the problem "in the field folder '
    '(not_a_folder_of_the_matter_in_the_export_folder)"'
)


def test_the_runbook_says_where_each_export_is_written_and_what_is_opened() -> None:
    runbook = (DOCS / "pilot" / "RUNBOOK.md").read_text(encoding="utf-8")
    exports = runbook.split("## 7. Exports", 1)[1].split("\n## ", 1)[0]
    paragraphs = exports.split("\n\n")
    # The table names the folder of the first export of each kind.
    assert "| Internal review export | `exports/<matter>/v<n>/internal-review/` |" in exports
    assert "| Delivery package | `exports/<matter>/v<n>/delivery/` |" in exports
    [folders] = [p for p in paragraphs if p.startswith(FOLDERS[0])]
    assert folders == " ".join(FOLDERS)
    own = paragraphs[paragraphs.index(folders) + 1]
    assert own == " ".join(OWN_FOLDER)
    assert paragraphs[paragraphs.index(folders) - 1].startswith("A delivery package contains ")
    # The problem as the service words it, in the troubleshooting row and in the tests above.
    assert ROW.replace("X", MATTER).split('"')[1] in NOT_A_FOLDER_OF_THE_MATTER
    assert ROW.split('"')[3] in NOT_A_FOLDER_OF_THE_MATTER

    # A second package for the same version, in the paragraph on a delivery that has ended.
    [standing] = [
        p for p in paragraphs if p.startswith("A stored manifest alone does not open a package")
    ]
    for sentence in (
        "Ending a delivery deletes and rewrites nothing: the manifest stays in the store and "
        "the files stay in `exports/` for the audit trail.",
        "A new package opens after a new final approval and a new `prepare_delivery`.",
        "If that is for the same version, it is written into a folder of its own beside the "
        "first (`delivery-2`, then `delivery-3`), its manifest names that folder, and the room "
        "and the package route open it from there.",
        "The earlier manifest stays in the store and the earlier files stay in their folder, "
        "unchanged.",
    ):
        assert sentence in standing, sentence
    assert standing.endswith("stay in their folder, unchanged.")
    # What the paragraph said until 2026-11-30 is named as the earlier rule only.
    assert "writes its files into the same folder" not in runbook

    rows = runbook.split("## 9. Recovery and troubleshooting", 1)[1].splitlines()
    [row] = [line for line in rows if line.startswith(f"| {ROW} |")]
    assert row == (
        f"| {ROW} | The stored manifest names a folder that is not one of the matter's own "
        "under the export root: a path that leaves the export root, an absolute path, the "
        "folder of another matter, the matter's folder itself, or a link that leads out of "
        "it. The application writes `<matter>/v<n>/` and the folder of the export there, so "
        "the store or the export folder was changed by hand. No file is opened or served. "
        "Every view of the matter stops, as for any stored manifest that cannot be read, the "
        'requester\'s matter list keeps the matter and shows "Cannot be read" for it, and '
        "`prepare_delivery` and `export_internal_review` write nothing. Preserve the store "
        "file and the export folder and inform the pilot lead. |"
    )


def test_the_api_guide_and_the_capability_record_say_the_same() -> None:
    guide = " ".join((DOCS / "API.md").read_text(encoding="utf-8").split())
    room = guide.split("## Pilot review-room API ", 1)[1].split(" ## ", 1)[0]
    place = 0
    for sentence in (
        "the route answers 404 `not_found` and names the missing file.",
        "The route opens the file from the folder the manifest of that delivery names.",
        "The first package of a version is in `<matter>/v<n>/delivery`.",
        "A later package for the same version has a folder of its own beside it "
        "(`delivery-2`, then `delivery-3`), so an earlier package of the version is never "
        "written over, and the route serves the one that stands.",
        "A folder that a stored manifest names has to be a folder of its matter under the "
        "export root.",
        "A manifest that names another folder, outside the export root or of another matter, "
        "is answered 422 `invalid_command` as a manifest that cannot be read, with the "
        "problem in the field `folder`, by the package route and by every view of the matter, "
        "and no file is served.",
        "Both commands also read every stored manifest of the matter, for the folders that "
        "are taken, and stop on one that cannot be read before they write anything.",
    ):
        assert sentence in room, sentence
        assert room.find(sentence, place) >= place, sentence
        place = room.find(sentence, place) + len(sentence)

    record = (DOCS / "pilot" / "CAPABILITY_RECORD.md").read_text(encoding="utf-8")
    [row] = [line for line in record.splitlines() if line.startswith("| Internal review export ")]
    capability, modules, tests = (cell.strip() for cell in row.strip("|").split("|"))
    assert capability == (
        "Internal review export and approved delivery package. A folder that a stored manifest "
        "names is never written again: a later export of the same kind for the same version "
        "gets a folder of its own (`delivery-2`, `internal-review-2`), and the folder a "
        "manifest names is opened only where it is one of the matter's own under the export "
        "root"
    )
    assert modules == "`src/pilot/deliverable.py`, `src/pilot/service.py`"
    assert tests == "`tests/test_pilot_workflow.py`, `tests/test_pilot_export_folders.py`"
