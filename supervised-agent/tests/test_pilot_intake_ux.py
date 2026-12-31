"""Required facts before submission, requester status and playbook positions in the room."""

import pytest

from src.pilot.api import PilotApi
from src.pilot.models import REQUIRED_FACTS, required_fact_checklist
from src.pilot.requester_status import REQUESTER_STAGES, requester_status
from src.pilot.review_room import REVIEW_ROOM_HTML
from src.pilot.state_machine import STATES, TRANSITIONS
from tests.pilot_support import OWNER, REQUESTER, make_service, run_until


def _call(api, method, path, actor=None, body=None):
    headers = {"X-Pilot-Actor": actor} if actor else {}
    status, payload, _ = api.handle(method, "/pilot/api" + path, headers, body)
    return status, payload


def _command(api, actor, matter_id, command, args=None):
    revision = _call(api, "GET", f"/matters/{matter_id}", actor)[1]["matter"]["revision"]
    body = {"command": command, "expected_revision": revision, "args": args or {}}
    return _call(api, "POST", f"/matters/{matter_id}/commands", actor, body)


def test_checklist_uses_the_same_blank_test_as_the_intake_gate() -> None:
    items = required_fact_checklist({"counterparty": "Example SE", "business_owner": "  "})
    assert [i["key"] for i in items] == list(REQUIRED_FACTS)
    assert [i["present"] for i in items] == [True, False, False, False, False]
    assert all(i["label"] for i in items)


def test_scenarios_show_their_missing_fact_before_a_matter_exists(tmp_path) -> None:
    api = PilotApi(make_service(tmp_path))
    scenarios = {s["scenario_id"]: s for s in _call(api, "GET", "/actors")[1]["scenarios"]}
    missing = [
        f["key"] for f in scenarios["specialist-revision"]["required_facts"] if not f["present"]
    ]
    assert missing == ["business_owner"]
    assert all(f["present"] for f in scenarios["routine"]["required_facts"])


def test_facts_completed_on_the_form_make_the_first_version_submittable(tmp_path) -> None:
    api = PilotApi(make_service(tmp_path))
    body = {
        "scenario_id": "specialist-revision",
        "matter_id": "PM-FORM-1",
        "facts": {"business_owner": "Synthetic Account Executive G"},
    }
    status, view = _call(api, "POST", "/matters", REQUESTER, body)
    assert status == 201 and all(f["present"] for f in view["required_facts"])
    status, view = _command(api, REQUESTER, "PM-FORM-1", "submit_intake")
    # Rehearsal step B02 needed an amendment and a second version; the form avoids both.
    assert status == 200 and view["matter"]["state"] == "triage"
    assert view["matter"]["current_version"] == 1


def test_without_the_form_the_gate_still_refuses_the_missing_fact(tmp_path) -> None:
    api = PilotApi(make_service(tmp_path))
    _call(
        api,
        "POST",
        "/matters",
        REQUESTER,
        {"scenario_id": "specialist-revision", "matter_id": "PM-FORM-2"},
    )
    status, payload = _command(api, REQUESTER, "PM-FORM-2", "submit_intake")
    assert status == 409 and "missing fact: business_owner" in payload["message"]


@pytest.mark.parametrize(
    "facts",
    [{"risk": "low"}, {"business_owner": 7}, ["business_owner"]],
)
def test_the_form_may_only_supply_required_facts_as_text(tmp_path, facts) -> None:
    api = PilotApi(make_service(tmp_path))
    body = {"scenario_id": "routine", "matter_id": "PM-FORM-3", "facts": facts}
    status, payload = _call(api, "POST", "/matters", REQUESTER, body)
    assert (status, payload["error"]) == (400, "pilot_error")


@pytest.mark.parametrize(
    "text",
    [
        *("15.10.2026", "10/15/2026", "2026-10-5", "2026-10-15 ", "20261015", "2026-W42"),
        *("2026-02-30", "0026-10-15", "2026-10-15T00:00", "\u0662026-10-15", "Q4 2026", "None"),
    ],
)
def test_a_signature_date_no_deadline_can_be_counted_from_is_refused(tmp_path, text) -> None:
    service = make_service(tmp_path)
    api = PilotApi(service)
    facts = {"signature_target_date": text}
    for named in ({}, {"matter_id": "PM-DATE-1"}):
        body = {"scenario_id": "routine", "facts": facts, **named}
        status, refused = _call(api, "POST", "/matters", REQUESTER, body)
        assert (status, refused["error"]) == (422, "invalid_command")
        assert "year-month-day, for example 2026-10-15" in refused["message"]
    assert _call(api, "GET", "/matters", REQUESTER)[1]["matters"] == []

    # Before submission and in review, by the requester and by the owner, alone and with more.
    more = {"business_owner": "Synthetic Owner H"}
    for actor, scenario_id, step, others in (
        (REQUESTER, "routine", "A01", {}),
        (OWNER, "specialist-revision", "B10", more),
    ):
        matter_id = run_until(service, scenario_id, step)
        before = _call(api, "GET", f"/matters/{matter_id}", actor)[1]["matter"]
        change = {"reason": "The customer moved the date.", "facts": {**facts, **others}}
        status, payload = _command(api, actor, matter_id, "amend_matter", change)
        assert (status, payload["message"]) == (422, refused["message"])
        assert _call(api, "GET", f"/matters/{matter_id}", actor)[1]["matter"] == before


