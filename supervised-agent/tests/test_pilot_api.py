import base64
import io
import json
import re
import threading
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer

import pytest

from src.docx_redline import UnsupportedDocumentError, index_docx
from src.pilot.api import PilotApi
from src.pilot.fixtures import build_synthetic_msa
from src.pilot.review_room import REVIEW_ROOM_HTML
from src.pilot.service import PACKAGE_NOT_APPROVED_NOW
from src.source_verification import verify_source_ref
from tests.pilot_support import (
    APPROVER_GC,
    APPROVER_LEAD,
    OTHER_OWNER,
    OWNER,
    REQUESTER,
    make_service,
    run_until,
    scenario,
)

NOTE = "Both deviations revert to the standard position; approved for return to the customer."


def _api(tmp_path) -> PilotApi:
    return PilotApi(make_service(tmp_path))


def _call(api, method, path, actor=None, body=None):
    headers = {"X-Pilot-Actor": actor} if actor else {}
    status, payload, _ = api.handle(method, "/pilot/api" + path, headers, body)
    return status, payload


def _command(api, actor, matter_id, command, args=None, revision=None):
    if revision is None:
        revision = _call(api, "GET", f"/matters/{matter_id}", actor)[1]["matter"]["revision"]
    body = {"command": command, "expected_revision": revision, "args": args or {}}
    return _call(api, "POST", f"/matters/{matter_id}/commands", actor, body)


def test_every_data_route_needs_an_actor_and_the_actor_list_says_what_it_is(tmp_path) -> None:
    api = _api(tmp_path)
    status, payload = _call(api, "GET", "/actors")
    assert status == 200 and "not authentication" in payload["identity_notice"]
    assert all(actor["synthetic"] for actor in payload["actors"])
    assert set(payload["onboarding_tasks"]) == {
        "business_requester",
        "matter_owner",
        "specialist_reviewer",
        "final_approver",
    }
    for method, path in (
        ("GET", "/matters"),
        ("GET", "/matters/PM-X"),
        ("POST", "/matters/PM-X/commands"),
    ):
        status, payload = _call(api, method, path)
        assert (status, payload["error"]) == (401, "actor_required")
    status, payload = _call(api, "GET", "/matters", "Head of Legal")
    assert (status, payload["error"]) == (403, "permission_denied")


def test_no_route_registers_or_changes_an_actor(tmp_path) -> None:
    # Roles and approval tiers are set by whoever runs the service, never over HTTP.
    api = _api(tmp_path)
    before = api.service.list_actors()
    body = {"actor_id": "syn-x", "display_name": "Synthetic X", "role": "final_approver"}
    promote = {**body, "actor_id": REQUESTER, "approval_tier": "General Counsel"}
    assert _call(api, "POST", "/actors", body=body)[0] == 401
    for actor in (REQUESTER, OWNER, APPROVER_GC):
        for path in ("/actors", f"/actors/{REQUESTER}"):
            for payload in (body, promote):
                status, answer = _call(api, "POST", path, actor, payload)
                assert (status, answer["error"]) == (404, "not_found"), (actor, path)
    assert api.service.list_actors() == before


