"""HTTP-shaped entry point for the review room, free of sockets.

``PilotApi.handle`` takes a method, path, headers and JSON body and returns a
status and payload. The runtime server is a thin adapter around it, and tests call
it directly, so the same permission, staleness and gate checks apply whether a
request comes from the interface or from a script.
"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from pydantic import ValidationError

from src.export_gate import ExportBlockedError
from src.pilot.fixtures import build_synthetic_msa
from src.pilot.models import REQUIRED_FACTS, PilotIntake, required_fact_checklist
from src.pilot.onboarding import ONBOARDING_TASKS
from src.pilot.presence import PRESENCE_NOTICE, PresenceBoard
from src.pilot.review_room import REVIEW_ROOM_HTML
from src.pilot.scenario_runner import load_scenario, scenario_paths
from src.pilot.service import (
    IDENTITY_NOTICE,
    InvalidCommandError,
    PermissionDeniedError,
    PilotError,
    PilotService,
    StaleSubmissionError,
    Stamp,
    TransitionBlockedError,
)
from src.pilot.store import canonical

ACTOR_HEADER = "x-pilot-actor"
Response = tuple[int, Any, str]
JSON = "application/json; charset=utf-8"
HTML = "text/html; charset=utf-8"


def _error(status: int, code: str, message: str, **extra: Any) -> Response:
    return status, {"error": code, "message": message, **extra}, JSON


def _require_storable(body: Any) -> None:
    """Refuse a body that no file and no store can hold, wherever in it the fault is."""

    try:
        canonical(body).encode("utf-8")
    except UnicodeEncodeError as error:
        raise InvalidCommandError(
            "the request holds half of a character (an unpaired surrogate), which cannot be stored"
        ) from error


class PilotApi:
    def __init__(self, service: PilotService, presence: PresenceBoard | None = None) -> None:
        self.service = service
        # In memory only: presence never reaches the store, the event log or an export.
        self.presence = presence or PresenceBoard()

    def handle(
        self, method: str, path: str, headers: dict[str, str], body: dict[str, Any] | None = None
    ) -> Response:
        parts = [part for part in path.split("?")[0].strip("/").split("/") if part]
        actor_id = {key.lower(): value for key, value in headers.items()}.get(ACTOR_HEADER, "")
        try:
            _require_storable(body)
            return self._route(method.upper(), parts, actor_id.strip(), body or {})
        except StaleSubmissionError as error:
            return _error(
                error.status, error.code, str(error), current_revision=error.current_revision
            )
        except TransitionBlockedError as error:
            return _error(error.status, error.code, str(error), evidence=error.evidence)
        except ExportBlockedError as error:
            checks = [check.model_dump() for check in error.eligibility.checks]
            return _error(409, "export_blocked", str(error), checks=checks)
        except PilotError as error:
            return _error(error.status, error.code, str(error))
        except ValidationError as error:
            return _error(422, "invalid_command", str(error))
        except RecursionError:
            return _error(422, "invalid_command", "the request is nested too deeply")

    def _route(
        self, method: str, parts: list[str], actor_id: str, body: dict[str, Any]
    ) -> Response:
        if parts == ["pilot"] and method == "GET":
            return 200, REVIEW_ROOM_HTML, HTML
        if parts[:2] != ["pilot", "api"]:
            return _error(404, "not_found", "unknown pilot route")
        rest = parts[2:]
        if rest == ["actors"] and method == "GET":
            # Public on purpose: this list is a role picker, not a login.
            return (
                200,
                {
                    "identity_notice": IDENTITY_NOTICE,
                    "actors": [actor.model_dump() for actor in self.service.list_actors()],
                    "onboarding_tasks": {
                        role: [{"id": i, "task": t} for i, t in tasks]
                        for role, tasks in ONBOARDING_TASKS.items()
                    },
                    "scenarios": [
                        {
                            "scenario_id": s["scenario_id"],
                            "title": s["title"],
                            # Pre-fills the intake form, so a gap shows before submission.
                            "required_facts": required_fact_checklist(s["intake"].get("facts", {})),
                        }
                        for s in map(load_scenario, scenario_paths())
                    ],
                },
                JSON,
            )
        if not actor_id:
            return _error(
                401, "actor_required", f"send the {ACTOR_HEADER} header. {IDENTITY_NOTICE}"
            )
        if rest == ["matters"] and method == "GET":
            return 200, {"matters": self.service.list_matters(actor_id)}, JSON
        if rest == ["matters"] and method == "POST":
            return 201, self._create(actor_id, body), JSON
        if len(rest) >= 2 and rest[0] == "matters":
            matter_id = rest[1]
            tail = rest[2:]
            if not tail and method == "GET":
                view = self.service.view_matter(actor_id, matter_id)
                return 200, self._with_presence(matter_id, view), JSON
            if tail == ["history"] and method == "GET":
                return 200, self.service.history(actor_id, matter_id), JSON
            if tail == ["package"] and method == "GET":
                return 200, self._package(actor_id, matter_id), HTML
            if tail == ["commands"] and method == "POST":
                view = self._command(actor_id, matter_id, body)
                return 200, self._with_presence(matter_id, view), JSON
            if tail == ["presence"] and method == "POST":
                return 200, self._check_in(actor_id, matter_id, body), JSON
        return _error(404, "not_found", "unknown pilot route")

    def _create(self, actor_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Open a matter from a synthetic scenario fixture or from a supplied intake."""

        scenario_id = body.get("scenario_id")
        if scenario_id:
            scenario = next(
                (
                    s
                    for s in map(load_scenario, scenario_paths())
                    if s["scenario_id"] == scenario_id
                ),
                None,
            )
            if scenario is None:
                raise PilotError(f"unknown scenario {scenario_id}")
            data = scenario["intake"]
            facts = body.get("facts")
            if facts is not None:
                # The intake form may complete or correct the scenario's required facts
                # before the first version exists; nothing else is taken from the page.
                if not isinstance(facts, dict) or not all(
                    key in REQUIRED_FACTS and isinstance(value, str) for key, value in facts.items()
                ):
                    raise PilotError("facts must map required fact names to text")
                data = {**data, "facts": {**data.get("facts", {}), **facts}}
            intake = PilotIntake.model_validate(data)
            name, document = (
                scenario["document_name"],
                build_synthetic_msa(scenario["document_variant"]),
            )
        else:
            intake = PilotIntake.model_validate(body.get("intake"))
            name = str(body.get("document_name") or "customer-draft.docx")
            try:
                document = base64.b64decode(str(body.get("document_base64") or ""), validate=True)
            except (binascii.Error, ValueError) as error:
                raise PilotError("document_base64 is not valid base64") from error
        return self.service.create_matter(
            actor_id,
            intake,
            name,
            document,
            # Given as it was sent: the service refuses an id that is not one a new
            # matter may have, a value that is not text among them, and makes the id
            # where none or an empty one is given.
            matter_id=body.get("matter_id"),
            stamp=Stamp(effort_minutes=_effort(body)),
        )

    def _command(self, actor_id: str, matter_id: str, body: dict[str, Any]) -> dict[str, Any]:
        command = body.get("command")
        revision = body.get("expected_revision")
        # A command without arguments may leave ``args`` out or send null. Anything else
        # that is no object is refused, an empty list as well, and so is true or false
        # as the revision, which Python would take for 1 or 0.
        args = {} if body.get("args") is None else body["args"]
        if (
            not isinstance(command, str)
            or not isinstance(revision, int)
            or isinstance(revision, bool)
            or not isinstance(args, dict)
        ):
            raise PilotError("a command needs: command, expected_revision (integer) and args")
        # Scripted fixture time is never accepted from the interface.
        return self.service.execute(
            actor_id, matter_id, command, revision, args, Stamp(effort_minutes=_effort(body))
        )

    def _with_presence(self, matter_id: str, view: dict[str, Any]) -> dict[str, Any]:
        """Note the reviewer as present and add who else is. Requester views are untouched."""

        if view.get("view") != "review_room":
            return view
        actor, revision = view["actor"], int(view["matter"]["revision"])
        self.presence.seen(
            matter_id, actor["actor_id"], actor["display_name"], actor["role"], revision
        )
        return {
            **view,
            "also_open_by": self.presence.others(matter_id, actor["actor_id"], revision),
            "presence_notice": PRESENCE_NOTICE,
        }

    def _check_in(self, actor_id: str, matter_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """An open review room checks in with the revision it loaded; nothing is stored."""

        actor, current = self.service.reader(actor_id, matter_id)
        if actor.role == "business_requester":
            raise PermissionDeniedError("presence is shown to reviewers only")
        revision = body.get("revision")
        if (
            not isinstance(revision, int)
            or isinstance(revision, bool)
            or not 0 <= revision <= current
        ):
            raise PilotError("presence needs the revision you loaded (an integer)")
        self.presence.seen(matter_id, actor.actor_id, actor.display_name, actor.role, revision)
        return {
            # "behind" is relative to the revision this viewer loaded, not the latest one;
            # current_revision tells the room whether the viewer is behind.
            "also_open_by": self.presence.others(matter_id, actor.actor_id, revision),
            "current_revision": current,
            "window_seconds": self.presence.window_seconds,
            "presence_notice": PRESENCE_NOTICE,
        }

    def _package(self, actor_id: str, matter_id: str) -> str:
        """The approved customer package, served only while its delivery stands.

        The service decides that, with the rule it also reports in the matter view; a
        stored manifest alone opens nothing.
        """

        return self.service.package_file(actor_id, matter_id).read_text(encoding="utf-8")


def _effort(body: dict[str, Any]) -> int | None:
    """The minutes of effort a body declares: an integer from 0 to 1440, or nothing.

    Any other value is left out and the request is served without it. True and false are
    such values, although Python counts them as 1 and 0: the event is hashed over the
    value as it is given and the store keeps an integer, so a boolean recorded here broke
    the event chain of the matter for good.
    """

    minutes = body.get("effort_minutes")
    if isinstance(minutes, bool) or not isinstance(minutes, int):
        return None
    return minutes if 0 <= minutes <= 24 * 60 else None


def encode(payload: Any) -> bytes:
    if isinstance(payload, str):
        return payload.encode("utf-8")
    return json.dumps(payload, indent=2, default=str).encode("utf-8")