def test_a_signature_date_is_a_day_and_may_be_empty_until_it_is_submitted(tmp_path) -> None:
    service = make_service(tmp_path)
    api = PilotApi(service)
    for number, (text, message) in enumerate(
        (("2031-01-31", ""), ("2028-02-29", ""), ("", "signature_target_date"), (" ", "missing"))
    ):
        matter_id = f"PM-DAY-{number}"
        facts = {"signature_target_date": text}
        body = {"scenario_id": "routine", "matter_id": matter_id, "facts": facts}
        assert _call(api, "POST", "/matters", REQUESTER, body)[0] == 201
        status, payload = _command(api, REQUESTER, matter_id, "submit_intake")
        assert status == (409 if message else 200) and message in payload.get("message", "")
    # No gate after the submission names a missing fact, so the date cannot be taken away then.
    draft = run_until(service, "routine", "A01")
    for matter_id, text, expected in (
        (draft, "", 200),
        ("PM-DAY-0", "", 422),
        ("PM-DAY-1", " ", 422),
    ):
        change = {"reason": "The date is open again.", "facts": {"signature_target_date": text}}
        assert _command(api, REQUESTER, matter_id, "amend_matter", change)[0] == expected


def test_a_matter_with_an_older_signature_date_can_still_be_changed(tmp_path, monkeypatch) -> None:
    api = PilotApi(make_service(tmp_path))
    old = {"signature_target_date": "15.10.2026"}
    with monkeypatch.context() as before:
        before.setattr("src.pilot.service.signature_date_problem", lambda facts, **_: None)
        body = {"scenario_id": "routine", "matter_id": "PM-OLD-1", "facts": old}
        assert _call(api, "POST", "/matters", REQUESTER, body)[0] == 201

    def change(status: int, command: str, **args) -> None:
        args["reason"] = "Corrected before the review."
        assert _command(api, REQUESTER, "PM-OLD-1", command, args)[0] == status

    change(200, "amend_matter", facts={"business_owner": "Synthetic Owner H"})
    change(200, "amend_matter", facts={"business_owner": "Synthetic Owner I", **old})
    change(200, "restore_version", version=1)
    change(200, "amend_matter", facts={"signature_target_date": "2026-10-15"})
    change(422, "restore_version", version=1)  # it would bring the older text back


def test_every_pilot_state_has_one_requester_stage() -> None:
    states = {t.target for t in TRANSITIONS} | {"intake"}
    stage_ids = [stage for stage, _ in REQUESTER_STAGES]
    for name in states:
        status = requester_status(name)
        assert status["stage"] in stage_ids
        assert [s["current"] for s in status["stages"]].count(True) == 1


def test_requester_status_names_the_next_step_and_what_is_withheld() -> None:
    assert requester_status("intake")["waiting_on_you"]
    assert requester_status("review")["your_action"] == "No action needed from you."
    assert requester_status("review", open_questions=2)["your_action"].startswith("Answer the 2")
    closed = requester_status(
        "closed", closed_outcome="withdrawn_without_delivery", open_questions=1
    )
    assert closed["label"] == "Closed: withdrawn without delivery" and not closed["waiting_on_you"]
    assert "negotiation positions" in requester_status("review")["withheld"]


READY = "The approved package is ready. Read it, then accept delivery."
DELIVERY_ENDED = (
    "The package prepared earlier is no longer approved, because the matter changed after "
    "it was prepared. Legal has to review the matter again before a package is ready for you."
)
APPROVED = "The review is approved. The package for the customer is being prepared."
NO_PACKAGE = (
    "The review was approved, but a package for the customer cannot be prepared from that "
    "approval as the matter stands now. Legal has to work on the matter again before a "
    "package is ready for you."
)
SNOOZE = {
    "since": "2026-11-02T08:00:00Z",
    "until": None,
    "question": "Who signs?",
    "reason": "Open",
}
CLOSURE = {"reason": "Outside the pilot charter.", "original_matter_id": None}