def test_complete_journey_through_the_api(tmp_path) -> None:
    api = _api(tmp_path)
    status, view = _call(
        api, "POST", "/matters", REQUESTER, {"scenario_id": "routine", "matter_id": "PM-API-1"}
    )
    assert status == 201 and view["matter"]["state"] == "intake"
    matter = "PM-API-1"
    assert _command(api, REQUESTER, matter, "submit_intake")[0] == 200
    assert _command(api, OWNER, matter, "complete_triage")[0] == 200
    assert (
        _command(
            api, OWNER, matter, "assign", {"role": "final_approver", "assignee_id": APPROVER_LEAD}
        )[0]
        == 200
    )
    status, view = _command(api, OWNER, matter, "start_review")
    assert status == 200 and view["view"] == "review_room" and len(view["changes"]) == 2
    for change in view["changes"]:
        status, _ = _command(
            api, OWNER, matter, "decide_change",
            {"change_id": change["id"], "outcome": "accepted", "source_support_confirmed": True},
        )  # fmt: skip
        assert status == 200
    assert _command(api, APPROVER_LEAD, matter, "approve", {"note": NOTE})[0] == 200
    status, view = _command(api, OWNER, matter, "prepare_delivery")
    assert status == 200 and view["matter"]["state"] == "ready_for_delivery"

    status, page, content_type = api.handle(
        "GET", f"/pilot/api/matters/{matter}/package", {"X-Pilot-Actor": REQUESTER}
    )
    assert status == 200 and content_type.startswith("text/html") and "Customer package:" in page
    status, view = _command(
        api,
        REQUESTER,
        matter,
        "accept_delivery",
        {"note": "Received and understood by the account team."},
    )
    assert status == 200 and view["matter"]["state"] == "closed"
    status, history = _call(api, "GET", f"/matters/{matter}/history", OWNER)
    assert status == 200 and history["audit_chain"]["verified"]


def test_stale_and_out_of_sequence_requests_get_explicit_answers(tmp_path) -> None:
    api = _api(tmp_path)
    matter = run_until(api.service, "routine", "A06")
    loaded = _call(api, "GET", f"/matters/{matter}", OWNER)[1]
    change = loaded["changes"][0]["id"]
    accept = {"change_id": change, "outcome": "accepted", "source_support_confirmed": True}
    assert (
        _command(api, OWNER, matter, "decide_change", accept, loaded["matter"]["revision"])[0]
        == 200
    )

    status, payload = _command(
        api, OWNER, matter, "decide_change", accept, loaded["matter"]["revision"]
    )
    assert (status, payload["error"]) == (409, "stale_submission")
    assert payload["current_revision"] == loaded["matter"]["revision"] + 1

    # Skipping the screen sequence: ask for the package, then for delivery, before approval.
    status, payload = _call(api, "GET", f"/matters/{matter}/package", OWNER)
    assert (status, payload["error"]) == (403, "permission_denied")
    status, payload = _command(api, OWNER, matter, "prepare_delivery")
    assert (status, payload["error"]) == (409, "transition_blocked")
    status, payload = _command(api, APPROVER_LEAD, matter, "approve", {"note": NOTE})
    assert (status, payload["error"]) == (409, "transition_blocked")
    assert {e["name"] for e in payload["evidence"] if not e["ok"]} == {"changes_decided"}

    for actor in (OTHER_OWNER, APPROVER_GC):
        status, payload = _command(api, actor, matter, "export_internal_review", revision=1)
        assert (status, payload["error"]) == (403, "permission_denied")
    status, payload = _command(api, OWNER, matter, "grant_myself_approval")
    assert (status, payload["error"]) == (422, "invalid_command")
    status, payload = _call(
        api, "POST", f"/matters/{matter}/commands", OWNER, {"command": "approve"}
    )
    assert status == 400


def test_interface_cannot_set_scripted_time_or_spoof_another_actor(tmp_path) -> None:
    api = _api(tmp_path)
    matter = run_until(api.service, "routine", "A06")
    view = _call(api, "GET", f"/matters/{matter}", OWNER)[1]
    body = {
        "command": "comment",
        "expected_revision": view["matter"]["revision"],
        "effort_minutes": 7,
        "fixture_at": "2020-01-01T00:00:00Z",
        "actor_id": APPROVER_LEAD,
        "args": {
            "anchor_kind": "finding",
            "anchor_id": view["findings"][0]["key"],
            "body": "Recorded by the owner.",
        },
    }
    assert _call(api, "POST", f"/matters/{matter}/commands", OWNER, body)[0] == 200
    event = _call(api, "GET", f"/matters/{matter}/history", OWNER)[1]["events"][-1]
    assert (event["actor_id"], event["fixture_at"], event["effort_minutes"]) == (OWNER, None, 7)


