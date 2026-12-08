"""A final approval is refused where no delivery package could follow it.

Until 2026-11-30 ``approve`` did not ask whether the matter is inside the pilot's scope, and
it did not ask whether a matter document the intake lists was checked. A matter amended in
review so that a charter exclusion applies, or so that it lists a document, was approved,
and ``prepare_delivery`` was then refused until the matter was amended again or withdrawn.
The owner decided on 2026-11-25 that ``approve`` refuses such a matter. The approver reads
the hold, or the document, as the failing evidence. The ways out are the ones that existed:
an amendment that removes the excluded input or the listed document, and a withdrawal.
Nothing else in the state machine changes, and a matter inside the scope is approved as
before. A store that already holds a matter approved in such a case keeps it;
``test_pilot_package_standing.py`` holds what its requester reads and how it moves on.

Since 2026-12-07 a listed matter document is itself a charter exclusion (the owner's
decision of 2026-12-01). Until then a matter that listed one passed triage and assignment
and went through the whole review before its approval was refused. Now ``complete_triage``
refuses it with ``pilot_scope_met``, the matter owner can decline it, the requester can
withdraw it, and an amendment that removes the listed document lifts the hold. A matter
amended after triage to list one is held as the other exclusions hold it, and ``approve``
then fails both pieces of evidence. A version built before that day stores no exclusion for
its listed document. Since 2026-12-08 the exclusion is asked of the intake of such a version
as well, so triage holds that matter too, and one that had passed triage is held where it
is. Everything here is synthetic.
"""

from __future__ import annotations

import base64
import copy
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from src.legal_ops import unverified_documents
from src.pilot import parent_bridge, requester_status, state_machine
from src.pilot.api import PilotApi
from src.pilot.fixtures import build_synthetic_msa
from src.pilot.metrics import control_contract
from src.pilot.models import PilotIntake
from src.pilot.parent_bridge import LISTED_DOCUMENT_EXCLUSION, pilot_scope_exclusions, route
from src.pilot.service import PilotService
from src.pilot.state_machine import EVIDENCE, TRANSITIONS, describe_transitions, find_transition
from src.pilot.store import PilotStore
from tests.pilot_support import (
    APPROVE_EVIDENCE_UNTIL_2026_11_30,
    APPROVER_GC,
    APPROVER_LEAD,
    OWNER,
    REQUESTER,
    SPECIALIST,
    approving_as_until_2026_11_30,
    change_id,
    event_types,
    listing_as_until_2026_12_07,
    make_service,
    revision,
    run_until,
    scenario,
    state,
    stored_scope_exclusions,
)

APPROVAL = "Both deviations are settled and evidenced; approved for return to the customer."
SECTION = {"anchor_kind": "deliverable_section", "anchor_id": "accepted_exceptions"}
# What `approve` asks, in the order the room lists it.
APPROVE_EVIDENCE = (
    "assessment_current",
    "sources_usable",
    "pilot_scope_met",
    "listed_documents_checked",
    "changes_decided",
    "no_open_blockers",
    "specialist_signoffs_current",
    "approver_authorised",
)
# A matter document listed by its hash. The pilot gives the assessment no folder to check it
# in, so its record reads "not_checked".
ORDER_FORM = {
    "document_id": "order_form",
    "title": "Synthetic order form",
    "kind": "order_form",
    "path": "order-form.txt",
    "sha256": "a" * 64,
    "source_ref": "synthetic:order-form",
}
# The charter exclusion of a matter that lists a matter document, as it is worded.
LISTED = "a listed matter document is outside the pilot, which does not check listed documents"
# What `complete_triage` asks, in the order the room lists it.
TRIAGE_EVIDENCE = (
    "assessment_current",
    "sources_usable",
    "pilot_scope_met",
    "decision_authority_agreed",
)
UNCHECKED = (
    "order_form (not_checked): a final approval would allow no delivery package over a listed "
    "matter document that was not verified against its recorded hash; amend the matter so that "
    "it lists no such document, or withdraw it"
)
# Each charter exclusion an amendment after triage can bring a matter under: the routing
# input that does it, the input that takes it away again, and the hold as it is worded.
EXCLUSIONS = [
    pytest.param(
        {"uncapped_liability": True},
        {"uncapped_liability": False},
        "a request for uncapped liability is outside the pilot",
        id="uncapped liability",
    ),
    pytest.param(
        {"value_band": ">1m"},
        {"value_band": "<50k"},
        "contract value above EUR 1m needs a board note and is outside the pilot",
        id="a value band above one million",
    ),
    pytest.param(
        {"personal_data": True, "non_eea_transfer": True},
        {"non_eea_transfer": False},
        "a transfer of personal data outside the EEA is outside the pilot",
        id="a transfer of personal data outside the EEA",
    ),
]


class _StepClock:
    """A service clock one second later each time it is read, not the computer's."""

    def __init__(self) -> None:
        self.start, self.reads = datetime(2031, 3, 3, 8, 0, tzinfo=UTC), 0

    def now(self) -> str:
        self.reads += 1
        moment = self.start + timedelta(seconds=self.reads)
        return moment.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _post(api: PilotApi, actor: str, matter: str, command: str, **args: Any) -> tuple[int, Any]:
    status, answer, _ = api.handle(
        "POST",
        f"/pilot/api/matters/{matter}/commands",
        {"X-Pilot-Actor": actor},
        {"command": command, "expected_revision": revision(api.service, matter), "args": args},
    )
    return status, answer


def _do(api: PilotApi, actor: str, matter: str, command: str, **args: Any) -> dict[str, Any]:
    """Run a command over the API, as the room does. It has to be accepted."""

    status, answer = _post(api, actor, matter, command, **args)
    assert status == 200, (actor, command, answer)
    view: dict[str, Any] = answer
    return view


def _view(api: PilotApi, actor: str, matter: str) -> dict[str, Any]:
    status, view, _ = api.handle("GET", f"/pilot/api/matters/{matter}", {"X-Pilot-Actor": actor})
    assert status == 200, view
    return view


def _told(api: PilotApi, matter: str) -> tuple[str, str]:
    status = _view(api, REQUESTER, matter)["requester_status"]
    return status["label"], status["explanation"]


def _approve_in_the_room(api: PilotApi, actor: str, matter: str) -> list[dict[str, Any]]:
    """The evidence the room lists for `approve` to this reader."""

    [item] = [a for a in _view(api, actor, matter)["allowed"] if a["command"] == "approve"]
    assert (item["target"], item["roles"]) == ("approved", ["final_approver"])
    evidence: list[dict[str, Any]] = item["evidence"]
    return evidence


def _everything_but_the_refusals(service: PilotService, matter: str) -> list[str]:
    """Every stored row but the refused commands, which are logged and change nothing.

    The count of the events table goes with them: a logged refusal is one more event.
    """

    counted = "INSERT INTO \"sqlite_sequence\" VALUES('events',"
    with service.store.reading() as connection:
        return [
            line
            for line in connection.iterdump()
            if "'command_refused'" not in line and not line.startswith(counted)
        ]