def test_a_standing_delivery_is_ready_for_the_requester_as_before() -> None:
    ready = requester_status("ready_for_delivery")
    assert (ready["stage"], ready["label"], ready["explanation"]) == (
        "ready",
        "Ready for you",
        READY,
    )
    assert ready["your_action"] == "Accept delivery." and ready["waiting_on_you"]
    # Saying that the delivery stands changes nothing: it is what the function assumed.
    assert requester_status("ready_for_delivery", delivery_stands=True) == ready
    asked = requester_status("ready_for_delivery", open_questions=1, delivery_stands=True)
    assert asked == requester_status("ready_for_delivery", open_questions=1)
    assert (asked["stage"], asked["your_action"]) == ("ready", "Answer the open question below.")


def test_an_ended_delivery_in_ready_for_delivery_is_shown_in_review() -> None:
    # The matter stayed ready for delivery, but a comment written, resolved or reopened
    # later, or another final approver, ended the delivery. No approved package is ready
    # and there is nothing to accept.
    status = requester_status("ready_for_delivery", delivery_stands=False)
    assert (status["stage"], status["label"]) == ("in_review", "In review")
    assert status["explanation"] == DELIVERY_ENDED
    assert status["your_action"] == "No action needed from you."
    assert not status["waiting_on_you"]
    # One of the six stages is current, and the list is the six stages as they are.
    assert [(s["id"], s["label"]) for s in status["stages"]] == list(REQUESTER_STAGES)
    assert [s["id"] for s in status["stages"] if s["current"]] == ["in_review"]
    assert (status["snooze"], status["closure"]) == (None, None)
    # Everything else is what "In review" gives a matter in review.
    in_review = requester_status("review")
    assert {**status, "explanation": in_review["explanation"]} == in_review

    # An open question to the requester still overrides the action.
    one = requester_status("ready_for_delivery", open_questions=1, delivery_stands=False)
    assert (one["stage"], one["explanation"]) == ("in_review", DELIVERY_ENDED)
    assert one["your_action"] == "Answer the open question below." and one["waiting_on_you"]
    two = requester_status("ready_for_delivery", open_questions=2, delivery_stands=False)
    assert two["your_action"] == "Answer the 2 open questions below." and two["waiting_on_you"]


@pytest.mark.parametrize("state", [s for s in STATES if s != "ready_for_delivery"])
def test_every_other_state_ignores_whether_a_delivery_stands(state: str) -> None:
    for given in (
        {},
        {"open_questions": 1},
        {"closed_outcome": "withdrawn_without_delivery"},
        {"closed_outcome": "delivered_locally_and_accepted", "open_questions": 2},
        {"snooze": SNOOZE},
        {"closure": CLOSURE},
    ):
        expected = requester_status(state, **given)
        for stands in (True, False):
            assert requester_status(state, delivery_stands=stands, **given) == expected, given
        assert expected["explanation"] != DELIVERY_ENDED


def test_an_approval_a_package_can_be_prepared_from_is_approved_as_before() -> None:
    approved = requester_status("approved")
    assert (approved["stage"], approved["label"], approved["explanation"]) == (
        "approved",
        "Approved",
        APPROVED,
    )
    assert approved["your_action"] == "No action needed from you."
    assert not approved["waiting_on_you"]
    # Saying that a package can be prepared changes nothing: it is what the function assumed.
    assert requester_status("approved", package_can_be_prepared=True) == approved
    asked = requester_status("approved", open_questions=1, package_can_be_prepared=True)
    assert asked == requester_status("approved", open_questions=1)
    assert (asked["stage"], asked["explanation"]) == ("approved", APPROVED)
    assert asked["your_action"] == "Answer the open question below." and asked["waiting_on_you"]


def test_an_approval_no_package_can_be_prepared_from_is_shown_in_review() -> None:
    # The matter is approved, but `prepare_delivery` would be refused: the approval no
    # longer counts, or it never allowed a package. No package is being prepared, and the
    # requester is not told that one is.
    status = requester_status("approved", package_can_be_prepared=False)
    assert (status["stage"], status["label"]) == ("in_review", "In review")
    assert status["explanation"] == NO_PACKAGE
    assert status["your_action"] == "No action needed from you."
    assert not status["waiting_on_you"]
    # One of the six stages is current, and the list is the six stages as they are.
    assert [(s["id"], s["label"]) for s in status["stages"]] == list(REQUESTER_STAGES)
    assert [s["id"] for s in status["stages"] if s["current"]] == ["in_review"]
    assert (status["snooze"], status["closure"]) == (None, None)
    # Everything else is what "In review" gives a matter in review.
    in_review = requester_status("review")
    assert {**status, "explanation": in_review["explanation"]} == in_review
    # The sentence names no cause: no comment, approver, hold, document or check.
    for word in ("comment", "approver", "hold", "document", "check", "because", "changed"):
        assert word not in NO_PACKAGE.lower(), word

    # An open question to the requester still overrides the action.
    one = requester_status("approved", open_questions=1, package_can_be_prepared=False)
    assert (one["stage"], one["explanation"]) == ("in_review", NO_PACKAGE)
    assert one["your_action"] == "Answer the open question below." and one["waiting_on_you"]
    two = requester_status("approved", open_questions=2, package_can_be_prepared=False)
    assert two["your_action"] == "Answer the 2 open questions below." and two["waiting_on_you"]