def _refused_and_unchanged(api, matter_id: str, command: str, args: dict, message: str) -> None:
    """Each actor who may give the command gets 422 with ``message``, and nothing is stored."""

    with api.service.store.reading() as connection:
        before = list(connection.iterdump())
    for actor in (OWNER, REQUESTER):
        status, answer = _command(api, actor, matter_id, command, args)
        assert (status, answer["error"], answer["message"]) == (422, "invalid_command", message)
        json.dumps(answer, ensure_ascii=False).encode("utf-8")
    with api.service.store.reading() as connection:
        assert list(connection.iterdump()) == before


@pytest.mark.parametrize(
    ("command", "name", "wrong", "words"),
    [
        (
            "amend_matter",
            "facts",
            (["a"], "a", 7, [], {"business_owner": None}),
            "an object of texts",
        ),
        ("amend_matter", "matter_fields", (["a"], "a", True), "an object"),
        ("amend_matter", "routing_fields", (["a"], "a", 0), "an object"),
        ("amend_matter", "playbook", ({"rules": []}, "a", []), "a playbook"),
        ("amend_matter", "document", ("a", {}, 7), "the bytes of a document"),
        ("amend_matter", "document_name", (7, ["a"], {}), "text"),
        ("amend_matter", "reason", (7, ["a"], {}), "text"),
        ("restore_version", "version", ("1", True, 1.0, [1], 2**63), "a whole number"),
        ("assign", "assignee_id", (7, ["a"], {}), "text"),
        (
            "resolve_comment",
            "evidence_refs",
            ("a", {"a": 1}, [None], ["a", 7], None),
            "a list of texts",
        ),
        ("request_revision", "comment_ids", ("a", 7, [["a"]], None), "a list of texts"),
        ("approve", "note", (7, ["a"], {"note": "a"}), "text"),
        ("decide_change", "amended_text", (7, ["a"], {"text": "a"}), "text"),
        # Any text counted as the confirmation that the cited source was checked, "false" too.
        ("decide_change", "source_support_confirmed", ("false", "yes", 1, [0]), "true or false"),
    ],
)
def test_an_argument_of_the_wrong_type_is_refused(tmp_path, command, name, wrong, words) -> None:
    api = _api(tmp_path)
    matter_id = run_until(api.service, "specialist-revision", "B11")
    for value in wrong:
        message = f"invalid arguments for {command}: {name} must be {words}"
        # The one that is wrong is found among others, and one the command lacks is not judged.
        args = {name: value, "no_such_argument": 7}
        _refused_and_unchanged(api, matter_id, command, args, message)


def test_an_argument_that_is_null_or_unknown_is_answered_as_before(tmp_path) -> None:
    api = _api(tmp_path)
    matter_id = run_until(api.service, "routine", "A03")
    args = {"reason": "The matter waits for a synthetic colleague.", "no_such_argument": 7}
    status, answer = _command(api, OWNER, matter_id, "snooze", args)
    assert status == 422 and "unexpected keyword argument 'no_such_argument'" in answer["message"]
    status, answer = _command(api, OWNER, matter_id, "snooze", {"expected_revision": 7})
    assert status == 422 and "multiple values for argument" in answer["message"]
    args = {"reason": args["reason"], "until": None, "question": "Which date is right?"}
    assert _command(api, OWNER, matter_id, "snooze", args)[0] == 200


@pytest.mark.parametrize("link", ["https://[insert link]", "https://[", "https://a\u2100b/"])
def test_a_link_no_url_reader_takes_is_no_valid_source(tmp_path, link) -> None:
    api = _api(tmp_path)
    matter_id = run_until(api.service, "routine", "A01")
    fields = {"source_refs": [f"public:{link}"]}
    args = {"reason": "The source has changed.", "matter_fields": fields}
    assert _command(api, REQUESTER, matter_id, "amend_matter", args)[0] == 200
    record = verify_source_ref(f"public:{link}")
    assert (record.status, record.reason) == (
        "warning",
        "Public source reference does not include a valid URL.",
    )