def _in_review_after(tmp_path: Path, amendment: dict[str, Any]) -> tuple[PilotApi, str]:
    """The first scripted matter, every change decided, amended while it is in review.

    The amendment makes version 2, which is reviewed again. The General Counsel is assigned
    as final approver, because a charter exclusion raises the tier the matter needs.
    """

    service = make_service(tmp_path, clock=_StepClock())
    api = PilotApi(service)
    matter = run_until(service, "routine", "A10")
    assert state(service, matter) == "review"
    _do(
        api, REQUESTER, matter, "amend_matter", reason="The customer changed the deal.", **amendment
    )
    assert state(service, matter) == "revised"
    _do(api, OWNER, matter, "resume_review")
    _do(api, OWNER, matter, "assign", role="final_approver", assignee_id=APPROVER_GC)
    assert _view(api, OWNER, matter)["matter"]["current_version"] == 2
    return api, matter


def _refused_for(
    api: PilotApi, matter: str, name: str, detail: str, also: dict[str, str] | None = None
) -> None:
    """`approve` answers 409 with this failing piece of evidence, and nothing changes.

    ``also`` names every other piece that fails with it, in the order `approve` asks them.
    """

    details = {name: detail, **(also or {})}
    before = _everything_but_the_refusals(api.service, matter)
    status, answer = _post(api, APPROVER_GC, matter, "approve", note=APPROVAL)
    assert (status, answer["error"]) == (409, "transition_blocked"), answer
    assert answer["message"] == "approve refused; missing evidence: " + "; ".join(
        f"{asked}: {details[asked]}" for asked in APPROVE_EVIDENCE if asked in details
    )
    assert [(e["name"], e["ok"]) for e in answer["evidence"]] == [
        (asked, asked not in details) for asked in APPROVE_EVIDENCE
    ]
    assert [e for e in answer["evidence"] if not e["ok"]] == [
        {"name": asked, "ok": False, "detail": details[asked], "requirement": EVIDENCE[asked]}
        for asked in APPROVE_EVIDENCE
        if asked in details
    ]
    # The matter is as it was: in review, no approval recorded, the assessment not approved.
    # The refusal itself is on the matter's chain, as every refused command is.
    assert _everything_but_the_refusals(api.service, matter) == before
    assert state(api.service, matter) == "review"
    assert event_types(api.service, matter)[-1] == "command_refused"
    owner = _view(api, OWNER, matter)
    assert [d for d in owner["decisions"] if d["kind"] == "final_approval"] == []
    assert owner["assessment"]["review_state"] != "approved"
    assert owner["assessment"]["export_allowed"] is False
    assert owner["audit_chain"]["verified"] is True
    # The room says the same before the approver tries: the evidence list under `approve`.
    assert _approve_in_the_room(api, APPROVER_GC, matter) == answer["evidence"]
    # Whoever is not the final approver reads all of it but the check of the approver.
    assert [(e["name"], e["ok"]) for e in _approve_in_the_room(api, OWNER, matter)] == [
        (asked, asked not in details) for asked in APPROVE_EVIDENCE[:-1]
    ]


# -- a pilot scope hold ----------------------------------------------------------------


@pytest.mark.parametrize(("exclusion", "removed", "hold"), EXCLUSIONS)
def test_a_matter_under_a_scope_hold_is_not_approved_and_the_hold_is_the_evidence(
    tmp_path, exclusion: dict[str, Any], removed: dict[str, Any], hold: str
) -> None:
    api, matter = _in_review_after(tmp_path, {"routing_fields": exclusion})
    owner = _view(api, OWNER, matter)
    assert owner["version"]["scope_exclusions"] == [hold]
    _refused_for(api, matter, "pilot_scope_met", hold)

    # The export gate holds a package on the same exclusion, so an approval could not have
    # led to one. The gate is not what `approve` asks: its answer here is about the state.
    [blockers] = [
        c for c in owner["eligibility"]["checks"] if c["check_id"] == "no_unresolved_blockers"
    ]
    assert blockers["detail"] == f"unresolved: hold: {hold}"
    # The requester reads the ordinary status of a matter in review, and no cause.
    assert _told(api, matter) == ("In review", "Reviewers are working on the customer's draft.")
    # The shared contract reports the held matter as it did: blocked, and not exportable.
    contract = control_contract(owner, api.service.history(OWNER, matter)["events"])
    assert contract["review_state"] == "blocked"
    assert contract["approval_gate"]["export_allowed"] is False


@pytest.mark.parametrize(("exclusion", "removed", "hold"), EXCLUSIONS)
def test_approve_works_again_after_an_amendment_that_removes_the_exclusion(
    tmp_path, exclusion: dict[str, Any], removed: dict[str, Any], hold: str
) -> None:
    api, matter = _in_review_after(tmp_path, {"routing_fields": exclusion})
    _refused_for(api, matter, "pilot_scope_met", hold)

    # The matter owner may make the amendment, so nobody has to wait for the requester.
    _do(
        api,
        OWNER,
        matter,
        "amend_matter",
        reason="The customer dropped what the pilot excludes.",
        routing_fields=removed,
    )
    assert state(api.service, matter) == "revised"
    owner = _view(api, OWNER, matter)
    assert (owner["matter"]["current_version"], owner["version"]["scope_exclusions"]) == (3, [])
    _do(api, OWNER, matter, "resume_review")
    assert all(e["ok"] for e in _approve_in_the_room(api, APPROVER_GC, matter))
    _do(api, APPROVER_GC, matter, "approve", note=APPROVAL)
    assert state(api.service, matter) == "approved"
    assert _told(api, matter)[0] == "Approved"
    _do(api, OWNER, matter, "prepare_delivery")
    assert state(api.service, matter) == "ready_for_delivery"
    assert _told(api, matter)[0] == "Ready for you"


def test_a_held_matter_keeps_every_other_step_and_can_be_withdrawn(tmp_path) -> None:
    hold = "a request for uncapped liability is outside the pilot"
    api, matter = _in_review_after(tmp_path, {"routing_fields": {"uncapped_liability": True}})
    service = api.service
    _refused_for(api, matter, "pilot_scope_met", hold)

    # Nothing else in the state machine changed. A change is decided again, a comment is
    # written, a revision is requested, answered and submitted, and the review is resumed,
    # all under the hold. Only the approval is refused, before and after.
    _do(
        api,
        OWNER,
        matter,
        "decide_change",
        change_id=change_id(service, matter, "payment-terms"),
        outcome="accepted",
        source_support_confirmed=True,
    )
    view = _do(
        api, APPROVER_GC, matter, "comment", body="A note written under the hold.", **SECTION
    )
    note = view["comments"][-1]["comment_id"]
    _do(
        api,
        APPROVER_GC,
        matter,
        "request_revision",
        comment_ids=[note],
        note="Answer the note before the review goes on.",
    )
    assert state(service, matter) == "revision_requested"
    _do(api, OWNER, matter, "respond_comment", comment_id=note, body="Answered; no change.")
    _do(api, OWNER, matter, "submit_revision", note="The note is answered.")
    _do(api, APPROVER_GC, matter, "resume_review")
    assert state(service, matter) == "review"
    _refused_for(api, matter, "pilot_scope_met", hold)

    # The other way out: the matter owner or the requester withdraws the matter.
    _do(api, OWNER, matter, "withdraw", note="The customer keeps the uncapped liability.")
    assert state(service, matter) == "closed"
    assert _told(api, matter)[0] == "Closed: withdrawn without delivery"


