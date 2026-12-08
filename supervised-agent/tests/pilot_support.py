"""Shared helpers for the pilot tests. Everything here is synthetic."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

from src.pilot import service as service_module
from src.pilot import state_machine
from src.pilot.parent_bridge import LISTED_DOCUMENT_EXCLUSION
from src.pilot.scenario_runner import (
    ScenarioRunner,
    all_task_ids,
    load_scenario,
    scenario_paths,
    seed_actors,
)
from src.pilot.service import PilotService
from src.pilot.store import Clock, PilotStore

OWNER = "syn-owner-legalops"
OTHER_OWNER = "syn-owner-second"
REQUESTER = "syn-requester-revops"
SPECIALIST = "syn-specialist-privacy"
APPROVER_LEAD = "syn-approver-lead"
APPROVER_GC = "syn-approver-gc"


def make_service(
    tmp_path: Path, *, onboard_specialist: bool = False, clock: Clock | None = None
) -> PilotService:
    service = PilotService(
        PilotStore(tmp_path / "pilot.sqlite3"), clock=clock, export_root=tmp_path / "exports"
    )
    seed_actors(service)
    if onboard_specialist:
        service.complete_onboarding(SPECIALIST, all_task_ids("specialist_reviewer"))
    return service


def scenario(scenario_id: str) -> dict[str, Any]:
    return next(s for s in map(load_scenario, scenario_paths()) if s["scenario_id"] == scenario_id)


def run_until(service: PilotService, scenario_id: str, last_step: str) -> str:
    """Run a scenario script up to and including ``last_step``; return the matter id."""

    script = scenario(scenario_id)
    runner = ScenarioRunner(service)
    for step in script["steps"]:
        if step.get("restart"):
            continue
        record = runner.run_step(script, step)
        assert record["passed"], record
        if step.get("id") == last_step:
            return script["matter_id"]
    raise AssertionError(f"scenario {scenario_id} has no step {last_step}")


def revision(service: PilotService, matter_id: str) -> int:
    with service.store.reading() as connection:
        return int(service._matter(connection, matter_id)["revision"])


def state(service: PilotService, matter_id: str) -> str:
    with service.store.reading() as connection:
        return str(service._matter(connection, matter_id)["state"])


def change_id(service: PilotService, matter_id: str, rule_id: str) -> str:
    with service.store.reading() as connection:
        matter = service._matter(connection, matter_id)
        changes = service._changes(connection, matter_id, matter["current_version"])
    return next(change.id for change in changes if change.rule_id == rule_id)


def event_types(service: PilotService, matter_id: str) -> list[str]:
    with service.store.reading() as connection:
        rows = connection.execute(
            "SELECT event_type FROM events WHERE matter_id = ? ORDER BY seq", (matter_id,)
        ).fetchall()
    return [row["event_type"] for row in rows]


# What `approve` asked until 2026-11-30. Since that day it also asks the pilot scope and the
# listed matter documents, so that no matter is approved that could get no package.
APPROVE_EVIDENCE_UNTIL_2026_11_30 = (
    "assessment_current",
    "sources_usable",
    "changes_decided",
    "no_open_blockers",
    "specialist_signoffs_current",
    "approver_authorised",
)


@contextmanager
def approving_as_until_2026_11_30() -> Iterator[None]:
    """Inside, `approve` asks only what it asked until 2026-11-30.

    For the rows of a store written before that day: a matter approved under a pilot scope
    hold or with an unchecked listed matter document. The handler of `approve` writes what
    it wrote then; only the evidence the transition names differs, so the transition table
    is put back as it was for the time of the call and restored afterwards.
    """

    table = state_machine.TRANSITIONS
    state_machine.TRANSITIONS = tuple(
        replace(t, evidence=APPROVE_EVIDENCE_UNTIL_2026_11_30) if t.command == "approve" else t
        for t in table
    )
    try:
        yield
    finally:
        state_machine.TRANSITIONS = table


@contextmanager
def opening_as_until_2026_12_01() -> Iterator[None]:
    """Inside, a matter is opened under any id, as it was until 2026-12-01.

    For the rows of a store written before that day: a matter whose id is not one a new
    matter may have, such as ``..`` or an id with a slash. `create_matter` writes what it
    wrote then; only the question it asks of the id is put aside for the time of the call
    and restored afterwards. The export guard is not touched.
    """

    rule = service_module.new_matter_id_problem
    service_module.new_matter_id_problem = lambda matter_id: None
    try:
        yield
    finally:
        service_module.new_matter_id_problem = rule


@contextmanager
def listing_as_until_2026_12_07() -> Iterator[None]:
    """Inside, a matter that lists a matter document is built and asked as until 2026-12-07.

    For the rows of a store written before that day: a matter that lists a matter document
    and passed triage, or was amended to list one, with no charter exclusion stored for it
    in its version. A version is built as it was built then, and the exclusions of a
    version are the stored ones, as they were asked then. Only the exclusion of a listed
    document is left out, where a version is built and where its exclusions are asked, for
    the time of the call. Both are restored afterwards, and then the exclusion is asked of
    the intake of such a version as well (`PilotService._scope_exclusions`).
    """

    rule = service_module.pilot_scope_exclusions

    def as_before(routing: Any, intake: Any) -> list[str]:
        return [e for e in rule(routing, intake) if e != LISTED_DOCUMENT_EXCLUSION]

    def stored(body: Any) -> list[str]:
        return list(body.scope_exclusions)

    service_module.pilot_scope_exclusions = as_before
    try:
        with mock.patch.object(PilotService, "_scope_exclusions", staticmethod(stored)):
            yield
    finally:
        service_module.pilot_scope_exclusions = rule


def stored_scope_exclusions(service: PilotService, matter_id: str) -> list[str]:
    """The exclusions stored with the current version of a matter, read from the store."""

    with service.store.reading() as connection:
        version = service._matter(connection, matter_id)["current_version"]
        body, _ = service._version(connection, matter_id, version)
    return list(body.scope_exclusions)