def test_a_figure_of_any_length_in_a_clause_is_compared(tmp_path) -> None:
    whole = zipfile.ZipFile(io.BytesIO(build_synthetic_msa("routine")))
    file, figures = io.BytesIO(), 0
    with zipfile.ZipFile(file, "w") as target:
        for name in whole.namelist():
            data, found = re.subn(
                rb"\(\d+\) days", b"(" + b"9" * 4_301 + b") days", whole.read(name)
            )
            target.writestr(name, data)
            figures += found
    assert figures
    body = {
        "intake": scenario("routine")["intake"],
        "document_base64": base64.b64encode(file.getvalue()).decode("ascii"),
    }
    status, view = _call(_api(tmp_path), "POST", "/matters", REQUESTER, body)
    assert status == 201 and view["matter"]["state"] == "intake"


def _strict_document() -> bytes:
    """The routine contract as Word saves it as a "Strict Open XML Document"."""

    whole, file = zipfile.ZipFile(io.BytesIO(build_synthetic_msa("routine"))), io.BytesIO()
    usual = b"http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    with zipfile.ZipFile(file, "w") as target:
        for name in whole.namelist():
            strict = b"http://purl.oclc.org/ooxml/wordprocessingml/main"
            target.writestr(name, whole.read(name).replace(usual, strict))
    return file.getvalue()


@pytest.mark.parametrize("last_step", ["A02", "A06", "A11"])
@pytest.mark.parametrize(
    "document", [b"no Word document", _strict_document()], ids=["other", "strict"]
)
def test_a_later_version_whose_document_is_not_read_goes_no_further(
    tmp_path, last_step, document
) -> None:
    api = _api(tmp_path)
    matter_id = run_until(api.service, "routine", last_step)
    actor = REQUESTER if last_step == "A02" else OWNER
    now = _call(api, "GET", f"/matters/{matter_id}", actor)[1]["matter"]["revision"]
    reason = "The customer has sent a new draft."
    api.service.amend_matter(actor, matter_id, now, reason=reason, document=document)
    command = "complete_triage" if last_step == "A02" else "resume_review"
    status, answer = _command(api, OWNER, matter_id, command)
    failing = [item for item in answer["evidence"] if not item["ok"]]
    assert (status, [item["name"] for item in failing]) == (409, ["assessment_current"])
    assert failing[0]["detail"].startswith("the document of version 2 was not read: ")


@pytest.mark.parametrize(
    ("last_step", "command", "status"),
    [
        ("A01", "submit_intake", 409),
        ("A02", "complete_triage", 409),
        ("A10", "approve", 409),
        ("A11", "prepare_delivery", 409),
        ("A12", "accept_delivery", 409),
    ],
)
def test_a_matter_stored_with_a_document_nobody_read_is_held(
    tmp_path, monkeypatch, last_step, command, status
) -> None:
    # Until 2026-12-31 no text was found in it, and it was stored as one that can be read.
    api, strict = _api(tmp_path), _strict_document()
    with monkeypatch.context() as before:
        before.setattr("src.pilot.scenario_runner.build_synthetic_msa", lambda variant: strict)
        usual = index_docx(build_synthetic_msa("routine"))
        before.setattr("src.pilot.service.index_docx", lambda data: usual)
        before.setattr(
            "src.pilot.deliverable.apply_tracked_changes", lambda source, *_, **__: (source, usual)
        )
        matter_id = run_until(api.service, "routine", last_step)
    requester = {"submit_intake", "accept_delivery"}
    actor = REQUESTER if command in requester else OWNER
    actor = APPROVER_LEAD if command == "approve" else actor
    args = {"note": NOTE} if command in {"approve", "accept_delivery"} else {}
    span = {"anchor_kind": "source_span", "anchor_id": "para:x", "body": NOTE}
    unread = "of version 1 was not read: no text was found"
    submitted = "source document unreadable: no text was found"
    wanted = [(command, args, status, submitted if last_step == "A01" else unread)]
    if last_step in {"A10", "A11"}:  # before review nobody is there who could do either
        wanted.append(("export_internal_review", {}, 422, unread))
        wanted.append(("comment", span, 422, "does not exist in version 1"))
    for each, given, code, words in wanted:
        answered, answer = _command(api, actor, matter_id, each, given)
        assert (answered, words in answer["message"]) == (code, True), answer
    if last_step in {"A11", "A12"}:
        # The gate names the cause, and the requester is not told that a package is ready.
        view = _call(api, "GET", f"/matters/{matter_id}", OWNER)[1]
        assert view["eligibility"]["eligible"] is False and unread in str(view["eligibility"])
        assert _call(api, "GET", f"/matters/{matter_id}/package", REQUESTER)[0] == 403
        asked = _call(api, "GET", f"/matters/{matter_id}", REQUESTER)[1]["requester_status"]
        assert asked["label"] == "In review"
    if last_step == "A12":
        assert view["package"]["reason"] == PACKAGE_NOT_APPROVED_NOW