def test_a_specialist_signs_off_under_a_hold_and_only_the_hold_refuses_the_approval(
    tmp_path,
) -> None:
    # The second scripted matter needs a privacy sign-off on every version. Brought under a
    # scope hold by an amendment, it is reviewed and signed off as any other version.
    service = make_service(tmp_path, clock=_StepClock())
    api = PilotApi(service)
    matter = run_until(service, "specialist-revision", "B41")
    _do(
        api,
        REQUESTER,
        matter,
        "amend_matter",
        reason="The customer now asks for uncapped liability.",
        routing_fields={"uncapped_liability": True},
    )
    _do(api, OWNER, matter, "resume_review")
    stale = [e for e in _approve_in_the_room(api, APPROVER_GC, matter) if not e["ok"]]
    assert [e["name"] for e in stale] == ["pilot_scope_met", "specialist_signoffs_current"]
    _do(api, SPECIALIST, matter, "specialist_signoff", note="No privacy objection on version 4.")
    _refused_for(
        api, matter, "pilot_scope_met", "a request for uncapped liability is outside the pilot"
    )


# -- a matter inside the scope ---------------------------------------------------------


def _approved_from(source: Path, target: Path, *, as_before: bool) -> list[str]:
    """Approve the first scripted matter in a copy of the store, and give every stored row."""

    target.mkdir()
    shutil.copy(source / "pilot.sqlite3", target / "pilot.sqlite3")
    clock = _StepClock()
    clock.reads = 10_000
    service = PilotService(
        PilotStore(target / "pilot.sqlite3"), clock=clock, export_root=target / "exports"
    )
    api = PilotApi(service)
    matter = "PM-ROUTINE-001"
    if as_before:
        with approving_as_until_2026_11_30():
            _do(api, APPROVER_LEAD, matter, "approve", note=APPROVAL)
    else:
        _do(api, APPROVER_LEAD, matter, "approve", note=APPROVAL)
    assert state(service, matter) == "approved"
    with service.store.reading() as connection:
        return list(connection.iterdump())


def test_a_matter_inside_the_scope_is_approved_exactly_as_before(tmp_path) -> None:
    # One store up to the step before the approval, and two copies of it. In one the
    # approval is given as it is asked now, in the other as it was asked until 2026-11-30,
    # on the same reading of the clock. Every row of every table is the same.
    service = make_service(tmp_path / "until-a10", clock=_StepClock())
    matter = run_until(service, "routine", "A10")
    api = PilotApi(service)
    asked = _approve_in_the_room(api, APPROVER_LEAD, matter)
    assert [e["name"] for e in asked] == list(APPROVE_EVIDENCE) and all(e["ok"] for e in asked)
    details = {e["name"]: e["detail"] for e in asked}
    assert details["pilot_scope_met"] == "inside the pilot charter"
    assert details["listed_documents_checked"] == "no listed matter document is unchecked"

    now = _approved_from(tmp_path / "until-a10", tmp_path / "now", as_before=False)
    before = _approved_from(tmp_path / "until-a10", tmp_path / "before", as_before=True)
    assert now == before
    assert sum("'final_approval'" in line for line in now) == 1

    # The scripted approval and what follows it run as they did.
    matter = run_until(make_service(tmp_path / "scripted"), "routine", "A13")
    assert matter == "PM-ROUTINE-001"


# -- a listed matter document -----------------------------------------------------------


def _opened_with(tmp_path: Path, documents: list[dict[str, str]]) -> tuple[PilotApi, str]:
    """The first scripted matter, opened over the API with these listed documents, in triage."""

    service = make_service(tmp_path, clock=_StepClock())
    api = PilotApi(service)
    script = scenario("routine")
    intake = copy.deepcopy(script["intake"])
    intake["matter"]["documents"] = documents
    status, answer, _ = api.handle(
        "POST",
        "/pilot/api/matters",
        {"X-Pilot-Actor": REQUESTER},
        {
            "intake": intake,
            "matter_id": "PM-LISTED-001",
            "document_name": script["document_name"],
            "document_base64": base64.b64encode(
                build_synthetic_msa(script["document_variant"])
            ).decode("ascii"),
        },
    )
    assert status == 201, answer
    matter = str(answer["matter"]["matter_id"])
    _do(api, REQUESTER, matter, "submit_intake")
    assert state(service, matter) == "triage"
    return api, matter


def _held_in_triage(api: PilotApi, matter: str) -> None:
    """`complete_triage` answers 409 with the exclusion as its one failing piece of evidence."""

    before = _everything_but_the_refusals(api.service, matter)
    status, answer = _post(api, OWNER, matter, "complete_triage")
    assert (status, answer["error"]) == (409, "transition_blocked"), answer
    assert answer["message"] == (
        f"complete_triage refused; missing evidence: pilot_scope_met: {LISTED}"
    )
    assert [(e["name"], e["ok"]) for e in answer["evidence"]] == [
        (asked, asked != "pilot_scope_met") for asked in TRIAGE_EVIDENCE
    ]
    [failing] = [e for e in answer["evidence"] if not e["ok"]]
    assert failing == {
        "name": "pilot_scope_met",
        "ok": False,
        "detail": LISTED,
        "requirement": EVIDENCE["pilot_scope_met"],
    }
    # The matter is as it was: in triage, claimed by nobody, with the refusal on its chain.
    assert _everything_but_the_refusals(api.service, matter) == before
    assert state(api.service, matter) == "triage"
    assert event_types(api.service, matter)[-1] == "command_refused"
    owner = _view(api, OWNER, matter)
    assert "matter_owner" not in owner["assignments"]
    assert owner["version"]["scope_exclusions"] == [LISTED]
    # The room says the same before the owner tries, and offers the two triage verbs
    # that close the matter beside it.
    allowed = {item["command"]: item for item in owner["allowed"]}
    assert sorted(allowed) == ["complete_triage", "decline", "mark_duplicate"]
    assert allowed["complete_triage"]["evidence"] == answer["evidence"]
    # The record of the document says why: the pilot was given no folder to check it in.
    records = owner["assessment"]["document_verifications"]
    assert [(r["document_id"], r["status"]) for r in records] == [("order_form", "not_checked")]
    # The shared contract reports it as it reports every matter a charter exclusion holds.
    contract = control_contract(owner, api.service.history(OWNER, matter)["events"])
    assert contract["review_state"] == "blocked"
    assert contract["approval_gate"]["export_allowed"] is False
    # The requester reads the ordinary status of a matter legal received, and no cause.
    assert _told(api, matter) == (
        "Received by legal",
        "Legal has the request and is assigning a reviewer.",
    )