@pytest.mark.parametrize("state", [s for s in STATES if s != "approved"])
def test_every_other_state_ignores_whether_a_package_can_be_prepared(state: str) -> None:
    for given in (
        {},
        {"open_questions": 1},
        {"closed_outcome": "withdrawn_without_delivery"},
        {"closed_outcome": "delivered_locally_and_accepted", "open_questions": 2},
        {"snooze": SNOOZE},
        {"closure": CLOSURE},
        {"delivery_stands": False},
    ):
        expected = requester_status(state, **given)
        for can in (True, False):
            told = requester_status(state, package_can_be_prepared=can, **given)
            assert told == expected, given
        assert expected["explanation"] != NO_PACKAGE


@pytest.mark.parametrize("state", STATES)
def test_each_of_the_two_facts_is_read_for_its_own_state_only(state: str) -> None:
    # The service hands in both facts for every matter. `ready_for_delivery` reads whether
    # the delivery stands, `approved` reads whether a package can be prepared, and no
    # state reads both or the other one.
    told = {
        (stands, can): requester_status(state, delivery_stands=stands, package_can_be_prepared=can)
        for stands in (True, False)
        for can in (True, False)
    }
    plain = requester_status(state)
    assert told[True, True] == plain
    if state == "ready_for_delivery":
        assert told[True, False] == plain and plain["explanation"] == READY
        assert told[False, True] == told[False, False]
        assert told[False, False]["explanation"] == DELIVERY_ENDED
    elif state == "approved":
        # In `approved` no delivery stands, so the service hands in "false" for that fact.
        assert told[False, True] == plain and plain["explanation"] == APPROVED
        assert told[True, False] == told[False, False]
        assert told[False, False]["explanation"] == NO_PACKAGE
    else:
        assert all(status == plain for status in told.values())
    # Whatever the facts say, the stage is one of the six and exactly one is current.
    for status in told.values():
        assert [(s["id"], s["label"]) for s in status["stages"]] == list(REQUESTER_STAGES)
        assert [s["id"] for s in status["stages"] if s["current"]] == [status["stage"]]


def test_requester_view_carries_status_but_no_internal_detail(tmp_path) -> None:
    api = PilotApi(make_service(tmp_path))
    matter = run_until(api.service, "routine", "A06")
    status, view = _call(api, "GET", f"/matters/{matter}", REQUESTER)
    assert status == 200 and view["requester_status"]["stage"] == "in_review"
    assert not {"changes", "findings", "version", "comments"} & set(view)
    owner = _call(api, "GET", f"/matters/{matter}", OWNER)[1]
    fallback = owner["changes"][0]["playbook_position"]["fallback_position"]
    assert fallback and fallback not in str(view)


def test_each_change_shows_the_playbook_wording_it_was_measured_against(tmp_path) -> None:
    service = make_service(tmp_path)
    api = PilotApi(service)
    matter = run_until(service, "routine", "A06")
    view = _call(api, "GET", f"/matters/{matter}", OWNER)[1]
    for change in view["changes"]:
        position = change["playbook_position"]
        assert position["rule_id"] == change["rule_id"]
        assert position["standard_position"] and position["fallback_position"]


def test_review_room_takes_decisions_in_labelled_inline_forms() -> None:
    assert "window.prompt" not in REVIEW_ROOM_HTML and "window.confirm" not in REVIEW_ROOM_HTML
    assert 'aria-live="polite"' in REVIEW_ROOM_HTML and 'aria-label="Matters"' in REVIEW_ROOM_HTML
    for control in ("assignee", "anchor", "severity", "comment-body", "actor", "effort"):
        assert f'for: "{control}"' in REVIEW_ROOM_HTML or f'for="{control}"' in REVIEW_ROOM_HTML
    assert (
        "There is a problem" in REVIEW_ROOM_HTML
        and "Evidence cited in this thread" in REVIEW_ROOM_HTML
    )
    assert "/*TOKENS*/" not in REVIEW_ROOM_HTML and "--on-accent" in REVIEW_ROOM_HTML


def test_review_room_guards_the_cases_the_browser_test_covers() -> None:
    # Static counterparts of tests/test_review_room_browser.py, for runs without a browser.
    assert "table.changes tr[hidden]{display:none}" in REVIEW_ROOM_HTML
    assert "a revision request must name an open comment" in REVIEW_ROOM_HTML
    assert "(focusable || target).focus()" in REVIEW_ROOM_HTML
    assert "No matter was opened" in REVIEW_ROOM_HTML