def test_a_version_stored_as_unreadable_is_read_again_with_the_next_one(
    tmp_path, monkeypatch
) -> None:
    # As a document with an empty paragraph was stored until 2026-12-31.
    api = _api(tmp_path)
    with monkeypatch.context() as before:

        def unreadable(data: bytes):
            raise UnsupportedDocumentError("paragraph could not be parsed: mismatched tag")

        before.setattr("src.pilot.service.index_docx", unreadable)
        matter_id = run_until(api.service, "routine", "A01")
    status, answer = _command(api, REQUESTER, matter_id, "submit_intake")
    assert status == 409 and "change a fact or the instructions" in answer["message"]
    changed = {"reason": "Read it once more.", "facts": {"note": "read again"}}
    assert _command(api, REQUESTER, matter_id, "amend_matter", changed)[0] == 200
    assert _command(api, REQUESTER, matter_id, "submit_intake")[0] == 200
    assert _command(api, OWNER, matter_id, "complete_triage")[1]["changes"]


@pytest.mark.parametrize("last_step", ["A06", "A10"])  # pending there, accepted here
def test_a_change_in_a_paragraph_that_is_not_read_any_more_holds_the_matter(
    tmp_path, monkeypatch, last_step
) -> None:
    # Until 2026-12-31 a tracked change of the paragraph mark was not reported.
    clause = b'<w:p><w:r><w:t xml:space="preserve">2.1'
    mark = b'<w:p><w:pPr><w:rPr><w:ins w:id="9" w:author="Other side"/></w:rPr></w:pPr>'
    whole, file = zipfile.ZipFile(io.BytesIO(build_synthetic_msa("routine"))), io.BytesIO()
    with zipfile.ZipFile(file, "w") as target:
        for name in whole.namelist():
            target.writestr(name, whole.read(name).replace(clause, mark + clause[5:]))
    api = _api(tmp_path)
    with monkeypatch.context() as before:
        before.setattr(
            "src.pilot.scenario_runner.build_synthetic_msa", lambda variant: file.getvalue()
        )
        before.setattr("src.docx_redline._has_mark", lambda paragraph, name: False)
        matter_id = run_until(api.service, "routine", last_step)
    held = "is not read any more (tracked change of the paragraph mark)"
    refused: list[tuple[str, str, dict[str, str], int]] = [
        (OWNER, "export_internal_review", {}, 422)
    ]
    if last_step == "A10":  # nothing else stands against the approval there
        refused.append((APPROVER_LEAD, "approve", {"note": NOTE}, 409))
    for actor, command, args, wanted in refused:
        status, answer = _command(api, actor, matter_id, command, args)
        assert (status, held in answer["message"]) == (wanted, True), answer
    view = _call(api, "GET", f"/matters/{matter_id}", OWNER)[1]
    checks = [change["sources"][-1]["quote_check"]["status"] for change in view["source_support"]]
    assert checks == ["quote_not_found", "quote_found"]  # the other clause is still read
    # The way on that the message names: the next version reports the paragraph.
    again = {"reason": "Read it once more.", "facts": {"note": "read again"}}
    status, answer = _command(api, OWNER, matter_id, "amend_matter", again)
    assert (status, held in str(answer["eligibility"])) == (200, False)
    assert "paragraph with unsupported content" in str(answer["comments"])