def test_triage_holds_a_matter_that_was_opened_with_a_listed_document(tmp_path) -> None:
    api, matter = _opened_with(tmp_path, [ORDER_FORM])
    _held_in_triage(api, matter)
    # No later step is open either: nobody is on the matter but its requester.
    for actor, command, args in (
        (OWNER, "start_review", {}),
        (OWNER, "assign", {"role": "final_approver", "assignee_id": APPROVER_LEAD}),
        (APPROVER_LEAD, "approve", {"note": APPROVAL}),
    ):
        status, answer = _post(api, actor, matter, command, **args)
        assert (status, answer["error"]) == (403, "permission_denied"), (command, answer)
    assert state(api.service, matter) == "triage"


def test_the_same_matter_without_a_listed_document_passes_triage(tmp_path) -> None:
    # The hold is the listed document and nothing else of that intake.
    api, matter = _opened_with(tmp_path, [])
    owner = _view(api, OWNER, matter)
    assert owner["version"]["scope_exclusions"] == []
    [triage] = [a for a in owner["allowed"] if a["command"] == "complete_triage"]
    assert [(e["name"], e["ok"]) for e in triage["evidence"]] == [
        (asked, True) for asked in TRIAGE_EVIDENCE
    ]
    _do(api, OWNER, matter, "complete_triage")
    assert state(api.service, matter) == "assignment"


def test_the_matter_owner_declines_a_matter_held_for_a_listed_document(tmp_path) -> None:
    api, matter = _opened_with(tmp_path, [ORDER_FORM])
    _held_in_triage(api, matter)
    reason = "The pilot does not check listed documents; send the draft alone."
    view = _do(api, OWNER, matter, "decline", reason=reason)
    assert (view["matter"]["state"], view["matter"]["closed_outcome"]) == (
        "declined",
        "declined_by_legal",
    )
    told = _view(api, REQUESTER, matter)["requester_status"]
    assert (told["label"], told["explanation"]) == (
        "Closed: declined by legal",
        "Legal declined this request. The reason is below.",
    )
    assert told["closure"] == {"reason": reason, "original_matter_id": None}
    # A declined matter is reported rejected, also where an exclusion held it (ADR 0010).
    contract = control_contract(view, api.service.history(OWNER, matter)["events"])
    assert contract["review_state"] == "rejected"


def test_the_requester_withdraws_a_matter_held_for_a_listed_document(tmp_path) -> None:
    api, matter = _opened_with(tmp_path, [ORDER_FORM])
    _held_in_triage(api, matter)
    _do(api, REQUESTER, matter, "withdraw", note="The order form has to stay in the file.")
    assert state(api.service, matter) == "closed"
    assert _told(api, matter) == (
        "Closed: withdrawn without delivery",
        "This request is closed.",
    )


def test_an_amendment_that_removes_the_listed_document_lifts_the_hold(tmp_path) -> None:
    api, matter = _opened_with(tmp_path, [ORDER_FORM])
    service = api.service
    _held_in_triage(api, matter)
    _do(
        api,
        REQUESTER,
        matter,
        "amend_matter",
        reason="The order form is not part of this review.",
        matter_fields={"documents": []},
    )
    # The amendment makes version 2 and leaves the matter in triage, where it now passes.
    owner = _view(api, OWNER, matter)
    assert (owner["matter"]["state"], owner["matter"]["current_version"]) == ("triage", 2)
    assert owner["version"]["scope_exclusions"] == []
    assert owner["assessment"]["document_verifications"] == []
    assert _told(api, matter)[0] == "Received by legal"
    _do(api, OWNER, matter, "complete_triage")
    assert state(service, matter) == "assignment"
    assert _told(api, matter)[0] == "Received by legal"

    # From there the matter is reviewed, approved and delivered as any other.
    _do(api, OWNER, matter, "assign", role="final_approver", assignee_id=APPROVER_LEAD)
    _do(api, OWNER, matter, "start_review")
    assert _told(api, matter)[0] == "In review"
    for rule in ("payment-terms", "audit-right"):
        _do(
            api,
            OWNER,
            matter,
            "decide_change",
            change_id=change_id(service, matter, rule),
            outcome="accepted",
            source_support_confirmed=True,
        )
    assert all(e["ok"] for e in _approve_in_the_room(api, APPROVER_LEAD, matter))
    _do(api, APPROVER_LEAD, matter, "approve", note=APPROVAL)
    assert _told(api, matter)[0] == "Approved"
    _do(api, OWNER, matter, "prepare_delivery")
    assert _told(api, matter)[0] == "Ready for you"
    contract = control_contract(_view(api, OWNER, matter), service.history(OWNER, matter)["events"])
    assert contract["review_state"] == "approved"


def test_a_matter_amended_in_triage_to_list_a_document_is_held(tmp_path) -> None:
    # The first scripted matter passes triage as it is. Amended there to list a document, it
    # no longer does.
    service = make_service(tmp_path, clock=_StepClock())
    api = PilotApi(service)
    matter = run_until(service, "routine", "A02")
    owner = _view(api, OWNER, matter)
    assert (owner["matter"]["state"], owner["version"]["scope_exclusions"]) == ("triage", [])
    _do(
        api,
        REQUESTER,
        matter,
        "amend_matter",
        reason="The order form belongs to the matter file.",
        matter_fields={"documents": [ORDER_FORM]},
    )
    assert _view(api, OWNER, matter)["matter"]["current_version"] == 2
    _held_in_triage(api, matter)


def test_a_matter_amended_in_review_to_list_a_document_is_held_and_not_approved(
    tmp_path,
) -> None:
    api, matter = _in_review_after(tmp_path, {"matter_fields": {"documents": [ORDER_FORM]}})
    service = api.service
    owner = _view(api, OWNER, matter)
    # The fact is in the assessment of the version since the version was built, and since
    # 2026-12-07 the version is outside the charter for it.
    records = owner["assessment"]["document_verifications"]
    assert [(r["document_id"], r["status"]) for r in records] == [("order_form", "not_checked")]
    assert owner["version"]["scope_exclusions"] == [LISTED]
    # `approve` names the exclusion, and the document as it did before.
    _refused_for(
        api, matter, "pilot_scope_met", LISTED, also={"listed_documents_checked": UNCHECKED}
    )
    # The matter is held as the other exclusions hold one: the export gate holds a package
    # on it, the shared contract reports it blocked, and its requester reads "In review".
    [blockers] = [
        c for c in owner["eligibility"]["checks"] if c["check_id"] == "no_unresolved_blockers"
    ]
    assert blockers["detail"] == f"unresolved: hold: {LISTED}"
    contract = control_contract(owner, service.history(OWNER, matter)["events"])
    assert contract["review_state"] == "blocked"
    assert contract["approval_gate"]["export_allowed"] is False
    assert _told(api, matter) == ("In review", "Reviewers are working on the customer's draft.")

    # The way out is a version that lists no such document, and then the approval is given
    # and a package is prepared from it.
    _do(
        api,
        OWNER,
        matter,
        "amend_matter",
        reason="The order form is not part of this review.",
        matter_fields={"documents": []},
    )
    assert _view(api, OWNER, matter)["version"]["scope_exclusions"] == []
    _do(api, OWNER, matter, "resume_review")
    assert all(e["ok"] for e in _approve_in_the_room(api, APPROVER_GC, matter))
    view = _do(api, APPROVER_GC, matter, "approve", note=APPROVAL)
    assert view["assessment"]["export_allowed"] is True
    _do(api, OWNER, matter, "prepare_delivery")
    assert state(service, matter) == "ready_for_delivery"


