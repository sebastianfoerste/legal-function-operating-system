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
Everything here is synthetic.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from src.legal_ops import unverified_documents
from src.pilot import requester_status, state_machine
from src.pilot.api import PilotApi
from src.pilot.metrics import control_contract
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
    make_service,
    revision,
    run_until,
    state,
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


def _refused_for(api: PilotApi, matter: str, name: str, detail: str) -> None:
    """`approve` answers 409 with this one failing piece of evidence, and nothing changes."""

    before = _everything_but_the_refusals(api.service, matter)
    status, answer = _post(api, APPROVER_GC, matter, "approve", note=APPROVAL)
    assert (status, answer["error"]) == (409, "transition_blocked"), answer
    assert answer["message"] == f"approve refused; missing evidence: {name}: {detail}"
    assert [(e["name"], e["ok"]) for e in answer["evidence"]] == [
        (asked, asked != name) for asked in APPROVE_EVIDENCE
    ]
    [failing] = [e for e in answer["evidence"] if not e["ok"]]
    assert failing == {"name": name, "ok": False, "detail": detail, "requirement": EVIDENCE[name]}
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
        (asked, asked != name) for asked in APPROVE_EVIDENCE[:-1]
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


# -- a listed matter document that was not checked -------------------------------------


def test_a_matter_with_an_unchecked_listed_document_is_not_approved(tmp_path) -> None:
    api, matter = _in_review_after(tmp_path, {"matter_fields": {"documents": [ORDER_FORM]}})
    service = api.service
    owner = _view(api, OWNER, matter)
    # The fact is in the assessment of the version since the version was built.
    records = owner["assessment"]["document_verifications"]
    assert [(r["document_id"], r["status"]) for r in records] == [("order_form", "not_checked")]
    assert owner["version"]["scope_exclusions"] == []
    _refused_for(api, matter, "listed_documents_checked", UNCHECKED)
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
    _do(api, OWNER, matter, "resume_review")
    assert all(e["ok"] for e in _approve_in_the_room(api, APPROVER_GC, matter))
    view = _do(api, APPROVER_GC, matter, "approve", note=APPROVAL)
    assert view["assessment"]["export_allowed"] is True
    _do(api, OWNER, matter, "prepare_delivery")
    assert state(service, matter) == "ready_for_delivery"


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

# Every transition and the evidence it names. Only `approve` changed on 2026-11-30.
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
    ("approved", "prepare_delivery"): ("export_gate_passes",),
    ("ready_for_delivery", "request_revision"): ("revision_reason_recorded",),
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
    assert EVIDENCE["pilot_scope_met"] == (
        "The parent routing decision places the matter inside the pilot charter."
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
    "the EEA), and the export gate holds a package on the same exclusion.",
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
REFUSED_ROW = "`approve` refused with `pilot_scope_met` or `listed_documents_checked`"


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
    # It stands before the sentence on what a refused command leaves behind.
    assert paragraphs[paragraphs.index(paragraph) + 1].startswith(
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
        "was not checked against its recorded hash. Another review does not help. "
        "`amend_matter` makes a version without the excluded input or the listed document, "
        "which the matter owner or the requester may run, and `resume_review` and the final "
        "approval follow. The only other way out is to withdraw the matter. Its requester "
        'reads "In review" meanwhile, as for every matter in review. |'
    )
    assert rows[rows.index(row) - 1].startswith("| Approval refused after a change |")
    assert rows[rows.index(row) + 1].startswith("| `prepare_delivery` refused |")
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
        "could be prepared is not approved"
    )
    assert modules == "`src/pilot/state_machine.py`, `src/pilot/service.py`"
    assert tests == "`tests/test_pilot_workflow.py`, `tests/test_pilot_approval_scope.py`"

    charter = (DOCS / "pilot" / "PILOT_CHARTER.md").read_text(encoding="utf-8")
    assert (
        "The software checks each condition at triage; the first four come from the parent "
        "operating system's rules. Since 2026-11-30 it checks `pilot_scope_met` again at the "
        "final approval, because an amendment after triage can change the inputs that "
        "condition reads."
    ) in charter

    said = " ".join((requester_status.__doc__ or "").split())
    assert (
        "Since 2026-11-30 ``approve`` refuses a matter in one of the last two cases, so only a "
        "store written before that day holds one (ADR 0010, note of 2026-11-30)."
    ) in said