def test_a_paragraph_of_a_version_stored_as_unreadable_takes_no_comment(
    tmp_path, monkeypatch
) -> None:
    api = _api(tmp_path)
    matter_id = run_until(api.service, "routine", "A10")
    paragraph = index_docx(build_synthetic_msa("routine")).paragraphs[3]
    span = {
        "anchor_kind": "source_span",
        "anchor_id": f"para:{paragraph.text_hash}",
        "body": NOTE,
    }
    assert _command(api, OWNER, matter_id, "comment", span)[0] == 200
    with monkeypatch.context() as before:

        def unreadable(data: bytes):
            raise UnsupportedDocumentError("paragraph could not be parsed: mismatched tag")

        before.setattr("src.pilot.service.index_docx", unreadable)
        again = {"reason": "Another fact.", "facts": {"note": "changed"}}
        assert _command(api, OWNER, matter_id, "amend_matter", again)[0] == 200
    status, answer = _command(api, OWNER, matter_id, "comment", span)
    assert (status, "does not exist in version 2" in answer["message"]) == (422, True), answer


def test_a_view_and_an_export_read_the_document_once_for_each_context(
    tmp_path, monkeypatch
) -> None:
    api = _api(tmp_path)
    matter_id = run_until(api.service, "specialist-revision", "B11")
    read = []

    def counted(data: bytes):
        read.append(1)
        return index_docx(data)

    monkeypatch.setattr("src.pilot.service.index_docx", counted)
    changes = _call(api, "GET", f"/matters/{matter_id}", OWNER)[1]["changes"]
    assert len(read) < len(changes)


def _damaged_documents() -> dict[str, bytes]:
    whole = build_synthetic_msa("routine")
    source = zipfile.ZipFile(io.BytesIO(whole))
    part = source.read("word/document.xml")
    at = source.getinfo("word/document.xml").header_offset + 200
    encrypted = bytearray(whole)
    for signature, flags in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        for entry in re.finditer(re.escape(signature), whole):
            encrypted[entry.start() + flags] |= 1

    def package(xml: bytes, method: int = zipfile.ZIP_STORED) -> bytes:
        file = io.BytesIO()
        with zipfile.ZipFile(file, "w", method) as target:
            target.writestr("word/document.xml", xml)
        return file.getvalue()

    encoding = part.replace(b"UTF-8", b"KOI-7", 1)
    assert encoding != part
    return {
        "a changed byte": whole[:at] + bytes([whole[at] ^ 255]) + whole[at + 1 :],
        "encrypted": bytes(encrypted),
        "an unknown encoding": package(encoding),
        "damaged LZMA data": package(part, zipfile.ZIP_LZMA).replace(
            b"\x5d\x00\x00", b"\xff\xff\xff", 1
        ),
        "an id of 5,000 digits": package(
            part.replace(b"<w:body>", b'<w:body><w:p w:id="' + b"9" * 5_000 + b'"></w:p>', 1)
        ),
    }


@pytest.mark.parametrize("fault", list(_damaged_documents()))
def test_a_damaged_document_opens_a_matter_legal_cannot_take(tmp_path, fault) -> None:
    api = _api(tmp_path)
    document = base64.b64encode(_damaged_documents()[fault]).decode("ascii")
    body = {"intake": scenario("routine")["intake"], "document_base64": document}
    status, view = _call(api, "POST", "/matters", REQUESTER, body)
    assert status == 201, view
    status, answer = _command(api, REQUESTER, view["matter"]["matter_id"], "submit_intake")
    assert status == 409
    assert "the DOCX package is damaged or encrypted" in answer["message"]