def test_triage_holds_a_matter_whose_version_was_built_before_2026_12_07(tmp_path) -> None:
    # A store written before that day can hold a matter that lists a document and has not
    # left triage. Its version stores no exclusion for the document. Until 2026-12-08 only
    # the stored exclusions were asked: the room showed `pilot_scope_met` as met under the
    # requirement that the intake lists no matter document, and `complete_triage` passed.
    # The exclusion is now asked of the intake as well, so triage holds the matter as it
    # holds one opened today, and the stored version stays as it was built.
    with listing_as_until_2026_12_07():
        api, matter = _opened_with(tmp_path, [ORDER_FORM])
    assert stored_scope_exclusions(api.service, matter) == []
    _held_in_triage(api, matter)
    assert stored_scope_exclusions(api.service, matter) == []
    # The way out is the one of a matter opened today: a version that lists no document.
    _do(
        api,
        REQUESTER,
        matter,
        "amend_matter",
        reason="The order form is not part of this review.",
        matter_fields={"documents": []},
    )
    assert _view(api, OWNER, matter)["version"]["scope_exclusions"] == []
    _do(api, OWNER, matter, "complete_triage")
    assert state(api.service, matter) == "assignment"


def test_a_matter_that_passed_triage_before_2026_12_07_is_held_where_it_is(tmp_path) -> None:
    # A store written before that day can also hold a matter that lists a document and
    # passed triage. Nothing moves it back, and its review goes on. It is held as a matter
    # amended after triage to list a document is held: the view names the exclusion, the
    # export gate holds a package on it, the shared contract reports it blocked and
    # `approve` fails both pieces of evidence. Until 2026-12-08 only the stored exclusions
    # were asked, so `approve` failed `listed_documents_checked` alone beside a
    # `pilot_scope_met` that was shown as met, and the contract reported `pending_review`.
    with listing_as_until_2026_12_07():
        api, matter = _opened_with(tmp_path, [ORDER_FORM])
        _do(api, OWNER, matter, "complete_triage")
    service = api.service
    assert state(service, matter) == "assignment"
    assert stored_scope_exclusions(service, matter) == []
    _do(api, OWNER, matter, "assign", role="final_approver", assignee_id=APPROVER_GC)
    _do(api, OWNER, matter, "start_review")
    for rule in ("payment-terms", "audit-right"):
        _do(
            api,
            OWNER,
            matter,
            "decide_change",
            change_id=change_id(service, matter, rule),
            outcome="accepted",
            source_support_confirmed=True,
        )
    owner = _view(api, OWNER, matter)
    assert (owner["matter"]["state"], owner["matter"]["current_version"]) == ("review", 1)
    assert owner["version"]["scope_exclusions"] == [LISTED]
    [blockers] = [
        c for c in owner["eligibility"]["checks"] if c["check_id"] == "no_unresolved_blockers"
    ]
    assert blockers["detail"] == f"unresolved: hold: {LISTED}"
    _refused_for(
        api, matter, "pilot_scope_met", LISTED, also={"listed_documents_checked": UNCHECKED}
    )
    contract = control_contract(_view(api, OWNER, matter), service.history(OWNER, matter)["events"])
    assert contract["review_state"] == "blocked"
    assert _told(api, matter) == ("In review", "Reviewers are working on the customer's draft.")
    # Nothing was written for it: the stored version is as it was built.
    assert stored_scope_exclusions(service, matter) == []
    # Its next version is built today, with the exclusion stored.
    _do(
        api,
        OWNER,
        matter,
        "amend_matter",
        reason="The signature date moved by a week.",
        facts={"signature_target_date": "2026-09-25"},
    )
    assert stored_scope_exclusions(service, matter) == [LISTED]
    assert _view(api, OWNER, matter)["version"]["scope_exclusions"] == [LISTED]


@pytest.mark.parametrize(
    ("last_step", "before"),
    [
        pytest.param("A05", "assignment", id="in assignment"),
        pytest.param("A10", "review", id="in review"),
        pytest.param("A11", "approved", id="approved"),
        pytest.param("A12", "ready_for_delivery", id="ready for delivery"),
    ],
)
def test_an_amendment_after_triage_that_lists_a_document_holds_the_matter_in_revised(
    tmp_path, last_step: str, before: str
) -> None:
    # From every state after triage the amendment makes a version outside the charter and
    # moves the matter to `revised`, as an amendment that brings in another exclusion does.
    service = make_service(tmp_path, clock=_StepClock())
    api = PilotApi(service)
    matter = run_until(service, "routine", last_step)
    assert state(service, matter) == before
    _do(
        api,
        REQUESTER,
        matter,
        "amend_matter",
        reason="The order form belongs to the matter file.",
        matter_fields={"documents": [ORDER_FORM]},
    )
    owner = _view(api, OWNER, matter)
    assert (owner["matter"]["state"], owner["matter"]["current_version"]) == ("revised", 2)
    assert owner["version"]["scope_exclusions"] == [LISTED]
    assert owner["package"]["may_open"] is False
    [blockers] = [
        c for c in owner["eligibility"]["checks"] if c["check_id"] == "no_unresolved_blockers"
    ]
    assert blockers["detail"] == f"unresolved: hold: {LISTED}"
    contract = control_contract(owner, service.history(OWNER, matter)["events"])
    assert contract["review_state"] == "blocked"
    assert contract["approval_gate"]["export_allowed"] is False
    # The requester reads the ordinary status of a matter that is with legal, and no cause.
    assert _told(api, matter) == ("In review", "Reviewers are working on the customer's draft.")
    told = _view(api, REQUESTER, matter)
    assert LISTED not in str(told) and "scope_exclusions" not in str(told)
    # Their matter list says the same.
    status, listed, _ = api.handle("GET", "/pilot/api/matters", {"X-Pilot-Actor": REQUESTER})
    assert status == 200
    [entry] = [m for m in listed["matters"] if m["matter_id"] == matter]
    assert (entry["state"], entry["requester_status_label"]) == ("revised", "In review")


def test_a_listed_document_is_counted_beside_the_other_exclusions(tmp_path) -> None:
    # The third scripted matter is held in triage by one charter exclusion, a blocked source
    # and a missing decision authority. Amended to list a document, it counts two
    # exclusions, and `complete_triage` names both under the one piece of evidence.
    uncapped = "a request for uncapped liability is outside the pilot"
    service = make_service(tmp_path, clock=_StepClock())
    api = PilotApi(service)
    matter = run_until(service, "blocked", "C02")
    assert _view(api, OWNER, matter)["version"]["scope_exclusions"] == [uncapped]
    _do(
        api,
        REQUESTER,
        matter,
        "amend_matter",
        reason="The order form belongs to the matter file.",
        matter_fields={"documents": [ORDER_FORM]},
    )
    assert _view(api, OWNER, matter)["version"]["scope_exclusions"] == [uncapped, LISTED]
    status, answer = _post(api, OWNER, matter, "complete_triage")
    assert (status, answer["error"]) == (409, "transition_blocked")
    failing = {e["name"]: e["detail"] for e in answer["evidence"] if not e["ok"]}
    assert sorted(failing) == ["decision_authority_agreed", "pilot_scope_met", "sources_usable"]
    assert failing["pilot_scope_met"] == f"{uncapped}; {LISTED}"

    # Taking the other exclusion away leaves the listed document, which holds the matter
    # alone, and taking the document away as well lets it leave triage.
    _do(
        api,
        REQUESTER,
        matter,
        "amend_matter",
        reason="Remove the restricted source and the uncapped request.",
        matter_fields={"source_refs": ["synthetic:customer-draft-msa-blocked"]},
        routing_fields={"uncapped_liability": False},
        decision_authority="General Counsel",
    )
    assert _view(api, OWNER, matter)["version"]["scope_exclusions"] == [LISTED]
    status, answer = _post(api, OWNER, matter, "complete_triage")
    assert (status, answer["error"]) == (409, "transition_blocked")
    assert answer["message"] == (
        f"complete_triage refused; missing evidence: pilot_scope_met: {LISTED}"
    )
    _do(
        api,
        REQUESTER,
        matter,
        "amend_matter",
        reason="The order form is not part of this review.",
        matter_fields={"documents": []},
    )
    assert _view(api, OWNER, matter)["version"]["scope_exclusions"] == []
    _do(api, OWNER, matter, "complete_triage")
    assert state(service, matter) == "assignment"


def test_the_exclusion_is_worded_like_the_others_and_stands_after_them() -> None:
    assert LISTED_DOCUMENT_EXCLUSION == LISTED
    script = scenario("routine")

    def exclusions(**changed: Any) -> list[str]:
        data = copy.deepcopy(script["intake"])
        data["matter"]["documents"] = changed.pop("documents", [])
        intake = PilotIntake.model_validate({**data, **changed})
        return pilot_scope_exclusions(route("PM-X", intake), intake)

    assert exclusions() == []
    assert exclusions(documents=[ORDER_FORM]) == [LISTED]
    # Every exclusion the pilot knows for a commercial contract the parent keeps in-house,
    # each in the words the room, the gate and the refusal show, the new one last.
    assert exclusions(
        documents=[ORDER_FORM],
        value_band=">1m",
        uncapped_liability=True,
        personal_data=True,
        non_eea_transfer=True,
    ) == [
        "contract value above EUR 1m needs a board note and is outside the pilot",
        "a request for uncapped liability is outside the pilot",
        "a transfer of personal data outside the EEA is outside the pilot",
        LISTED,
    ]
    # The one place that words it; the service takes the function from there.
    assert parent_bridge.pilot_scope_exclusions is pilot_scope_exclusions


def test_no_script_lists_a_matter_document() -> None:
    # The three scripts and the dated rehearsal stay as they are because none of them lists
    # a matter document, at intake or by an amendment.
    for name in ("routine", "specialist-revision", "blocked"):
        script = scenario(name)
        assert not script["intake"]["matter"].get("documents"), name
        for step in script["steps"]:
            fields = (step.get("args") or {}).get("matter_fields") or {}
            assert "documents" not in fields, (name, step.get("id"))


@pytest.mark.parametrize("listed", [[], [ORDER_FORM]], ids=["no document", "an unchecked one"])
def test_the_evidence_is_the_rule_the_review_decision_applies(tmp_path, listed) -> None:
    # `approve` asks before the approval what the approval itself decides when it is
    # applied: whether it allows export over the documents the intake lists. Given as it was
    # until 2026-11-30, the approval allows export exactly where the evidence passes.
    amendment: dict[str, Any] = {"facts": {"signature_target_date": "2026-12-15"}}
    if listed:
        amendment = {"matter_fields": {"documents": listed}}
    api, matter = _in_review_after(tmp_path, amendment)
    service = api.service
    [asked] = [
        e
        for e in _approve_in_the_room(api, APPROVER_GC, matter)
        if e["name"] == "listed_documents_checked"
    ]
    with service.store.reading() as connection:
        body, _ = service._version(connection, matter, 2)
    assert asked["ok"] is (not unverified_documents(body.assessment)) is (not listed)

    with approving_as_until_2026_11_30():
        view = _do(api, APPROVER_GC, matter, "approve", note=APPROVAL)
    assert view["assessment"]["review_state"] == "approved"
    assert view["assessment"]["export_allowed"] is asked["ok"]
    [approved] = [
        c for c in view["eligibility"]["checks"] if c["check_id"] == "assessment_approved"
    ]
    assert (approved["status"] == "pass") is asked["ok"]


# -- the transition table --------------------------------------------------------------

# Every transition and the evidence it names. Only `approve` changed on 2026-11-30. The
# triage hold of 2026-12-07 changed none: it is one more exclusion under `pilot_scope_met`.
# `reopen_review` was added on the same day, from the two approved states
# (test_pilot_reopen_review.py).
TABLE = {
    ("intake", "submit_intake"): ("intake_complete",),
    ("triage", "complete_triage"): (
        "assessment_current",
        "sources_usable",
        "pilot_scope_met",
        "decision_authority_agreed",
    ),
    ("triage", "decline"): ("closure_reason_recorded",),
    ("triage", "mark_duplicate"): ("duplicate_original_visible", "closure_reason_recorded"),
    ("assignment", "start_review"): ("reviewers_available",),
    ("review", "request_revision"): ("revision_reason_recorded",),
    ("review", "approve"): APPROVE_EVIDENCE,
    ("revision_requested", "submit_revision"): ("revision_addressed",),
    ("revised", "resume_review"): ("assessment_current",),
    ("approved", "request_revision"): ("revision_reason_recorded",),
    ("approved", "reopen_review"): ("reopening_reason_recorded",),
    ("approved", "prepare_delivery"): ("export_gate_passes",),
    ("ready_for_delivery", "request_revision"): ("revision_reason_recorded",),
    ("ready_for_delivery", "reopen_review"): ("reopening_reason_recorded",),
    ("ready_for_delivery", "accept_delivery"): ("delivery_manifest_current", "acceptance_recorded"),
}