def test_a_request_no_store_can_hold_is_refused(tmp_path) -> None:
    api = _api(tmp_path)
    matter_id = run_until(api.service, "specialist-revision", "B11")
    half = "the request holds half of a character (an unpaired surrogate), which cannot be stored"
    for facts in ({"business_owner": "Owner \ud800"}, {"Owner \ud800": "text"}):
        args = {"reason": "The owner has changed.", "facts": facts}
        _refused_and_unchanged(api, matter_id, "amend_matter", args, half)
    body = {"scenario_id": "routine", "matter_id": "PM-HALF-1", "facts": facts}
    assert _call(api, "POST", "/matters", REQUESTER, body)[0] == 422
    deep: list = []
    for _ in range(200_000):
        deep = [deep]
    status, answer = _call(api, "POST", "/matters", REQUESTER, {"scenario_id": deep})
    # With a large stack it is read, and then it names no scenario.
    assert answer["message"] == "the request is nested too deeply" or status == 400


def test_matter_can_be_opened_from_a_supplied_intake_and_document(tmp_path) -> None:
    api = _api(tmp_path)
    body = {
        "intake": scenario("routine")["intake"],
        "document_name": "upload.docx",
        "document_base64": base64.b64encode(build_synthetic_msa("routine")).decode(),
        "matter_id": "PM-API-2",
    }
    status, view = _call(api, "POST", "/matters", REQUESTER, body)
    assert status == 201 and view["matter"]["matter_id"] == "PM-API-2"
    assert _call(api, "POST", "/matters", OWNER, body)[0] == 403  # only a requester opens a matter
    body["document_base64"] = "not base64!"
    assert _call(api, "POST", "/matters", REQUESTER, {**body, "matter_id": "PM-API-3"})[0] == 400
    body["intake"] = {**body["intake"], "value_band": "enormous"}
    assert _call(api, "POST", "/matters", REQUESTER, {**body, "matter_id": "PM-API-4"})[0] == 422


def test_review_room_page_is_self_contained_and_labels_simulated_roles() -> None:
    assert "http://" not in REVIEW_ROOM_HTML and "https://" not in REVIEW_ROOM_HTML
    assert "Simulated local role" in REVIEW_ROOM_HTML
    assert "is not authentication" in REVIEW_ROOM_HTML
    assert "expected_revision" in REVIEW_ROOM_HTML and "stale_submission" in REVIEW_ROOM_HTML
    assert "innerHTML" not in REVIEW_ROOM_HTML  # reviewer text is never parsed as markup


def test_runtime_server_serves_the_review_room(tmp_path, monkeypatch) -> None:
    import runtime_agent.app as app

    monkeypatch.setenv("PILOT_DB", str(tmp_path / "pilot.sqlite3"))
    monkeypatch.setenv("PILOT_EXPORT_ROOT", str(tmp_path / "exports"))
    monkeypatch.setattr(app, "_pilot_api", None)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.RuntimeHandler)
    except PermissionError:
        pytest.skip("this environment does not permit binding a local port")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(f"{base}/pilot", timeout=5) as response:
            assert "Pilot review room" in response.read().decode()
        with urllib.request.urlopen(f"{base}/pilot/api/actors", timeout=5) as response:
            assert len(json.load(response)["actors"]) == 6
        request = urllib.request.Request(
            f"{base}/pilot/api/matters",
            data=json.dumps({"scenario_id": "routine", "matter_id": "PM-HTTP-1"}).encode(),
            headers={"Content-Type": "application/json", "X-Pilot-Actor": REQUESTER},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            assert response.status == 201
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(f"{base}/pilot/api/matters", timeout=5)
        assert refused.value.code == 401
        with urllib.request.urlopen(f"{base}/health", timeout=5) as response:
            assert json.load(response)["status"] == "ok"
    finally:
        server.shutdown()
        server.server_close()