def test_the_transition_table_names_the_scope_and_the_documents_for_approve_alone() -> None:
    assert {(t.source, t.command): t.evidence for t in TRANSITIONS} == TABLE
    approve = find_transition("review", "approve")
    assert approve is not None
    assert (approve.target, approve.roles, approve.evidence) == (
        "approved",
        ("final_approver",),
        APPROVE_EVIDENCE,
    )
    # What it asked before, with the two new pieces after the two on the version itself.
    assert tuple(e for e in APPROVE_EVIDENCE if e not in APPROVE_EVIDENCE_UNTIL_2026_11_30) == (
        "pilot_scope_met",
        "listed_documents_checked",
    )
    assert tuple(e for e in APPROVE_EVIDENCE if e in APPROVE_EVIDENCE_UNTIL_2026_11_30) == (
        APPROVE_EVIDENCE_UNTIL_2026_11_30
    )
    # Since 2026-12-07 the scope evidence also says what it asks of the intake.
    assert EVIDENCE["pilot_scope_met"] == (
        "The parent routing decision places the matter inside the pilot charter, and the "
        "intake lists no matter document."
    )
    assert EVIDENCE["listed_documents_checked"] == (
        "Every matter document the intake lists was checked against its recorded hash."
    )
    [row] = [r for r in describe_transitions() if r["command"] == "approve"]
    assert row == {
        "from": "review",
        "to": "approved",
        "command": "approve",
        "roles": ["final_approver"],
        "evidence": list(APPROVE_EVIDENCE),
    }
    # The helper that gives the table of a store written before leaves the table as it is.
    with approving_as_until_2026_11_30():
        earlier = find_transition("review", "approve")
        assert earlier is not None and earlier.evidence == APPROVE_EVIDENCE_UNTIL_2026_11_30
    assert state_machine.TRANSITIONS is TRANSITIONS


# -- the records -------------------------------------------------------------------------

DOCS = Path(__file__).resolve().parents[1] / "docs"
# The paragraph of the runbook's section 4 on what `approve` asks since 2026-11-30. The
# tests above run each sentence.
SECTION_4 = (
    "A final approval is refused where no delivery package could follow it.",
    "Since 2026-11-30 `approve` asks `pilot_scope_met`, which until then only "
    "`complete_triage` asked.",
    "An amendment after triage can bring a matter under a charter exclusion (a request for "
    "uncapped liability, a contract value above EUR 1m, a transfer of personal data outside "
    "the EEA and, since 2026-12-07, a listed matter document), and the export gate holds a "
    "package on the same exclusion.",
    "`approve` also asks `listed_documents_checked`.",
    "The pilot gives the assessment no folder to check a listed matter document in, so the "
    "record of such a document reads `not_checked`, and a final approval over it does not "
    "allow export.",
    "The approver reads the hold, or the document, as the failing evidence, in the room "
    "before the command and in its answer.",
    "The ways out are the ones that existed: `amend_matter` makes a version without the "
    "excluded input or the listed document, which the matter owner or the requester may run, "
    "or the matter is withdrawn.",
    "Change decisions, specialist sign-offs, comments, `request_revision` and `resume_review` "
    "stay open on such a matter, and the shared contract reports a matter under a scope hold "
    "as `blocked`, as before.",
    "Until 2026-11-30 such a matter was approved, and `prepare_delivery` was then refused "
    "until the matter was amended or withdrawn.",
    "The owner decided the change on 2026-11-25 (`docs/adr/0010-triage-verbs.md` in the "
    "parent repository, note of 2026-11-30).",
)
# The paragraph below it, on the triage hold of 2026-12-07 (the owner's decision of
# 2026-12-01), in full, with what is asked of an older version since 2026-12-08. The tests
# above run each sentence.
SECTION_4_TRIAGE = (
    "Triage holds a matter that lists a matter document.",
    "Since 2026-12-07 a listed matter document is a charter exclusion of its own, worded "
    f'"{LISTED}", and `pilot_scope_met` fails for a version that lists one.',
    "`complete_triage` refuses such a matter, and the matter owner reads the exclusion as the "
    "failing evidence, in the room before the command and in its answer.",
    "The matter owner can decline the matter with a reason, the requester can withdraw it, or "
    "the requester runs `amend_matter` with an empty list of documents, and the new version "
    "passes triage where nothing else holds it.",
    "A matter amended after triage to list a document moves to `revised` and is held as the "
    "other exclusions hold one, and `approve` then fails `pilot_scope_met` and "
    "`listed_documents_checked` together.",
    "The shared contract reports the matter as `blocked` while it is held.",
    'Its requester reads the stage of its state, "Received by legal" in triage and "In '
    'review" after an amendment that follows triage, and no cause.',
    "Until 2026-12-07 such a matter passed triage and assignment and was reviewed before its "
    "approval was refused.",
    "A version built before that day stores no exclusion for a document it lists.",
    "Since 2026-12-08 the exclusion is asked of the intake of such a version as well: triage "
    "holds its matter too, and a matter that had passed triage stays in its state and is held "
    "there as one amended to list a document is held.",
    "The owner decided the change on 2026-12-01 (`docs/adr/0010-triage-verbs.md` in the "
    "parent repository, notes of 2026-12-07 and 2026-12-08).",
)
REFUSED_ROW = "`approve` refused with `pilot_scope_met` or `listed_documents_checked`"
TRIAGE_ROW = f'`complete_triage` refused with `pilot_scope_met` and "{LISTED}"'


def test_the_runbook_says_what_approve_asks_and_how_a_refused_matter_gets_out() -> None:
    runbook = (DOCS / "pilot" / "RUNBOOK.md").read_text(encoding="utf-8")
    states = runbook.split("## 4. States, transitions and required evidence", 1)[1]
    states = states.split("\n## ", 1)[0]
    # The table: the row of `approve`, and the row of the new piece of evidence.
    asked = ", ".join(APPROVE_EVIDENCE)
    assert f"| review | approved | approve | final_approver | {asked} |" in states
    for name in ("pilot_scope_met", "listed_documents_checked"):
        assert f"| `{name}` | {EVIDENCE[name]} |" in states
    paragraphs = states.split("\n\n")
    [paragraph] = [p for p in paragraphs if p.startswith(SECTION_4[0])]
    assert paragraph == " ".join(SECTION_4)
    # The paragraph on the triage hold follows it, in full, and stands before the sentence
    # on what a refused command leaves behind.
    assert paragraphs[paragraphs.index(paragraph) + 1] == " ".join(SECTION_4_TRIAGE)
    assert paragraphs[paragraphs.index(paragraph) + 2].startswith(
        "A refused command changes nothing in the matter."
    )

    # The troubleshooting row: one row, in full, after the row on an approval that is
    # refused after a change and before the row on a refused `prepare_delivery`.
    rows = runbook.split("## 9. Recovery and troubleshooting", 1)[1].splitlines()
    [row] = [line for line in rows if line.startswith(f"| {REFUSED_ROW} |")]
    assert row == (
        f"| {REFUSED_ROW} | No delivery package could follow the approval, so it is not given "
        "(section 4). `pilot_scope_met` names the charter exclusion that an amendment brought "
        "the matter under, and `listed_documents_checked` names a listed matter document that "
        "was not checked against its recorded hash. Since 2026-12-07 a listed matter document "
        "is a charter exclusion too, so both fail for a matter that lists one. Another review "
        "does not help. "
        "`amend_matter` makes a version without the excluded input or the listed document, "
        "which the matter owner or the requester may run, and `resume_review` and the final "
        "approval follow. The only other way out is to withdraw the matter. Its requester "
        'reads "In review" meanwhile, as for every matter in review. |'
    )
    assert rows[rows.index(row) - 1].startswith("| Approval refused after a change |")
    assert rows[rows.index(row) + 1].startswith("| `prepare_delivery` refused |")
    # The row on the triage hold: one row, in full, below the row on a matter that will not
    # leave triage.
    [held] = [line for line in rows if line.startswith(f"| {TRIAGE_ROW} |")]
    assert held == (
        f"| {TRIAGE_ROW} | The request lists a matter document (section 4). The pilot is "
        "given no folder to check a listed document in, so a final approval over it would "
        "allow no delivery package, and since 2026-12-07 the matter does not leave triage. "
        "The requester runs `amend_matter` with an empty list of documents, and "
        "`complete_triage` then passes where nothing else holds the matter. Otherwise the "
        "matter owner declines the matter with a reason, or the requester withdraws it. Its "
        'requester reads "Received by legal" meanwhile, as for every matter in triage. |'
    )
    assert rows[rows.index(held) - 1].startswith("| A matter will not leave triage |")
    # The row on a lost comment still says what `approve` does not ask, and it is true.
    assert "`approve` does not ask the export gate and is not refused for this reason." in runbook
    assert "export_gate_passes" not in APPROVE_EVIDENCE


def test_the_api_guide_and_the_other_records_say_what_approve_refuses() -> None:
    guide = " ".join((DOCS / "API.md").read_text(encoding="utf-8").split())
    room = guide.split("## Pilot review-room API ", 1)[1].split(" ## ", 1)[0]
    place = 0
    for sentence in (
        "`approve` answers 409 `transition_blocked` for a matter from whose approval no "
        "package could be prepared.",
        "Since 2026-11-30 its evidence includes `pilot_scope_met` and "
        "`listed_documents_checked`.",
        "The first fails while a pilot scope hold applies, with the charter exclusion as its "
        "`detail`.",
        "The second fails while the intake lists a matter document that was not checked "
        "against its recorded hash, and its `detail` names the document.",
        "A reviewer's view lists both under `allowed`, in the evidence of `approve`, before "
        "the command is sent.",
        "A store written before that day can hold a matter that was approved in such a case.",
        "It stays `approved`, with the stage `in_review` for its requester, until it is "
        "amended, sent back with `request_revision` or withdrawn.",
        # The paragraph on the triage hold of 2026-12-07, in full.
        "`complete_triage` answers 409 `transition_blocked` for a matter that lists a matter "
        "document (`documents` in the `matter` of the intake).",
        "Since 2026-12-07 a listed matter document is a charter exclusion of the pilot, which "
        "is given no folder to check such a document in.",
        "A reviewer's view carries the exclusion in `version.scope_exclusions`, and "
        f'`pilot_scope_met` fails with it as its `detail`: "{LISTED}".',
        "`decline` and `withdraw` close such a matter, and `amend_matter` with "
        '`{"matter_fields": {"documents": []}}` makes a version that lists none.',
        "A matter amended after triage to list a document moves to `revised`, and `approve` "
        "then fails both `pilot_scope_met` and `listed_documents_checked`.",
        "A version built before that day stores no exclusion for a document it lists.",
        "Since 2026-12-08 the exclusion is asked of the intake of such a version as well, so "
        "`version.scope_exclusions` carries it and `complete_triage` and `approve` refuse that "
        "matter too.",
        "The owner decided the change on 2026-12-01.",
    ):
        assert sentence in room, sentence
        assert room.find(sentence, place) >= place, sentence
        place = room.find(sentence, place) + len(sentence)

    record = (DOCS / "pilot" / "CAPABILITY_RECORD.md").read_text(encoding="utf-8")
    [row] = [line for line in record.splitlines() if line.startswith("| State machine with ")]
    capability, modules, tests = (cell.strip() for cell in row.strip("|").split("|"))
    assert capability == (
        "State machine with roles and evidence per transition. A final approval also asks the "
        "pilot scope (`pilot_scope_met`) and the listed matter documents "
        "(`listed_documents_checked`), so a matter from whose approval no delivery package "
        "could be prepared is not approved. A listed matter document is a charter exclusion, "
        "so triage holds a matter that lists one"
    )
    assert modules == "`src/pilot/state_machine.py`, `src/pilot/service.py`"
    assert tests == "`tests/test_pilot_workflow.py`, `tests/test_pilot_approval_scope.py`"

    charter = (DOCS / "pilot" / "PILOT_CHARTER.md").read_text(encoding="utf-8")
    assert (
        "The software checks each condition at triage; the first four come from the parent "
        "operating system's rules. Since 2026-11-30 it checks `pilot_scope_met` again at the "
        "final approval, because an amendment after triage can change the inputs that "
        "condition reads. Since 2026-12-07 `pilot_scope_met` also holds a request that lists "
        "a matter document; the owner decided it on 2026-12-01."
    ) in charter
    # The table of eligible matters and the list of exclusions name the listed document:
    # the fifth condition, after the four that come from the parent rules, and one bullet.
    eligible = charter.split("### Eligible matters", 1)[1].split("### Exclusions", 1)[0]
    conditions = [line for line in eligible.splitlines() if line.startswith("| ")][2:]
    assert conditions[4] == "| The request lists no matter document | `pilot_scope_met` |"
    assert sum("`pilot_scope_met`" in line for line in conditions) == 4
    excluded = charter.split("### Exclusions", 1)[1].split("\n\n", 2)[1].splitlines()
    assert excluded[:5] == [
        "- Contract value above EUR 1m, or any matter the parent approval matrix sends to "
        "the board.",
        "- A request for uncapped supplier liability.",
        "- A transfer of personal data outside the EEA.",
        "- Any matter the parent rules refer to external counsel.",
        "- A request that lists a matter document. The pilot does not check listed "
        "documents, so a final approval over one would allow no delivery package.",
    ]

    said = " ".join((requester_status.__doc__ or "").split())
    assert (
        "Since 2026-11-30 ``approve`` refuses a matter in one of the last two cases, so only a "
        "store written before that day holds one (ADR 0010, note of 2026-11-30)."
    ) in said
