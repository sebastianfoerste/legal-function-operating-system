"""Application layer for the pilot workflow.

Every review-room action, CLI step and scenario step goes through
``PilotService``. Each command runs in one database transaction: load the matter,
compare the caller's ``expected_revision``, check the simulated role and the
assignment, evaluate the evidence the state machine demands, write, append a
hash-chained event and bump the revision.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import sqlite3
import time
import unicodedata
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, Field, ValidationError

from models import LegalOpsAssessment, ReviewDecision
from src.docx_redline import (
    DocumentIndex,
    UnsupportedDocumentError,
    has_non_xml_char,
    index_docx,
)
from src.export_gate import (
    ExportBlockedError,
    ExportContext,
    ExportEligibility,
    ExportKind,
    RequiredDecision,
    StatefulContext,
    evaluate_export_eligibility,
)
from src.legal_ops import apply_review_decision, assess_matter, unverified_documents
from src.pilot import deliverable
from src.pilot.models import (
    DELIVERABLE_SECTIONS,
    REQUIRED_FACTS,
    SIGNATURE_DATE,
    SYSTEM_ACTOR_ID,
    Actor,
    Comment,
    CommentResponse,
    Finding,
    ParentRouting,
    PilotIntake,
    Role,
    required_fact_checklist,
    signature_date_problem,
)
from src.pilot.onboarding import missing_tasks
from src.pilot.parent_bridge import (
    LISTED_DOCUMENT_EXCLUSION,
    pilot_scope_exclusions,
    required_approval_tier,
    route,
    tier_covers,
)
from src.pilot.policy import is_substantive_change
from src.pilot.requester_status import requester_status
from src.pilot.snooze import (
    SNOOZE_MAX_DAYS,
    active_snooze,
    latest_snooze,
    matter_clock,
    parse_time,
    utc_text,
)
from src.pilot.state_machine import (
    EVIDENCE,
    REASSESSMENT_SOURCES,
    TERMINAL_STATES,
    TRIAGE_CLAIM_COMMANDS,
    WITHDRAWAL_ROLES,
    allowed_commands,
    find_transition,
)
from src.pilot.store import Clock, PilotStore, SystemClock, canonical
from src.pilot.timeline import build_timeline, load_payload, payload_object, stored_text
from src.pilot.timing import matter_timing
from src.playbook import DocumentChange, Playbook, load_playbook, propose_changes
from src.source_verification import verify_source_ref, verify_source_refs

IDENTITY_NOTICE = (
    "Simulated local roles. Selecting an actor is not authentication; do not use for "
    "practitioner work until the identity controls in docs/pilot/IDENTITY_CONTROLS.md exist."
)
REVIEW_ROLES: tuple[Role, ...] = ("matter_owner", "specialist_reviewer", "final_approver")
COMMENT_STATES = frozenset(
    {"review", "revision_requested", "revised", "approved", "ready_for_delivery"}
)
DECISION_STATES = frozenset({"review", "revision_requested"})
# Why no package may be opened. The package route answers with these sentences and the
# review room shows them, so the two cannot differ.
NO_PACKAGE = "no approved delivery package exists for this matter"
PACKAGE_WITHDRAWN = (
    "The package prepared earlier is no longer approved: the matter was withdrawn without "
    "delivery."
)
PACKAGE_CHANGED = (
    "The package prepared earlier is no longer approved: the matter changed after it was "
    "prepared."
)
# Said where the matter left the delivery of that package by ``reopen_review``: nothing in
# the matter has to have changed (``PilotService._left_by_reopening``).
PACKAGE_REVIEW_REOPENED = (
    "The package prepared earlier is no longer approved: the review was reopened after it was "
    "prepared."
)
# Said where the service cannot say that the matter changed after the package was prepared
# (``PilotService._why_the_delivery_ended``). It names no cause.
PACKAGE_NOT_APPROVED_NOW = (
    "The package prepared earlier is no longer approved as the matter stands now."
)
PACKAGE_NOT_THE_ACCEPTED_ONE = (
    "The package stored for this matter cannot be opened: it is not the package whose "
    "delivery was accepted."
)
# The page of a delivery package that the package route serves.
PACKAGE_PAGE = "customer-package.html"
# What the id of a new matter has to be. The id is the first part of the folder the exports
# of the matter are written into (``PilotService._export_folder``), so it is one folder
# name, and one that is the same folder on every file system the pilot runs on and its
# back-up is copied to. That asks more than ``is_one_folder_name``: no separator of another
# platform (a backslash, a colon), no space, no control character, no letter outside A to
# Z, which a file system can store in two forms, no dot at the end, which some drop, no
# dot or hyphen at the start, and a length well inside what a folder name can have.
MATTER_ID_RULE = (
    "a matter id is one folder name of 1 to 64 characters, made of the letters A to Z and a "
    "to z, the digits, the hyphen, the underscore and the dot; it begins with a letter or a "
    "digit and does not end with a dot"
)
_NEW_MATTER_ID = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9_-])?")


def is_one_folder_name(matter_id: str) -> bool:
    """Whether the id of a matter is one folder name. The one place that asks.

    The id is asked as text, before any path is resolved: ``.`` and ``..`` are no folder
    name, and neither is an id with a path separator. ``PM-A/``, ``./PM-A`` and
    ``x/../PM-A`` all resolve to the folder of matter ``PM-A``, so the path such an id
    resolves to says nothing. The export guard asks this of the id of a stored matter, and
    ``new_matter_id_problem`` asks it, and more, of the id of a matter that is opened.
    """

    return matter_id not in {".", ".."} and Path(matter_id).name == matter_id


def is_one_file_name(name: str) -> bool:
    """Whether a file a manifest lists is named by one plain name in its folder.

    What ``is_one_folder_name`` asks of the id of a matter, asked of the name of a file:
    one name, no ``..``, no path. An empty name is none either; it names the folder.
    """

    return name != "" and is_one_folder_name(name)


def new_matter_id_problem(matter_id: object) -> str | None:
    """Why no matter is opened under ``matter_id``, or ``None`` where one may be.

    Asked by ``PilotService.create_matter``, the one way a matter is opened, since
    2026-12-01. Until then a matter was opened under any text and could then never be
    exported where its id was not one folder name. The sentence says the rule and repeats
    nothing of the id, which can be long or hold what cannot be shown.
    """

    if (
        isinstance(matter_id, str)
        and is_one_folder_name(matter_id)
        and _NEW_MATTER_ID.fullmatch(matter_id)
    ):
        return None
    return f"no matter is opened under this id: {MATTER_ID_RULE}"


class PilotError(Exception):
    status = 400
    code = "pilot_error"


class NotFoundError(PilotError):
    status, code = 404, "not_found"


class PermissionDeniedError(PilotError):
    status, code = 403, "permission_denied"


class InvalidCommandError(PilotError):
    status, code = 422, "invalid_command"


class UnreadableRowError(InvalidCommandError):
    """A stored row that the application cannot read (``PilotService._stored``).

    ``matter_id`` is the matter the row belongs to. It is ``None`` for an actor record
    that is read for its own sake, which is no matter's row. The answer to a caller is
    the one of ``InvalidCommandError``; the class and the matter are for the requester's
    matter list, which keeps a matter whose rows cannot be read (``list_matters``).
    """

    def __init__(self, message: str, matter_id: str | None = None) -> None:
        super().__init__(message)
        self.matter_id = matter_id


class MissingVersionError(NotFoundError):
    """A matter names a version of which the store holds no row."""

    def __init__(self, matter_id: str, version: int) -> None:
        super().__init__(f"matter {matter_id} has no version {version}")
        self.matter_id = matter_id


class StaleSubmissionError(PilotError):
    status, code = 409, "stale_submission"

    def __init__(self, expected: int, current: int) -> None:
        self.current_revision = current
        super().__init__(
            f"stale submission: the matter is at revision {current}, the request was made "
            f"against revision {expected}; reload and resubmit"
        )


class TransitionBlockedError(PilotError):
    status, code = 409, "transition_blocked"

    def __init__(self, command: str, evidence: list[dict[str, Any]]) -> None:
        self.evidence = evidence
        missing = [f"{item['name']}: {item['detail']}" for item in evidence if not item["ok"]]
        super().__init__(f"{command} refused; missing evidence: " + "; ".join(missing))


@dataclass(frozen=True)
class Stamp:
    """Scenario-supplied measurement data, kept apart from operational time.

    ``fixture_at`` is a deterministic scripted timestamp; ``effort_minutes`` is the
    declared human effort for the step. Neither is ever read from a clock.
    """

    fixture_at: str | None = None
    effort_minutes: int | None = None


class StoredChange(DocumentChange):
    specialist_role: str | None = None
    decided_by: str | None = None
    decided_at: str | None = None
    source_support_confirmed_by: str | None = None
    carried_from_version: int | None = None


class VersionBody(BaseModel):
    version: int
    reason: str
    created_by: str
    intake: PilotIntake
    playbook: Playbook
    playbook_hash: str
    assessment: LegalOpsAssessment
    assessed_content_hash: str
    routing: ParentRouting
    required_final_tier: str
    required_specialties: list[str]
    scope_exclusions: list[str]
    coverage_problems: list[str]
    document_readable: bool
    document_problem: str | None = None
    missing_facts: list[str] = Field(default_factory=list)


_Row = TypeVar("_Row", bound=BaseModel)
# What a stored value of another JSON type is called, in the validation library's words.
_JSON_TYPE_PROBLEM = {
    str: "string_type",
    int: "int_type",
    bool: "bool_type",
    list: "list_type",
    dict: "dict_type",
}


@dataclass
class _Ctx:
    connection: sqlite3.Connection
    actor: Actor
    matter: sqlite3.Row
    body: VersionBody
    version_row: sqlite3.Row
    stamp: Stamp
    now: str
    new_state: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    # The document of the version, or why it cannot be read (``_document_problem``).
    document: DocumentIndex | str | None = None

    @property
    def matter_id(self) -> str:
        return str(self.matter["matter_id"])

    @property
    def version(self) -> int:
        return int(self.matter["current_version"])


def compute_content_hash(intake: PilotIntake, playbook_hash: str, document_sha256: str) -> str:
    payload = canonical(
        {
            "intake": intake.model_dump(mode="json"),
            "playbook_hash": playbook_hash,
            "document_sha256": document_sha256,
        }
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _reviewed_comment(comment: Comment) -> tuple[Any, ...]:
    """What the reviewed state holds of one comment.

    Its id, its state and its severity, and how often it was reopened when that is not
    zero. The count makes a change of state final for an approval. A comment has two
    states. Resolved after an approval, it gets back to open only by being reopened, and
    reopened after an approval it is counted at once. So once the state of a comment
    changed after an approval, no later step gives the entry the approval was given on,
    and the approval and a package prepared from it stay ended (ADR 0013, the owner's
    decision of 2026-11-25). Until 2026-11-30 the entry was the first three alone, and
    putting the comment back into the state it had brought the approval back, although
    the thread had been reopened and could hold a new answer and a new resolution.

    The count is left out while it is zero, so the reviewed state of a matter in which no
    comment was ever reopened is, byte for byte, what it was before.
    """

    entry = (comment.comment_id, comment.state, comment.severity)
    return (*entry, comment.reopen_count) if comment.reopen_count else entry


def compute_review_hash(
    content_hash: str,
    changes: list[StoredChange],
    comments: list[Comment],
    *,
    count_reopenings: bool = True,
) -> str:
    """The reviewed state a final approval and a delivery manifest are bound to.

    It covers the content hash of the version, the decision and final wording of every
    proposed change, and of every comment what ``_reviewed_comment`` gives. An answer to
    a comment is not part of it and ends nothing.

    ``count_reopenings=False`` gives the hash of the recipe that was in use until
    2026-11-30, which held of every comment its id, its state and its severity and no
    count. Nothing is bound to it any more and nothing counts by it. It is computed only
    to recognise an approval or a package of a store written before that day, so that
    such a matter is not said to have changed (``PilotService._bound_by_the_earlier_recipe``).
    """

    payload = canonical(
        {
            "content_hash": content_hash,
            "changes": sorted((c.id, c.decision, c.final_text) for c in changes),
            "comments": sorted(
                _reviewed_comment(c) if count_reopenings else (c.comment_id, c.state, c.severity)
                for c in comments
            ),
        }
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _days_after(moment: str, days: int) -> str | None:
    start = parse_time(moment)
    return utc_text(start + timedelta(days=days)) if start else None


def _require_text(value: str | None, minimum: int, label: str) -> str:
    text = " ".join((value or "").split())
    if len(text) < minimum:
        raise InvalidCommandError(f"{label} must be at least {minimum} characters")
    return text


# Default-ignorable code points outside general category Cf: a combining grapheme joiner,
# Hangul fillers, Khmer and Mongolian inherent vowels and selectors, variation selectors
# and the reserved ones. None is drawn, or each draws a blank. A fixed list, so what counts
# does not depend on the Unicode tables of the Python version.
_IGNORABLE = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u3164\ufe00-\ufe0f\uffa0"
    "\ufff0-\ufff8\U000e0000-\U000e0fff]"
)
# Further characters nobody reads (ADR 0010, third note of 2026-12-08): the control
# characters, the blank Braille pattern, the object replacement character and the
# private-use code points. Tab, line feed and carriage return are not in it: they are
# whitespace and count as whitespace does. A fixed list as well, so that these do not
# depend on the Unicode tables either. Unassigned code points and combining marks are
# not in it, because naming them would need those tables.
_UNREADABLE = re.compile(
    r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u2800\ufffc"
    r"\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]"
)


def _visible_length(text: str) -> int:
    """The characters of ``text`` a reader sees, counted on the text as it was typed.

    Format characters (category Cf, such as a zero-width space or a word joiner), the
    other default-ignorable code points and the characters of ``_UNREADABLE`` are not
    counted, and a run of whitespace counts as one space. The characters are left out
    before the whitespace is collapsed, so a control character that Python splits on
    (U+000B, U+000C, U+001C to U+001F, U+0085) is not counted as whitespace either.
    """

    seen = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return len(" ".join(_UNREADABLE.sub("", _IGNORABLE.sub("", seen)).split()))


def _require_visible_text(value: str | None, minimum: int, label: str) -> str:
    """Text that someone else reads: only the characters they see count toward the
    minimum, and the text is kept as typed, with runs of whitespace collapsed.

    The count is taken on the text as typed, not on the text that is kept: the kept text
    holds a space where a control character that Python splits on was typed, and that
    control character is not counted."""

    typed = value or ""
    if _visible_length(typed) < minimum:
        raise InvalidCommandError(f"{label} must be at least {minimum} visible characters")
    return " ".join(typed.split())


# What an argument of a command is where it is no text. The room sends neither a document nor
# a playbook, so only a caller in Python can give one.
_ARGUMENTS: dict[str, tuple[type, str]] = {
    "facts": (dict, "an object of texts"),
    "matter_fields": (dict, "an object"),
    "routing_fields": (dict, "an object"),
    "evidence_refs": (list, "a list of texts"),
    "comment_ids": (list, "a list of texts"),
    "version": (int, "a whole number"),
    "source_support_confirmed": (bool, "true or false"),
    "document": (bytes, "the bytes of a document"),
    "playbook": (Playbook, "a playbook"),
}


def _check_argument(name: str, value: Any) -> None:
    """TypeError for an argument of a command of the wrong JSON type.

    None is an argument that is left out, but no list.
    """

    wanted, words = _ARGUMENTS.get(name, (str, "text"))
    fits = isinstance(value, wanted) or (value is None and wanted is not list)
    if fits and name == "version" and value is not None:
        # True is 1 for Python, and SQLite holds no larger number.
        fits = not isinstance(value, bool) and value.bit_length() < 64
    if fits and value and words.endswith("of texts"):
        texts = value.values() if isinstance(value, dict) else value
        fits = all(isinstance(text, str) for text in texts)
    if not fits:
        raise TypeError(f"{name} must be {words}")


def _check_evidence_refs(refs: list[str]) -> list[str]:
    cleaned = [ref.strip() for ref in refs if ref.strip()]
    blocked = [r.source_ref for r in verify_source_refs(cleaned) if r.status == "blocker"]
    if cleaned and blocked:
        raise InvalidCommandError(
            f"blocked evidence reference cannot be recorded: {', '.join(blocked)}"
        )
    return cleaned


class PilotService:
    def __init__(
        self,
        store: PilotStore,
        *,
        clock: Clock | None = None,
        export_root: Path | None = None,
    ) -> None:
        self.store = store
        self.clock = clock or SystemClock()
        configured = os.environ.get("PILOT_EXPORT_ROOT")
        self.export_root = export_root or (
            Path(configured) if configured else store.path.parent / "exports"
        )

    # ------------------------------------------------------------------ actors

    def register_actor(self, actor: Actor) -> Actor:
        """Register a synthetic actor once; refuse any later change to it.

        Actors are not matter-scoped, so no event on a matter's hash chain could record a
        change to one, and the export gate reads the author of each recorded decision as
        stored now. Replacing an actor used to happen silently: re-registering the General
        Counsel approver with a lower tier made a recorded approval stop counting, with no
        event. So a registered actor's display name, role, specialty, approval tier and
        availability stay as first registered, and a change is refused; a new synthetic
        actor ID is the way to change any of them. No command writes ``available`` after
        registration. Registering an identical actor again changes nothing and keeps its
        stored onboarding, so ``pilot seed`` on an existing store does not reset it.
        Onboarding changes only through ``complete_onboarding``.
        """

        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT body FROM actors WHERE actor_id = ?", (actor.actor_id,)
            ).fetchone()
            if row is None:
                connection.execute(
                    "INSERT INTO actors (actor_id, body) VALUES (?, ?)",
                    (actor.actor_id, actor.model_dump_json()),
                )
                return actor
            stored = self._actor_record(row["body"], actor.actor_id)
            changed = sorted(
                name
                for name, value in actor.model_dump(exclude={"onboarded"}).items()
                if getattr(stored, name) != value
            )
            if changed:
                raise InvalidCommandError(
                    f"{actor.actor_id} is already registered; its {', '.join(changed)} "
                    "cannot change. Register a new synthetic actor ID instead"
                )
            return stored

    def complete_onboarding(self, actor_id: str, completed_tasks: list[str]) -> Actor:
        """Mark an actor ready once every onboarding task of the role is acknowledged."""

        with self.store.transaction() as connection:
            actor = self._actor(connection, actor_id)
            missing = missing_tasks(actor.role, completed_tasks)
            if missing:
                raise InvalidCommandError(f"onboarding tasks still open: {', '.join(missing)}")
            actor = actor.model_copy(update={"onboarded": True})
            connection.execute(
                "UPDATE actors SET body = ? WHERE actor_id = ?",
                (actor.model_dump_json(), actor_id),
            )
        return actor

    def list_actors(self) -> list[Actor]:
        """Every registered actor, for the role picker. Writes nothing.

        The list stops when one record cannot be read, with the error that names that
        actor (``_actor_record``). An actor record is installation data, not a matter's:
        no entry is made up for it and it is not left out, so the fault is seen by
        whoever opens the room.
        """

        with self.store.reading() as connection:
            rows = connection.execute(
                "SELECT actor_id, body FROM actors ORDER BY actor_id"
            ).fetchall()
        return [self._actor_record(row["body"], row["actor_id"]) for row in rows]

    def has_actors(self) -> bool:
        """Whether any actor is registered. Reads no record, so it answers for a store
        whose records cannot be read as well."""

        with self.store.reading() as connection:
            return connection.execute("SELECT 1 FROM actors LIMIT 1").fetchone() is not None

    @staticmethod
    def _actor_record(text: str, actor_id: str) -> Actor:
        """A stored actor record, or an error that names the actor and quotes nothing."""

        return PilotService._stored(Actor, text, f"the record of actor {actor_id}", "record")

    @staticmethod
    def _actor(
        connection: sqlite3.Connection, actor_id: str, decided_on: str | None = None
    ) -> Actor:
        """The stored record of an actor.

        ``decided_on`` is given where the record is read because that actor signed off or
        approved a matter. A record that cannot be read then names that matter and not the
        actor, because the requester's status asks the export gate, which reads those
        records, and who decided on a matter is not shown to its requester. Otherwise the
        caller named the actor, or is the actor, and the error names the record.
        """

        row = connection.execute(
            "SELECT body FROM actors WHERE actor_id = ?", (actor_id,)
        ).fetchone()
        if row is None:
            raise PermissionDeniedError(
                f"unknown actor {actor_id!r}: a supplied name is not an identity"
            )
        if decided_on is None:
            return PilotService._actor_record(row["body"], actor_id)
        what = f"the record of an actor who decided on matter {decided_on}"
        return PilotService._stored(Actor, row["body"], what, "record", decided_on)

    # ------------------------------------------------------------- loading

    @staticmethod
    def _matter(connection: sqlite3.Connection, matter_id: str) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM matters WHERE matter_id = ?", (matter_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError(f"unknown matter {matter_id}")
        return row

    @staticmethod
    def _version(
        connection: sqlite3.Connection, matter_id: str, version: int
    ) -> tuple[VersionBody, sqlite3.Row]:
        row = connection.execute(
            "SELECT * FROM matter_versions WHERE matter_id = ? AND version = ?",
            (matter_id, version),
        ).fetchone()
        if row is None:
            raise MissingVersionError(matter_id, version)
        return PilotService._version_body(row), row

    @staticmethod
    def _version_body(row: sqlite3.Row) -> VersionBody:
        """The body of a stored matter version, or an error that names the matter.

        A body that cannot be read is a fault in the store: it is not what the application
        wrote. It is not hidden and nothing is put in its place. The matter's own view
        stops here. The matter list of its requester, which reads the current version of
        every matter it lists, keeps the matter and gives this error in its entry, where
        the label would be: no status is invented for the matter and the matter is not
        left out (``list_matters``). The error therefore names the matter and the version.
        It says how many problems the stored text has and in which field of the version
        the first one is, and it repeats nothing of that text, which can hold what a
        requester is not shown: deeper parts of a location can be keys of the stored text,
        so only the field is named.
        """

        what = f"version {row['version']} of matter {row['matter_id']}"
        return PilotService._stored(VersionBody, row["body"], what, "version", row["matter_id"])

    @staticmethod
    def _stored(
        model: type[_Row], text: str, what: str, noun: str, matter_id: str | None = None
    ) -> _Row:
        """A stored row as the application wrote it, or an error that says which row it is.

        The rule of ``_version_body``, for every stored row the application reads into a
        model: a version, a comment, a proposed change, a finding and an actor record. A
        row that cannot be read stops the request with an error that says what the row is
        (``what``, which names the matter, or the actor for an actor record, and never a
        reviewer of a matter), how many problems its text has and in which field the first
        one is. The validation library's own message is not passed on: it quotes the stored
        text, which can hold what a requester is not shown, such as the rationale of a
        change or the text of a comment among reviewers. Stored JSON that is not a model
        goes through ``_stored_json``, which answers in the same words. ``matter_id`` is the
        matter the row belongs to, carried by the error (``UnreadableRowError``).
        """

        try:
            return model.model_validate_json(text)
        except ValidationError as error:
            problems = error.errors(include_url=False, include_context=False, include_input=False)
            raise PilotService._unreadable(
                what,
                noun,
                [(p["loc"][0] if p["loc"] else None, p["type"]) for p in problems],
                matter_id,
            ) from error

    @staticmethod
    def _stored_json(
        text: Any, what: str, noun: str, fields: Mapping[str, type], matter_id: str
    ) -> dict[str, Any]:
        """Stored JSON that is not a model, or the error ``_stored`` gives for a model.

        A delivery manifest and the payload of a recorded decision are JSON objects the
        application wrote with ``fields``: these keys, each of this JSON type. Text that is
        no JSON, JSON that is no object, a key that is missing and a value of another type
        are problems, counted and named as ``_stored`` names them, and nothing of the stored
        text is repeated. The answer holds the keys of ``fields`` only, in the stored
        order, so a key written into the store by hand is not passed on, as a model
        ignores a field it does not declare. What is inside a value is not checked.
        """

        try:
            value = json.loads(text)
        except (TypeError, ValueError, RecursionError) as error:
            raise PilotService._unreadable(
                what, noun, [(None, "json_invalid")], matter_id
            ) from error
        if type(value) is not dict:
            raise PilotService._unreadable(what, noun, [(None, "dict_type")], matter_id)
        problems = [
            (name, "missing" if name not in value else _JSON_TYPE_PROBLEM[kind])
            for name, kind in fields.items()
            if type(value.get(name)) is not kind
        ]
        if problems:
            raise PilotService._unreadable(what, noun, problems, matter_id)
        return {name: value[name] for name in value if name in fields}

    @staticmethod
    def _unreadable(
        what: str, noun: str, problems: list[tuple[Any, str]], matter_id: str | None
    ) -> UnreadableRowError:
        """The one wording for a stored row that cannot be read.

        ``problems`` gives, for each problem, the top-level field it is in (``None`` for
        the text as a whole) and its kind. Only the count, the first field and the first
        kind are told. ``matter_id`` is the matter the row belongs to, if it is a matter's.
        """

        where, kind = problems[0]
        first = "in the text as a whole" if where is None else f"in the field {where}"
        return UnreadableRowError(
            f"{what} cannot be read from the store: {len(problems)} problem(s) in the "
            f"stored {noun}, the first {first} ({kind})",
            matter_id,
        )

    def _manifest_body(self, row: Mapping[str, Any] | sqlite3.Row) -> dict[str, Any]:
        """The body of a stored manifest, or an error that names the matter.

        The manifest of an internal review draft and that of a delivery package have the
        same fields (``deliverable.MANIFEST_FIELDS``). The folder it names is read with
        them: a manifest whose folder is not a folder of its matter under the export root
        cannot be read either (``_manifest_folder``), for every reader of the manifest.
        The files it lists are read apart, by the readers that open them or act on the
        package (``_listed_files``).
        """

        what = f"a manifest of matter {row['matter_id']}"
        body = self._stored_json(
            row["body"], what, "manifest", deliverable.MANIFEST_FIELDS, row["matter_id"]
        )
        self._manifest_folder(row["matter_id"], body)
        return body

    def _export_folder(self, matter_id: str, folder: str) -> Path | None:
        """``folder`` under the export root, if it is a folder of ``matter_id`` there.

        The one place that joins the folder of an export to the export root. ``folder`` is
        the path a manifest names, relative to the export root: the matter, the version and
        the folder of the export (``<matter>/v<n>/delivery``). It is read from the store
        when a package is opened or checked, and it is made here when an export is
        written. Either way the joined path is resolved, so that ``..``, an absolute path
        and a link are followed, and it has to lie inside the matter's own folder, which
        is the folder by the matter's id directly under the export root. ``None`` says
        that it does not. A matter whose id is no single folder name (``..``, or an id
        with a slash) has no such folder, so nothing is written or opened for it: a
        manifest names its folder by the last three parts of the path, which for such an
        id is not where the files are, or is the folder of another matter. The id is
        asked as text, before any path is resolved: ``PM-A/``, ``./PM-A`` and
        ``x/../PM-A`` all resolve to the folder of matter ``PM-A``.
        """

        if not is_one_folder_name(matter_id):
            return None
        try:
            root = self.export_root.resolve()
            own, path = (root / matter_id).resolve(), (root / folder).resolve()
        except (OSError, RuntimeError, ValueError):
            return None  # a link that leads nowhere, or text that is no path
        return path if own.parent == root and path != own and path.is_relative_to(own) else None

    def _manifest_folder(self, matter_id: str, body: Mapping[str, Any]) -> Path:
        """The folder a stored manifest names, or the error of a manifest that cannot be read.

        The stored text is not trusted. Until 2026-11-30 it was joined to the export root
        as it was, so someone who edited the store could make the package route serve a
        file from anywhere on the machine, or the package of another matter. A folder
        that is not one of the matter's own under the export root is now a problem in the
        field ``folder``, answered in the words of every other stored row that cannot be
        read. The error names the matter and repeats nothing of the stored text, and no
        file is opened.
        """

        path = self._export_folder(matter_id, body["folder"])
        if path is None:
            raise self._unreadable(
                f"a manifest of matter {matter_id}",
                "manifest",
                [("folder", "not_a_folder_of_the_matter_in_the_export_folder")],
                matter_id,
            )
        return path

    def _listed_files(self, matter_id: str, body: Mapping[str, Any]) -> list[tuple[str, str]]:
        """The files a stored manifest lists: the name and the recorded SHA-256 of each.

        A manifest lists the files of its export by their names in its own folder
        (``deliverable._write``). The stored text is not trusted here either. A name that
        is not one plain file name (``..``, an absolute path, a name with a separator)
        would be joined to the folder and lead out of it. So an entry that is no object
        with a text ``sha256`` and a text ``name`` that is one file name is a problem in
        the field ``files``, answered in the words of every other stored row that cannot
        be read. The error names the matter and repeats nothing of the stored text, and
        no file is opened.

        Asked by the readers that open what a manifest lists or act on the package: the
        package route, ``accept_delivery`` and ``pilot verify``, and since 2026-12-08 a
        view of the matter, for the one manifest whose package it would offer
        (``_read_for_view``). A view opens no file, and a reviewer's view passes the list
        of every manifest on as it is stored (``_manifest_body``).
        """

        listed = []
        for entry in body["files"]:
            name, digest = (
                (entry.get("name"), entry.get("sha256")) if type(entry) is dict else (None, None)
            )
            if not (isinstance(name, str) and isinstance(digest, str) and is_one_file_name(name)):
                raise self._unreadable(
                    f"a manifest of matter {matter_id}",
                    "manifest",
                    [("files", "not_a_plain_file_name_in_the_folder_of_the_manifest")],
                    matter_id,
                )
            listed.append((name, digest))
        return listed

    @staticmethod
    def _leads_out(folder: Path, name: str) -> bool:
        """Whether ``name`` in ``folder`` is a link that leads out of that folder.

        ``folder`` is the resolved folder of a manifest (``_manifest_folder``) and ``name``
        one plain file name. The application writes plain files, so a link there was put
        in by hand, and a reader that followed it would open a file from anywhere on the
        machine as a file of the package. A link to a file in the same folder stays inside
        it and is followed. A name that is no path at all leads nowhere and counts as out.
        """

        try:
            return (folder / name).resolve().parent != folder
        except (OSError, RuntimeError, ValueError):
            return True

    def _standing_manifest(
        self, ctx: _Ctx, standing: sqlite3.Row | None = None
    ) -> tuple[dict[str, Any], Path]:
        """The manifest and the folder of the package whose delivery stands, or a refusal.

        The one place that asks whether the package that is offered can be opened. The
        package route asks here before it opens the page, and ``accept_delivery`` before
        it records the acceptance, so both refuse in the same words: with the reason of a
        delivery that does not stand, or with the error of a stored manifest that cannot
        be read. That error covers the text of the manifest, the folder it names, the
        files it lists, and a package page that is a link out of that folder, which no
        reader follows. Whether the page is there at all is the route's own question,
        because only the route opens it. Reads only.

        Since 2026-12-08 every view of the matter and the requester's list ask here too,
        before they offer the package (``_read_for_view``). They hand in the manifest
        ``_standing_package`` gave them as ``standing``, so the delivery is not asked a
        second time. Until that day a view went by the delivery alone, and a requester
        was told to accept a delivery that the route and ``accept_delivery`` refused. No
        file is opened here: the names are stored text, and the link is resolved, not
        followed.
        """

        if standing is None:
            standing, reason = self._standing_package(ctx)
            if standing is None:
                raise PermissionDeniedError(reason or NO_PACKAGE)
        body = self._manifest_body(standing)
        self._listed_files(ctx.matter_id, body)
        folder = self._manifest_folder(ctx.matter_id, body)
        if self._leads_out(folder, PACKAGE_PAGE):
            raise self._unreadable(
                f"a manifest of matter {ctx.matter_id}",
                "manifest",
                [("files", "a_link_that_leads_out_of_the_folder_of_the_manifest")],
                ctx.matter_id,
            )
        return body, folder

    # What the folder of an export is called. The first export of a kind for a version
    # has the folder by this name; a later one for the same version has the name with its
    # number after it (``delivery-2``).
    _FOLDER_OF_KIND = {"internal_review": "internal-review", "delivery_package": "delivery"}

    def _new_export_folder(self, ctx: _Ctx, kind: str) -> Path:
        """The folder a new export of ``kind`` for the current version is written into.

        A folder that a stored manifest names is never written again. The first export of
        a kind for a version gets the folder it always had, ``<matter>/v<n>/delivery`` or
        ``<matter>/v<n>/internal-review``, so a matter that is exported once per version
        writes what it wrote before. A later export of that kind for the same version
        gets a folder of its own beside it, numbered in the order of preparation:
        ``delivery-2`` for the second package, ``delivery-3`` for the third. Until
        2026-11-30 it wrote into the folder of the first, in place of its files, and the
        first manifest stayed in the store with the hashes of files that were gone.

        The number is one more than the stored manifests of that kind for the version. A
        store written before 2026-11-30 can hold two manifests that name one folder, so
        the folder is also compared with what every stored manifest of the matter names,
        and the next free number is taken. A stored manifest that cannot be read
        therefore stops the export before anything is written.
        """

        rows = ctx.connection.execute(
            "SELECT * FROM deliverable_manifests WHERE matter_id = ? ORDER BY manifest_id",
            (ctx.matter_id,),
        ).fetchall()
        named = {self._manifest_folder(row["matter_id"], self._manifest_body(row)) for row in rows}
        number = 1 + sum(row["kind"] == kind and row["version"] == ctx.version for row in rows)
        base = f"{ctx.matter_id}/v{ctx.version}/{self._FOLDER_OF_KIND[kind]}"
        while True:
            folder = self._export_folder(ctx.matter_id, base if number == 1 else f"{base}-{number}")
            if folder is None:
                raise InvalidCommandError(
                    f"no export is written for matter {ctx.matter_id}: the folder it would "
                    "be written into is not a folder of the matter under the export root"
                )
            if folder not in named:
                return folder
            number += 1

    @staticmethod
    def _assigned(connection: sqlite3.Connection, matter_id: str) -> dict[str, list[str]]:
        assigned: dict[str, list[str]] = {}
        for row in connection.execute(
            "SELECT role, actor_id FROM assignments WHERE matter_id = ? ORDER BY assigned_at, actor_id",
            (matter_id,),
        ):
            assigned.setdefault(row["role"], []).append(row["actor_id"])
        return assigned

    @staticmethod
    def _changes(
        connection: sqlite3.Connection, matter_id: str, version: int
    ) -> list[StoredChange]:
        rows = connection.execute(
            "SELECT body FROM changes WHERE matter_id = ? AND version = ? ORDER BY position",
            (matter_id, version),
        ).fetchall()
        what = f"a proposed change of version {version} of matter {matter_id}"
        return [
            PilotService._stored(StoredChange, row["body"], what, "change", matter_id)
            for row in rows
        ]

    @staticmethod
    def _findings(connection: sqlite3.Connection, matter_id: str, version: int) -> list[Finding]:
        rows = connection.execute(
            "SELECT body FROM findings WHERE matter_id = ? AND version = ? ORDER BY finding_key",
            (matter_id, version),
        ).fetchall()
        what = f"a finding of version {version} of matter {matter_id}"
        return [
            PilotService._stored(Finding, row["body"], what, "finding", matter_id) for row in rows
        ]

    @staticmethod
    def _comments(connection: sqlite3.Connection, matter_id: str) -> list[Comment]:
        """The comments of one matter, in the order they were first written."""

        rows = connection.execute(
            "SELECT body FROM comments WHERE matter_id = ? ORDER BY rowid", (matter_id,)
        ).fetchall()
        what = f"a comment on matter {matter_id}"
        return [
            PilotService._stored(Comment, row["body"], what, "comment", matter_id) for row in rows
        ]

    @staticmethod
    def _save_comment(connection: sqlite3.Connection, matter_id: str, comment: Comment) -> None:
        """Write a comment of ``matter_id``: a new row, or the new text of its own row.

        A comment belongs to its matter. Its id is made for that matter: a written
        comment is numbered within its matter (``c-001``, ``c-002`` and so on), and a
        coverage gap is named after the content it reports (``cov-<digest>``), which two
        matters can share. So the row is found by the matter together with the id, and a
        comment of another matter is never written over. Until 2026-11-30 the row was
        found by the id alone, and the first comment on a second matter replaced the
        comment with that id on the first. The matter is the caller's, the one the
        command runs on, and not what the comment itself says.
        """

        connection.execute(
            "INSERT INTO comments (matter_id, comment_id, body) VALUES (?, ?, ?) "
            "ON CONFLICT(matter_id, comment_id) DO UPDATE SET body = excluded.body",
            (matter_id, comment.comment_id, comment.model_dump_json()),
        )

    def _comments_not_in_store(
        self,
        connection: sqlite3.Connection,
        matter_id: str,
        versions: list[VersionBody] | None = None,
    ) -> list[str]:
        """The comments the matter's records name and the store does not hold for it.

        A comment is never deleted, so each of these was lost. The records that name a
        comment are the events that wrote one (``comment_added``, and ``change_decided``
        for a clarification) and the coverage problems of ``versions``, each of which got
        a ``cov-`` comment when its version was built. The export gate gives the current
        version, the one it has read, so a request reads no more rows than it did and an
        earlier version that cannot be read stops the history only, as before. Without
        ``versions`` every stored version of the matter is read, which ``pilot verify``
        does.

        The store holds a comment for the matter when a row of the matter has that id and
        its text names the matter: under the key the store had until 2026-11-30 the first
        comment of another matter took the row of this one, and the text of such a row is
        the other matter's. An id that the events record as written more than once is
        lost too. A matter gives each comment it writes the next number, so that happens
        only to a matter whose earlier comment was not in its rows when the later one was
        written, and the earlier one is the one that is gone. Reads only; empty for a
        store that was never damaged.

        An event names a comment only where its ``comment_id`` is text, as the
        application writes it. A payload that holds anything else there, a list or an
        object in an edited store, names none and stops no request: it is a payload that
        no longer matches, which the chain check reports to the reviewers.
        """

        held = {
            c.comment_id for c in self._comments(connection, matter_id) if c.matter_id == matter_id
        }
        ids = (
            event["payload"].get("comment_id")
            for event in self._event_rows(connection, matter_id)[1]
            if event["event_type"] in {"comment_added", "change_decided"}
        )
        written = Counter(comment_id for comment_id in ids if isinstance(comment_id, str))
        if versions is None:
            versions = [
                self._version_body(row)
                for row in connection.execute(
                    "SELECT * FROM matter_versions WHERE matter_id = ? ORDER BY version",
                    (matter_id,),
                ).fetchall()
            ]
        named = set(written) | {
            f"cov-{hashlib.sha256(problem.encode()).hexdigest()[:12]}"
            for version in versions
            for problem in version.coverage_problems
        }
        return sorted(c for c in named if c not in held or written[c] > 1)

    @staticmethod
    def _save_change(
        connection: sqlite3.Connection, matter_id: str, version: int, change: StoredChange
    ) -> None:
        connection.execute(
            "UPDATE changes SET body = ? WHERE matter_id = ? AND version = ? AND change_id = ?",
            (change.model_dump_json(), matter_id, version, change.id),
        )

    def _save_body(self, ctx: _Ctx) -> None:
        ctx.connection.execute(
            "UPDATE matter_versions SET body = ? WHERE matter_id = ? AND version = ?",
            (ctx.body.model_dump_json(), ctx.matter_id, ctx.version),
        )

    def _current_content_hash(self, body: VersionBody, row: sqlite3.Row) -> str:
        """Recompute the content hash from what is stored now, not what was recorded."""

        document_sha256 = hashlib.sha256(row["document_blob"]).hexdigest()
        return compute_content_hash(body.intake, body.playbook.content_hash(), document_sha256)

    def _review_hash(self, ctx: _Ctx, *, count_reopenings: bool = True) -> str:
        return compute_review_hash(
            self._current_content_hash(ctx.body, ctx.version_row),
            self._changes(ctx.connection, ctx.matter_id, ctx.version),
            self._comments(ctx.connection, ctx.matter_id),
            count_reopenings=count_reopenings,
        )

    # --------------------------------------------------------- access control

    def _require_access(self, ctx: _Ctx, roles: tuple[Role, ...]) -> None:
        """Role check plus per-matter assignment check. Role alone grants nothing."""

        actor = ctx.actor
        if actor.role not in roles:
            raise PermissionDeniedError(
                f"{actor.actor_id} holds the simulated role {actor.role}; this action needs "
                f"one of: {', '.join(roles)}"
            )
        assigned = self._assigned(ctx.connection, ctx.matter_id)
        if actor.actor_id not in assigned.get(actor.role, []):
            raise PermissionDeniedError(
                f"{actor.actor_id} is not assigned to matter {ctx.matter_id} as {actor.role}"
            )

    def _can_read(self, connection: sqlite3.Connection, actor: Actor, matter: sqlite3.Row) -> bool:
        assigned = self._assigned(connection, matter["matter_id"])
        if actor.actor_id in assigned.get(actor.role, []):
            return True
        # The triage queue: an unclaimed matter is visible to onboarded matter owners.
        return (
            actor.role == "matter_owner"
            and actor.onboarded
            and matter["state"] == "triage"
            and not assigned.get("matter_owner")
        )

    # ------------------------------------------------------------- versions

    def _build_version(
        self,
        connection: sqlite3.Connection,
        *,
        matter_id: str,
        version: int,
        intake: PilotIntake,
        document_name: str,
        document: bytes,
        playbook: Playbook,
        created_by: str,
        reason: str,
        now: str,
    ) -> tuple[VersionBody, float]:
        """Assess, route and propose changes for one immutable matter version."""

        started = time.perf_counter()
        assessment = assess_matter(intake.matter)
        routing = route(matter_id, intake)
        blocked_sources = [s for s in assessment.source_verifications if s.status == "blocker"]
        index: DocumentIndex | None = None
        document_problem: str | None = None
        try:
            index = index_docx(document)
        except UnsupportedDocumentError as error:
            document_problem = str(error)
        changes: list[DocumentChange] = []
        findings = [
            Finding(
                key=f"asm-{item.category}",
                origin="assessment",
                category=item.category,
                severity=item.severity,
                summary=item.summary,
                evidence=item.evidence,
                recommended_action=item.recommended_action,
            )
            for item in assessment.findings
        ]
        problems: list[str] = []
        specialties: set[str] = set()
        if blocked_sources:
            # Existing rule: blocked source prefixes stop document processing.
            problems.append("document processing withheld: a blocked source reference is present")
        elif index is not None:
            proposal = propose_changes(index, playbook)
            changes, problems = proposal.changes, proposal.problems
            for deviation in proposal.deviations:
                if deviation.specialist_role:
                    specialties.add(deviation.specialist_role)
                findings.append(
                    Finding(
                        key=deviation.key,
                        origin="playbook",
                        category=deviation.category,
                        severity=deviation.severity,
                        summary=deviation.summary,
                        evidence=deviation.evidence,
                        recommended_action=(
                            f"Standard: {deviation.standard_position} "
                            f"Fallback: {deviation.fallback_position}"
                        ),
                        locator=deviation.locator,
                        change_id=deviation.change_id,
                        specialist_role=deviation.specialist_role,
                    )
                )
        playbook_hash = playbook.content_hash()
        document_sha256 = hashlib.sha256(document).hexdigest()
        content_hash = compute_content_hash(intake, playbook_hash, document_sha256)
        body = VersionBody(
            version=version,
            reason=reason,
            created_by=created_by,
            intake=intake,
            playbook=playbook,
            playbook_hash=playbook_hash,
            assessment=assessment,
            assessed_content_hash=content_hash,
            routing=routing,
            required_final_tier=required_approval_tier(routing),
            required_specialties=sorted(specialties),
            scope_exclusions=pilot_scope_exclusions(routing, intake),
            coverage_problems=problems,
            document_readable=index is not None,
            document_problem=document_problem,
            missing_facts=[
                item["key"] for item in required_fact_checklist(intake.facts) if not item["present"]
            ],
        )
        system_ms = round((time.perf_counter() - started) * 1000, 3)
        connection.execute(
            "INSERT INTO matter_versions (matter_id, version, content_hash, document_name, "
            "document_sha256, document_blob, body, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                matter_id,
                version,
                content_hash,
                document_name,
                document_sha256,
                document,
                body.model_dump_json(),
                now,
            ),
        )
        for finding in findings:
            connection.execute(
                "INSERT INTO findings (matter_id, version, finding_key, body) VALUES (?, ?, ?, ?)",
                (matter_id, version, finding.key, finding.model_dump_json()),
            )
        previous = (
            {c.id: c for c in self._changes(connection, matter_id, version - 1)}
            if version > 1
            else {}
        )
        for position, change in enumerate(changes):
            rule = playbook.rule(change.rule_id or "")
            stored = StoredChange(
                **change.model_dump(), specialist_role=rule.specialist_role if rule else None
            )
            earlier = previous.get(stored.id)
            # A decision survives regeneration only when the clause, the proposal and
            # the original wording are all unchanged. Sign-offs never survive.
            if (
                earlier is not None
                and earlier.decision in {"accepted", "rejected", "amended"}
                and earlier.original_text == stored.original_text
                and earlier.proposed_text == stored.proposed_text
            ):
                stored = earlier.model_copy(
                    update={
                        "anchor": stored.anchor,
                        "locator": stored.locator,
                        "source_refs": stored.source_refs,
                        "carried_from_version": earlier.carried_from_version or version - 1,
                    }
                )
            connection.execute(
                "INSERT INTO changes (matter_id, version, change_id, position, body) "
                "VALUES (?, ?, ?, ?, ?)",
                (matter_id, version, stored.id, position, stored.model_dump_json()),
            )
        self._carry_comments(
            connection, matter_id, version, findings, changes, index, problems, now
        )
        return body, system_ms

    def _carry_comments(
        self,
        connection: sqlite3.Connection,
        matter_id: str,
        version: int,
        findings: list[Finding],
        changes: list[DocumentChange],
        index: DocumentIndex | None,
        problems: list[str],
        now: str,
    ) -> None:
        """Keep every comment across regeneration and record coverage gaps.

        A comment whose anchor no longer exists is marked orphaned. It is never
        deleted and never resolved automatically, so an open critical comment keeps
        blocking until a person resolves it.
        """

        anchors = {
            "finding": {finding.key for finding in findings},
            "change": {change.id for change in changes},
            "deliverable_section": set(DELIVERABLE_SECTIONS),
            "source_span": {f"para:{p.text_hash}" for p in (index.paragraphs if index else ())}
            | {f"coverage:{hashlib.sha256(p.encode()).hexdigest()[:12]}" for p in problems},
        }
        existing = {c.comment_id: c for c in self._comments(connection, matter_id)}
        for comment in existing.values():
            status = "current" if comment.anchor_id in anchors[comment.anchor_kind] else "orphaned"
            if status != comment.anchor_status:
                self._save_comment(
                    connection, matter_id, comment.model_copy(update={"anchor_status": status})
                )
        for problem in problems:
            digest = hashlib.sha256(problem.encode()).hexdigest()[:12]
            comment_id = f"cov-{digest}"
            if comment_id in existing:
                continue
            self._save_comment(
                connection,
                matter_id,
                Comment(
                    comment_id=comment_id,
                    matter_id=matter_id,
                    kind="coverage_gap",
                    anchor_kind="source_span",
                    anchor_id=f"coverage:{digest}",
                    anchor_excerpt=problem,
                    created_on_version=version,
                    author_id=SYSTEM_ACTOR_ID,
                    author_role="system",
                    severity="critical",
                    body=(
                        f"{problem}. Record how this content was reviewed by a person "
                        "before the matter is approved."
                    ),
                    created_at=now,
                ),
            )

    # ---------------------------------------------------------------- evidence

    def _evidence(self, ctx: _Ctx, names: tuple[str, ...]) -> list[dict[str, Any]]:
        results = []
        for name in names:
            ok, detail = getattr(self, f"_ev_{name}")(ctx)
            results.append(
                {"name": name, "ok": ok, "detail": detail, "requirement": EVIDENCE[name]}
            )
        return results

    def _ev_intake_complete(self, ctx: _Ctx) -> tuple[bool, str]:
        problems = [f"missing fact: {key}" for key in ctx.body.missing_facts]
        if not ctx.body.intake.instructions.strip():
            problems.append("missing instructions")
        document_problem = self._document_problem(ctx)
        if document_problem is not None:
            problems.append(f"source document unreadable: {document_problem}")
        return (not problems, "; ".join(problems) or "all required intake fields present")

    def _document_problem(self, ctx: _Ctx) -> str | None:
        """Why the document of this version was not read, or None. Everything asks here.

        It is read once more, one time for each context, and kept there: until 2026-12-31 a
        document in which no text is found, such as one in the strict form, was stored as
        one that can be read, and one with an empty paragraph as one that cannot. A change
        was proposed as well for a paragraph whose mark carries a tracked change, which is
        not read any more, so no export could be written over it.
        """

        if ctx.document is None:
            try:
                ctx.document = index_docx(ctx.version_row["document_blob"])
            except UnsupportedDocumentError as error:
                ctx.document = str(error)
        if isinstance(ctx.document, str):
            return ctx.document
        if not ctx.body.document_readable:
            return (
                "it was not read when this version was made; change a fact or the instructions "
                "to have it read again"
            )
        unread = {p.index: p.unsupported_reason for p in ctx.document.paragraphs if not p.supported}
        for change in self._changes(ctx.connection, ctx.matter_id, ctx.version) if unread else ():
            if change.anchor is not None and change.anchor.paragraph_index in unread:
                return (
                    f"the paragraph of the proposed change {change.id} is not read any more "
                    f"({unread[change.anchor.paragraph_index]}); change a fact or the "
                    "instructions to have the document read again"
                )
        return None

    def _document(self, ctx: _Ctx) -> DocumentIndex | None:
        """The document of this version, where it was read when the version was made."""

        self._document_problem(ctx)
        if isinstance(ctx.document, DocumentIndex) and ctx.body.document_readable:
            return ctx.document
        return None

    def _ev_assessment_current(self, ctx: _Ctx) -> tuple[bool, str]:
        current = self._current_content_hash(ctx.body, ctx.version_row)
        if ctx.body.assessed_content_hash != current:
            return False, "stored matter content differs from the assessed content; reassess"
        problem = self._document_problem(ctx)
        if problem is not None:
            return False, f"the document of version {ctx.version} was not read: {problem}"
        return True, f"assessment {ctx.body.assessment.assessment_id} covers version {ctx.version}"

    def _ev_sources_usable(self, ctx: _Ctx) -> tuple[bool, str]:
        unusable = [
            f"{s.source_ref.split(':', 1)[0]}: ({s.status})"
            for s in ctx.body.assessment.source_verifications
            if s.status != "pass"
        ]
        return (not unusable, "; ".join(unusable) or "all source references pass the boundary")

    @staticmethod
    def _scope_exclusions(body: VersionBody) -> list[str]:
        """The charter exclusions of a version, as every reader of them is answered.

        They are the ones stored with the version when it was built, and one that is asked
        of the intake here: a listed matter document. Since 2026-12-07 a version that lists
        one is built with that exclusion (``pilot_scope_exclusions``). A version built
        before that day stores none for it, and until 2026-12-08 only the stored ones were
        read, so such a matter still passed triage and was shown ``pilot_scope_met`` as met.
        The exclusion is added here where the intake lists a document and the stored list
        does not hold it. Nothing is written: the stored version stays as it was built.

        The one place that answers it. ``pilot_scope_met``, the hold of the export gate and
        the ``scope_exclusions`` of a reviewer's view ask here, and the shared contract
        reads the view, so none of them can say of one matter what another does not.
        """

        exclusions = list(body.scope_exclusions)
        if body.intake.matter.documents and LISTED_DOCUMENT_EXCLUSION not in exclusions:
            exclusions.append(LISTED_DOCUMENT_EXCLUSION)
        return exclusions

    def _ev_pilot_scope_met(self, ctx: _Ctx) -> tuple[bool, str]:
        """The pilot scope hold. ``complete_triage`` asks it, and ``approve`` since 2026-11-30.

        The exclusions are the ones of the version (``_scope_exclusions``), which the
        export gate holds a package on as well (``_eligibility``). An amendment after
        triage can bring a matter under one. Such a matter is not approved: no package
        could be prepared from the approval until the matter is amended again. Since
        2026-12-07 a listed matter document is one of them (``pilot_scope_exclusions``), so
        a matter that lists one does not leave triage, whenever its version was built.
        """

        exclusions = self._scope_exclusions(ctx.body)
        return (not exclusions, "; ".join(exclusions) or "inside the pilot charter")

    def _ev_listed_documents_checked(self, ctx: _Ctx) -> tuple[bool, str]:
        """Whether a final approval of this version would allow export, as far as the
        documents the intake lists decide it. ``approve`` asks it.

        The assessment of the version holds the answer since the version was built: a
        record for each listed document, with the result of its check. The pilot gives the
        assessment no folder to check a listed document in, so each record reads
        ``not_checked``. The review decision that ``approve`` applies does not allow
        export over such a record (``unverified_documents``, the rule the decision itself
        asks), and the export gate then fails its check of the assessment. The gate is not
        asked here. Until 2026-11-30 such a matter was approved and could get no package.
        A version that lists a document fails ``pilot_scope_met`` as well, whenever it was
        built (``_scope_exclusions``).
        """

        unverified = unverified_documents(ctx.body.assessment)
        if not unverified:
            return True, "no listed matter document is unchecked"
        named = ", ".join(f"{record.document_id} ({record.status})" for record in unverified)
        return (
            False,
            f"{named}: a final approval would allow no delivery package over a listed matter "
            "document that was not verified against its recorded hash; amend the matter so "
            "that it lists no such document, or withdraw it",
        )

    def _ev_decision_authority_agreed(self, ctx: _Ctx) -> tuple[bool, str]:
        held, required = ctx.body.intake.decision_authority, ctx.body.required_final_tier
        if not held:
            return False, f"no decision authority recorded; the matter needs {required}"
        if not tier_covers(held, required):
            return False, f"recorded authority {held} does not cover the required {required}"
        return True, f"decision authority {held} covers {required}"

    def _ev_reviewers_available(self, ctx: _Ctx) -> tuple[bool, str]:
        assigned = self._assigned(ctx.connection, ctx.matter_id)
        actors = {
            actor_id: self._actor(ctx.connection, actor_id)
            for ids in assigned.values()
            for actor_id in ids
        }
        problems: list[str] = []
        for role in ("matter_owner", "final_approver"):
            if not assigned.get(role):
                problems.append(f"no {role} assigned")
        approvers = [actors[a] for a in assigned.get("final_approver", [])]
        if approvers and not any(
            tier_covers(a.approval_tier, ctx.body.required_final_tier) for a in approvers
        ):
            problems.append(
                f"assigned final approver does not hold tier {ctx.body.required_final_tier}"
            )
        specialists = [actors[a] for a in assigned.get("specialist_reviewer", [])]
        for specialty in ctx.body.required_specialties:
            if not any(s.specialty == specialty for s in specialists):
                problems.append(f"no specialist reviewer for {specialty}")
        for actor in actors.values():
            if not actor.onboarded:
                problems.append(f"{actor.actor_id} has not completed onboarding")
            if not actor.available:
                problems.append(f"{actor.actor_id} is marked unavailable")
        return (not problems, "; ".join(problems) or "all required reviewers assigned and ready")

    def _ev_revision_reason_recorded(self, ctx: _Ctx) -> tuple[bool, str]:
        comment_ids = ctx.extra.get("comment_ids") or []
        open_ids = {
            c.comment_id for c in self._comments(ctx.connection, ctx.matter_id) if c.state == "open"
        }
        unknown = [c for c in comment_ids if c not in open_ids]
        if not comment_ids:
            return False, "a revision request must name at least one open comment"
        if unknown:
            return False, f"not an open comment on this matter: {', '.join(unknown)}"
        return True, f"{len(comment_ids)} open comment(s) named"

    def _ev_reopening_reason_recorded(self, ctx: _Ctx) -> tuple[bool, str]:
        """The reason ``reopen_review`` needs, counted as the reasons of the triage verbs
        and of a withdrawal are: only the characters a reader sees. A value that is not
        text counts as no reason."""

        reason = ctx.extra.get("reason")
        seen = _visible_length(reason) if isinstance(reason, str) else 0
        if seen < 20:
            return False, f"the reason has {seen} visible characters; at least 20 are needed"
        return True, "reason recorded"

    def _ev_revision_addressed(self, ctx: _Ctx) -> tuple[bool, str]:
        request = ctx.connection.execute(
            "SELECT payload, created_at FROM decisions WHERE matter_id = ? AND kind = "
            "'revision_request' ORDER BY decision_id DESC LIMIT 1",
            (ctx.matter_id,),
        ).fetchone()
        if request is None:
            return False, "no revision request on record"
        what = f"the latest revision request on matter {ctx.matter_id}"
        payload = self._stored_json(
            request["payload"], what, "revision request", {"comment_ids": list}, ctx.matter_id
        )
        if not all(type(comment_id) is str for comment_id in payload["comment_ids"]):
            raise self._unreadable(
                what, "revision request", [("comment_ids", "string_type")], ctx.matter_id
            )
        named = set(payload["comment_ids"])
        owners = set(self._assigned(ctx.connection, ctx.matter_id).get("matter_owner", []))
        pending = [
            c.comment_id
            for c in self._comments(ctx.connection, ctx.matter_id)
            if c.comment_id in named
            and c.state == "open"
            and not any(
                r.author_id in owners and r.created_at >= request["created_at"] for r in c.responses
            )
        ]
        return (
            not pending,
            (
                f"no matter-owner response yet on: {', '.join(pending)}"
                if pending
                else "every named comment has a matter-owner response"
            ),
        )

    def _ev_changes_decided(self, ctx: _Ctx) -> tuple[bool, str]:
        undecided = [
            c.id
            for c in self._changes(ctx.connection, ctx.matter_id, ctx.version)
            if c.decision not in {"accepted", "rejected", "amended"}
        ]
        return (not undecided, f"undecided: {', '.join(undecided)}" if undecided else "all decided")

    def _ev_no_open_blockers(self, ctx: _Ctx) -> tuple[bool, str]:
        blocking = [
            f"{c.comment_id} ({c.kind}, {c.anchor_status})"
            for c in self._comments(ctx.connection, ctx.matter_id)
            if c.blocking
        ]
        return (not blocking, "open: " + ", ".join(blocking) if blocking else "none open")

    def _ev_specialist_signoffs_current(self, ctx: _Ctx) -> tuple[bool, str]:
        missing = [
            d.requirement
            for d in self._required_decisions(ctx)
            if d.requirement.startswith("specialist_signoff")
            and (
                d.actor_id is None
                or d.invalidated
                or d.version != ctx.version
                or d.content_hash != self._current_content_hash(ctx.body, ctx.version_row)
            )
        ]
        return (
            not missing,
            "missing or stale: " + ", ".join(missing) if missing else "all current",
        )

    def _ev_approver_authorised(self, ctx: _Ctx) -> tuple[bool, str]:
        actor, required = ctx.actor, ctx.body.required_final_tier
        if not tier_covers(actor.approval_tier, required):
            return False, f"{actor.actor_id} holds tier {actor.approval_tier}, {required} required"
        assigned = self._assigned(ctx.connection, ctx.matter_id)
        others = set(assigned.get("business_requester", [])) | set(assigned.get("matter_owner", []))
        if actor.actor_id in others:
            return False, "the approver is also requester or matter owner on this matter"
        deciders = {c.decided_by for c in self._changes(ctx.connection, ctx.matter_id, ctx.version)}
        if actor.actor_id in deciders:
            return False, "the approver decided a change on this matter"
        return True, f"{actor.actor_id} holds tier {actor.approval_tier}"

    def _ev_export_gate_passes(self, ctx: _Ctx) -> tuple[bool, str]:
        eligibility = self._eligibility(ctx, "delivery_package")
        return (eligibility.eligible, "; ".join(eligibility.reasons()) or "eligible")

    @staticmethod
    def _latest_delivery_manifest(ctx: _Ctx) -> sqlite3.Row | None:
        row: sqlite3.Row | None = ctx.connection.execute(
            "SELECT * FROM deliverable_manifests WHERE matter_id = ? AND kind = "
            "'delivery_package' ORDER BY manifest_id DESC LIMIT 1",
            (ctx.matter_id,),
        ).fetchone()
        return row

    def _ev_delivery_manifest_current(self, ctx: _Ctx) -> tuple[bool, str]:
        manifest = self._latest_delivery_manifest(ctx)
        if manifest is None:
            return False, "no delivery package has been prepared"
        if manifest["version"] != ctx.version or manifest["review_hash"] != self._review_hash(ctx):
            return False, "the delivery package was prepared for an earlier reviewed state"
        eligibility = self._eligibility(ctx, "delivery_package")
        if not eligibility.eligible:
            return False, "; ".join(eligibility.reasons())
        return True, f"delivery manifest {manifest['manifest_id']} matches version {ctx.version}"

    def _ev_acceptance_recorded(self, ctx: _Ctx) -> tuple[bool, str]:
        note = " ".join(str(ctx.extra.get("note") or "").split())
        return (
            len(note) >= 20,
            "acceptance note recorded" if len(note) >= 20 else "note too short",
        )

    def _ev_closure_reason_recorded(self, ctx: _Ctx) -> tuple[bool, str]:
        seen = _visible_length(str(ctx.extra.get("reason") or ""))
        if seen < 20:
            return False, f"the reason has {seen} visible characters; at least 20 are needed"
        return True, "reason recorded; the requester sees it"

    def _ev_duplicate_original_visible(self, ctx: _Ctx) -> tuple[bool, str]:
        original = " ".join(str(ctx.extra.get("original_matter_id") or "").split())
        if not original:
            return False, "name the matter this one duplicates"
        if original == ctx.matter_id:
            return False, "a matter cannot be a duplicate of itself"
        row = ctx.connection.execute(
            "SELECT * FROM matters WHERE matter_id = ?", (original,)
        ).fetchone()
        # An unknown matter and one the owner may not see get the same answer, so the
        # refusal says nothing about matters outside the owner's view.
        if row is None or not self._can_read(ctx.connection, ctx.actor, row):
            return False, f"no matter {original} is visible to you"
        if row["state"] == "duplicate":
            return False, f"{original} is itself a duplicate; name the matter it duplicates"
        return True, f"{original} is visible to you and is not a duplicate"

    # ------------------------------------------------------------- eligibility

    def _required_decisions(self, ctx: _Ctx) -> list[RequiredDecision]:
        assigned = self._assigned(ctx.connection, ctx.matter_id)
        rows = ctx.connection.execute(
            "SELECT * FROM decisions WHERE matter_id = ? AND kind IN "
            "('specialist_signoff', 'final_approval') ORDER BY decision_id DESC",
            (ctx.matter_id,),
        ).fetchall()

        def latest(kind: str, accept) -> sqlite3.Row | None:
            for row in rows:
                if row["kind"] != kind:
                    continue
                actor = self._actor(ctx.connection, row["actor_id"], decided_on=ctx.matter_id)
                # A decision only counts while its author is still assigned in that role.
                if actor.actor_id in assigned.get(actor.role, []) and accept(actor):
                    return row
            return None

        def as_required(requirement: str, row: sqlite3.Row | None, binds: bool) -> RequiredDecision:
            if row is None:
                return RequiredDecision(requirement=requirement, binds_review_hash=binds)
            return RequiredDecision(
                requirement=requirement,
                binds_review_hash=binds,
                actor_id=row["actor_id"],
                version=row["version"],
                content_hash=row["content_hash"],
                review_hash=row["review_hash"],
                invalidated=row["invalidated_at"] is not None,
            )

        required = [
            as_required(
                f"specialist_signoff:{specialty}",
                latest("specialist_signoff", lambda a, s=specialty: a.specialty == s),
                False,
            )
            for specialty in ctx.body.required_specialties
        ]
        tier = ctx.body.required_final_tier
        required.append(
            as_required(
                f"final_approval:{tier}",
                latest("final_approval", lambda a: tier_covers(a.approval_tier, tier)),
                True,
            )
        )
        return required

    def _eligibility(self, ctx: _Ctx, kind: ExportKind) -> ExportEligibility:
        """Build the gate context from stored data and run the single check."""

        body, row = ctx.body, ctx.version_row
        comments = self._comments(ctx.connection, ctx.matter_id)
        changes = self._changes(ctx.connection, ctx.matter_id, ctx.version)
        open_items = [
            f"{c.kind} {c.comment_id} on {c.anchor_kind} {c.anchor_id} ({c.anchor_status})"
            for c in comments
            if c.blocking
        ]
        # A comment the matter's records name and the store does not hold was lost, and
        # with it whatever it held open. No package is prepared over that.
        open_items += [
            f"hold: comment {lost} is named in the records of this matter and is not in the store"
            for lost in self._comments_not_in_store(ctx.connection, ctx.matter_id, [body])
        ]
        open_items += [f"hold: {reason}" for reason in self._scope_exclusions(body)]
        problem = self._document_problem(ctx)
        if problem is not None:
            open_items.append(
                f"hold: the document of version {ctx.version} was not read: {problem}"
            )
        open_items += [
            f"hold: source {s.source_ref.split(':', 1)[0]}: requires review"
            for s in body.assessment.source_verifications
            if s.status == "warning"
        ]
        current_hash = self._current_content_hash(body, row)
        reviewed = compute_review_hash(current_hash, changes, comments)
        required = self._required_decisions(ctx)
        # Given to the gate only for a final approval that is not bound to the reviewed
        # state as it is and was given under the earlier recipe, so that the gate does not
        # say of it that it predates a later change. An approval that counts asks nothing.
        earlier = next(
            (
                decision.review_hash
                for decision in required
                if decision.binds_review_hash
                and decision.actor_id is not None
                and decision.review_hash != reviewed
                and self._bound_by_the_earlier_recipe(ctx, decision.review_hash, "approved")
            ),
            None,
        )
        context = ExportContext(
            kind=kind,
            assessment=body.assessment,
            change_set_assessment_id=body.assessment.assessment_id,
            recorded_document_sha256=row["document_sha256"],
            actual_document_sha256=hashlib.sha256(row["document_blob"]).hexdigest(),
            change_decisions={c.id: c.decision for c in changes},
            stateful=StatefulContext(
                matter_id=ctx.matter_id,
                matter_state=ctx.matter["state"],
                current_version=ctx.version,
                current_content_hash=current_hash,
                assessment_version=body.version,
                assessment_content_hash=body.assessed_content_hash,
                current_review_hash=reviewed,
                earlier_review_hash=earlier,
                open_blocking_items=open_items,
                required_decisions=required,
                matter_chain=self.store.verify_chain(ctx.connection, ctx.matter_id),
            ),
        )
        return evaluate_export_eligibility(context)

    def export_eligibility(
        self, actor_id: str, matter_id: str, kind: ExportKind
    ) -> ExportEligibility:
        with self.store.reading() as connection:
            ctx = self._context(connection, actor_id, matter_id, Stamp())
            if not self._can_read(connection, ctx.actor, ctx.matter):
                raise PermissionDeniedError(f"{actor_id} has no access to matter {matter_id}")
            return self._eligibility(ctx, kind)

    # ------------------------------------------------------- command plumbing

    def _context(
        self, connection: sqlite3.Connection, actor_id: str, matter_id: str, stamp: Stamp
    ) -> _Ctx:
        actor = self._actor(connection, actor_id)
        matter = self._matter(connection, matter_id)
        body, row = self._version(connection, matter_id, matter["current_version"])
        return _Ctx(connection, actor, matter, body, row, stamp, self.clock.now())

    def _event(
        self,
        ctx: _Ctx,
        event_type: str,
        note: str,
        payload: dict[str, Any] | None = None,
        system_ms: float | None = None,
    ) -> None:
        self.store.append_event(
            ctx.connection,
            matter_id=ctx.matter_id,
            event_type=event_type,
            actor_id=ctx.actor.actor_id,
            role=ctx.actor.role,
            note=note,
            occurred_at=ctx.now,
            payload={"version": ctx.version, **(payload or {})},
            fixture_at=ctx.stamp.fixture_at,
            effort_minutes=ctx.stamp.effort_minutes,
            system_ms=system_ms,
        )

    def _decision(
        self,
        ctx: _Ctx,
        kind: str,
        outcome: str,
        note: str,
        *,
        target_id: str | None = None,
        payload: dict[str, Any] | None = None,
        bind_review: bool = False,
    ) -> None:
        ctx.connection.execute(
            "INSERT INTO decisions (matter_id, version, content_hash, review_hash, kind, target_id, "
            "actor_id, role, outcome, note, payload, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ctx.matter_id,
                ctx.version,
                self._current_content_hash(ctx.body, ctx.version_row),
                self._review_hash(ctx) if bind_review else None,
                kind,
                target_id,
                ctx.actor.actor_id,
                ctx.actor.role,
                outcome,
                note,
                canonical(payload or {}),
                ctx.now,
            ),
        )

    def _invalidate(self, ctx: _Ctx, kinds: tuple[str, ...], reason: str) -> int:
        marks = ",".join("?" for _ in kinds)
        cursor = ctx.connection.execute(
            f"UPDATE decisions SET invalidated_at = ?, invalidated_reason = ? WHERE matter_id = ? "
            f"AND invalidated_at IS NULL AND kind IN ({marks})",
            (ctx.now, reason, ctx.matter_id, *kinds),
        )
        return cursor.rowcount

    def _transition(self, ctx: _Ctx, command: str) -> str:
        transition = find_transition(ctx.matter["state"], command)
        if transition is None:
            raise TransitionBlockedError(
                command,
                [
                    {
                        "name": "state",
                        "ok": False,
                        "detail": f"{command} is not allowed from state {ctx.matter['state']}",
                    }
                ],
            )
        if command in TRIAGE_CLAIM_COMMANDS:
            self._check_claim(ctx)
        else:
            self._require_access(ctx, transition.roles)
        ctx.new_state = transition.target
        evidence = self._evidence(ctx, transition.evidence)
        if not all(item["ok"] for item in evidence):
            raise TransitionBlockedError(command, evidence)
        return transition.target

    def _check_claim(self, ctx: _Ctx) -> None:
        """The triage verbs: an onboarded matter owner may claim an unassigned matter."""

        owners = self._assigned(ctx.connection, ctx.matter_id).get("matter_owner", [])
        claimable = not owners or ctx.actor.actor_id in owners
        if ctx.actor.role != "matter_owner" or not ctx.actor.onboarded or not claimable:
            raise PermissionDeniedError(
                f"{ctx.actor.actor_id} cannot triage matter {ctx.matter_id}: only an "
                "onboarded matter owner may claim an unassigned matter"
            )

    @staticmethod
    def _claim(ctx: _Ctx) -> None:
        ctx.connection.execute(
            "INSERT OR IGNORE INTO assignments VALUES (?, 'matter_owner', ?, ?, ?)",
            (ctx.matter_id, ctx.actor.actor_id, ctx.actor.actor_id, ctx.now),
        )

    def _execute(
        self,
        actor_id: str,
        matter_id: str,
        expected_revision: int,
        command: str,
        handler,
        stamp: Stamp | None,
    ) -> dict[str, Any]:
        try:
            with self.store.transaction() as connection:
                ctx = self._context(connection, actor_id, matter_id, stamp or Stamp())
                assigned = self._assigned(connection, matter_id)
                on_matter = any(ctx.actor.actor_id in ids for ids in assigned.values())
                # A triage verb on a matter in triage, which claims it, is the only action
                # open to someone who is not yet on the matter. Outside triage, a closed
                # matter included, they are told only that they are not on it, not which
                # state it is in.
                claiming = command in TRIAGE_CLAIM_COMMANDS and ctx.matter["state"] == "triage"
                if not on_matter and not claiming:
                    raise PermissionDeniedError(
                        f"{ctx.actor.actor_id} is not assigned to matter {matter_id}"
                    )
                if ctx.matter["state"] in TERMINAL_STATES:
                    detail = "the matter is closed"
                    if ctx.matter["state"] != "closed":
                        detail += f" ({ctx.matter['state']})"
                    raise TransitionBlockedError(
                        command, [{"name": "state", "ok": False, "detail": detail}]
                    )
                if ctx.matter["revision"] != expected_revision:
                    raise StaleSubmissionError(expected_revision, ctx.matter["revision"])
                handler(ctx)
                connection.execute(
                    "UPDATE matters SET revision = revision + 1, updated_at = ?, state = ?, "
                    "current_version = ?, closed_outcome = ? WHERE matter_id = ?",
                    (
                        ctx.now,
                        ctx.new_state or ctx.matter["state"],
                        ctx.extra.get("current_version", ctx.version),
                        ctx.extra.get("closed_outcome", ctx.matter["closed_outcome"]),
                        matter_id,
                    ),
                )
                # The answer to a command is the matter as its actor sees it afterwards.
                # It is read here, before the command is committed. A stored row that
                # this view cannot read therefore stops the command with the error that
                # names the row, and nothing is written. Until 2026-12-01 the view was
                # read after the command was committed: the command was recorded, a
                # matter closed for example, and the caller was answered the error.
                # The two exports write files, which no rollback takes back, so they
                # read this view once before they write
                # (``_read_the_answer_before_a_file_is_written``).
                view = self._view(connection, actor_id, matter_id)
        except (TransitionBlockedError, PermissionDeniedError, ExportBlockedError) as error:
            self._record_refusal(actor_id, matter_id, command, error, stamp or Stamp())
            raise
        return view

    def _record_refusal(
        self, actor_id: str, matter_id: str, command: str, error: Exception, stamp: Stamp
    ) -> None:
        """Log a refused command on the matter's chain without changing the matter."""

        with self.store.transaction() as connection:
            if (
                connection.execute(
                    "SELECT 1 FROM matters WHERE matter_id = ?", (matter_id,)
                ).fetchone()
                is None
            ):
                return
            known = connection.execute(
                "SELECT body FROM actors WHERE actor_id = ?", (actor_id,)
            ).fetchone()
            role = self._actor_record(known["body"], actor_id).role if known else "unverified"
            self.store.append_event(
                connection,
                matter_id=matter_id,
                event_type="command_refused",
                actor_id=actor_id[:80],
                role=role,
                note=str(error)[:500],
                occurred_at=self.clock.now(),
                payload={"command": command, "error": type(error).__name__},
                fixture_at=stamp.fixture_at,
            )

    # ---------------------------------------------------------------- commands

    def create_matter(
        self,
        actor_id: str,
        intake: PilotIntake,
        document_name: str,
        document: bytes,
        *,
        matter_id: str | None = None,
        playbook: Playbook | None = None,
        stamp: Stamp | None = None,
    ) -> dict[str, Any]:
        """Open a matter. The one way a matter is opened.

        The route of the API, the script runner and the command line that runs a script
        all open a matter here. An id that is given has to be one a new matter may have
        (``new_matter_id_problem``); it is asked first, as text, before the actor is
        looked up, and the answer is the one to a request that cannot be taken as it is
        (``PilotError``). An id that is left out or empty is made here. A store written
        before 2026-12-01 can hold a matter under another id and keeps it.

        An id that differs from the id of a stored matter only in upper and lower case is
        refused as an id that exists is. Where the file system ignores case the two would
        share one export folder, and the export of one matter would be written over the
        files a manifest of the other names.
        """

        stamp = stamp or Stamp()
        if matter_id is not None and matter_id != "":
            problem = new_matter_id_problem(matter_id)
            if problem is not None:
                raise PilotError(problem)
        with self.store.transaction() as connection:
            actor = self._actor(connection, actor_id)
            if actor.role != "business_requester":
                raise PermissionDeniedError("only a business requester may open a matter")
            problem = signature_date_problem(intake.facts, may_be_empty=True)
            if problem is not None:
                raise InvalidCommandError(problem)
            now = self.clock.now()
            digest = hashlib.sha256((intake.matter.title + now).encode()).hexdigest()[:8]
            matter_id = matter_id or f"PM-{digest.upper()}"
            if connection.execute(
                "SELECT 1 FROM matters WHERE matter_id = ?", (matter_id,)
            ).fetchone():
                raise InvalidCommandError(f"matter {matter_id} already exists")
            other = connection.execute(
                "SELECT matter_id FROM matters WHERE lower(matter_id) = lower(?) "
                "ORDER BY matter_id LIMIT 1",
                (matter_id,),
            ).fetchone()
            if other is not None:
                raise InvalidCommandError(
                    f"matter {other['matter_id']} already exists, and {matter_id} differs "
                    "from it only in upper and lower case: the two would share one export "
                    "folder where the file system ignores case"
                )
            connection.execute(
                "INSERT INTO matters (matter_id, title, state, current_version, revision, "
                "created_at, updated_at) VALUES (?, ?, 'intake', 1, 1, ?, ?)",
                (matter_id, intake.matter.title, now, now),
            )
            connection.execute(
                "INSERT INTO assignments (matter_id, role, actor_id, assigned_by, assigned_at) "
                "VALUES (?, 'business_requester', ?, ?, ?)",
                (matter_id, actor_id, actor_id, now),
            )
            body, system_ms = self._build_version(
                connection,
                matter_id=matter_id,
                version=1,
                intake=intake,
                document_name=document_name,
                document=document,
                playbook=playbook or load_playbook(),
                created_by=actor_id,
                reason="initial intake",
                now=now,
            )
            self.store.append_event(
                connection,
                matter_id=matter_id,
                event_type="matter_created",
                actor_id=actor_id,
                role=actor.role,
                note="Matter opened; assessment, parent routing and playbook proposals generated.",
                occurred_at=now,
                payload={
                    "version": 1,
                    "required_facts": len(REQUIRED_FACTS),
                    "missing_facts": body.missing_facts,
                },
                fixture_at=stamp.fixture_at,
                effort_minutes=stamp.effort_minutes,
                system_ms=system_ms,
            )
        return self.view_matter(actor_id, matter_id)

    def submit_intake(self, actor_id, matter_id, expected_revision, *, stamp=None):
        def handler(ctx: _Ctx) -> None:
            self._transition(ctx, "submit_intake")
            self._event(ctx, "intake_submitted", "Intake submitted for triage.")

        return self._execute(
            actor_id, matter_id, expected_revision, "submit_intake", handler, stamp
        )

    def complete_triage(self, actor_id, matter_id, expected_revision, *, stamp=None):
        def handler(ctx: _Ctx) -> None:
            self._transition(ctx, "complete_triage")
            self._claim(ctx)
            self._event(
                ctx,
                "triage_completed",
                "Triage confirmed; matter owner claimed the matter.",
                {
                    "queue": ctx.body.routing.queue,
                    "required_final_tier": ctx.body.required_final_tier,
                    "required_specialties": ctx.body.required_specialties,
                },
            )

        return self._execute(
            actor_id, matter_id, expected_revision, "complete_triage", handler, stamp
        )

    def decline(self, actor_id, matter_id, expected_revision, *, reason, stamp=None):
        """Close a matter in triage without review. A person types the reason."""

        def handler(ctx: _Ctx) -> None:
            ctx.extra["reason"] = reason
            self._transition(ctx, "decline")
            text = " ".join(str(reason).split())
            self._claim(ctx)
            ctx.extra["closed_outcome"] = "declined_by_legal"
            self._decision(ctx, "decline", "declined", text)
            self._event(ctx, "matter_declined", text)

        return self._execute(actor_id, matter_id, expected_revision, "decline", handler, stamp)

    def mark_duplicate(
        self, actor_id, matter_id, expected_revision, *, original_matter_id, reason, stamp=None
    ):
        """Close a matter in triage as a duplicate of another matter the owner can see."""

        def handler(ctx: _Ctx) -> None:
            ctx.extra["original_matter_id"] = original_matter_id
            ctx.extra["reason"] = reason
            self._transition(ctx, "mark_duplicate")
            original = " ".join(str(original_matter_id).split())
            text = " ".join(str(reason).split())
            self._claim(ctx)
            ctx.extra["closed_outcome"] = "duplicate_of_another_matter"
            self._decision(ctx, "duplicate", "duplicate", text, target_id=original)
            self._event(ctx, "matter_marked_duplicate", text, {"original_matter_id": original})

        return self._execute(
            actor_id, matter_id, expected_revision, "mark_duplicate", handler, stamp
        )

    def _snooze_now(self, ctx: _Ctx) -> tuple[str, str, list[dict[str, Any]]]:
        """The clock this command is timed on, its "now", and the matter's events.

        The scripted time when the command carries one and the matter is on the scripted
        clock; otherwise the time the server records, as the readers will see it.
        """

        events = self._event_rows(ctx.connection, ctx.matter_id)[1]
        counted = [e for e in events if e["event_type"] != "command_refused"]
        if ctx.stamp.fixture_at and all(e["fixture_at"] for e in counted):
            return "fixture_at", ctx.stamp.fixture_at, events
        return "occurred_at", ctx.now, events

    def snooze(
        self,
        actor_id,
        matter_id,
        expected_revision,
        *,
        reason,
        until=None,
        question=None,
        stamp=None,
    ):
        """Pause a matter in triage until a time or until the requester answers a question.

        A recorded pause, not a state: the matter stays in triage, and nothing happens
        when the time passes. The requester sees the reason, and the question if there is
        one (ADR 0010).
        """

        def handler(ctx: _Ctx) -> None:
            if ctx.matter["state"] != "triage":
                raise TransitionBlockedError(
                    "snooze",
                    [
                        {
                            "name": "state",
                            "ok": False,
                            "detail": f"snooze is allowed in triage only, not in state {ctx.matter['state']}",
                        }
                    ],
                )
            self._check_claim(ctx)
            text = _require_visible_text(str(reason or ""), 20, "snooze reason")
            clock, now, events = self._snooze_now(ctx)
            if active_snooze(events, clock, now):
                raise InvalidCommandError("the matter is already snoozed; end that snooze first")
            wanted_until = " ".join(str(until or "").split())
            wanted_question = " ".join(str(question or "").split())
            if bool(wanted_until) == bool(wanted_question):
                raise InvalidCommandError(
                    "a snooze needs exactly one of: until (a time) or question (for the requester)"
                )
            payload: dict[str, Any]
            if wanted_until:
                moment, start = parse_time(wanted_until), parse_time(now)
                if moment is None or start is None:
                    raise InvalidCommandError(
                        "until must be a date and time with a time zone, for example "
                        "2026-11-20T09:00:00+01:00"
                    )
                latest = start + timedelta(days=SNOOZE_MAX_DAYS)
                if moment <= start:
                    raise InvalidCommandError(f"until must be later than now ({utc_text(start)})")
                if moment > latest:
                    raise InvalidCommandError(
                        f"a snooze lasts at most {SNOOZE_MAX_DAYS} days, until {utc_text(latest)}"
                    )
                payload = {"until": utc_text(moment)}
            else:
                # Counted as typed, like the reason, and kept as `wanted_question` reads.
                payload = {"question": _require_visible_text(str(question or ""), 10, "question")}
            self._claim(ctx)
            self._event(ctx, "matter_snoozed", text, payload)

        return self._execute(actor_id, matter_id, expected_revision, "snooze", handler, stamp)

    def answer_snooze(self, actor_id, matter_id, expected_revision, *, answer, stamp=None):
        """The requester answers the question a snooze is waiting on, which ends it."""

        def handler(ctx: _Ctx) -> None:
            self._require_access(ctx, ("business_requester",))
            clock, now, events = self._snooze_now(ctx)
            snooze = active_snooze(events, clock, now)
            if snooze is None or not snooze["question"]:
                raise InvalidCommandError("no snooze question is waiting for an answer")
            self._event(
                ctx, "snooze_answered", _require_visible_text(str(answer or ""), 10, "answer")
            )

        return self._execute(
            actor_id, matter_id, expected_revision, "answer_snooze", handler, stamp
        )

    def end_snooze(self, actor_id, matter_id, expected_revision, *, stamp=None):
        """The matter owner ends a running snooze; the matter stays in triage."""

        def handler(ctx: _Ctx) -> None:
            self._require_access(ctx, ("matter_owner",))
            clock, now, events = self._snooze_now(ctx)
            if active_snooze(events, clock, now) is None:
                raise InvalidCommandError("the matter is not snoozed")
            self._event(ctx, "snooze_ended", "Snooze ended by the matter owner.")

        return self._execute(actor_id, matter_id, expected_revision, "end_snooze", handler, stamp)

    def assign(self, actor_id, matter_id, expected_revision, *, role, assignee_id, stamp=None):
        def handler(ctx: _Ctx) -> None:
            self._require_access(ctx, ("matter_owner",))
            if ctx.matter["state"] in {"intake", "triage"}:
                raise InvalidCommandError("reviewers are assigned after triage")
            if role not in {"specialist_reviewer", "final_approver"}:
                raise InvalidCommandError(
                    "only specialist reviewers and final approvers are assigned"
                )
            assignee = self._actor(ctx.connection, assignee_id)
            if assignee.role != role:
                raise InvalidCommandError(f"{assignee_id} holds role {assignee.role}, not {role}")
            if role == "final_approver":
                ctx.connection.execute(
                    "DELETE FROM assignments WHERE matter_id = ? AND role = 'final_approver'",
                    (ctx.matter_id,),
                )
            ctx.connection.execute(
                "INSERT OR IGNORE INTO assignments VALUES (?, ?, ?, ?, ?)",
                (ctx.matter_id, role, assignee_id, ctx.actor.actor_id, ctx.now),
            )
            self._event(
                ctx,
                "reviewer_assigned",
                f"{assignee_id} assigned as {role}.",
                {"role": role, "assignee": assignee_id},
            )

        return self._execute(actor_id, matter_id, expected_revision, "assign", handler, stamp)

    def start_review(self, actor_id, matter_id, expected_revision, *, stamp=None):
        def handler(ctx: _Ctx) -> None:
            self._transition(ctx, "start_review")
            self._event(ctx, "review_started", "Readiness check passed; review opened.")

        return self._execute(actor_id, matter_id, expected_revision, "start_review", handler, stamp)

    def comment(
        self,
        actor_id,
        matter_id,
        expected_revision,
        *,
        anchor_kind,
        anchor_id,
        body,
        severity="note",
        stamp=None,
    ):
        def handler(ctx: _Ctx) -> None:
            self._require_access(ctx, REVIEW_ROLES)
            if ctx.matter["state"] not in COMMENT_STATES:
                raise InvalidCommandError(f"comments are not open in state {ctx.matter['state']}")
            excerpt = self._anchor_excerpt(ctx, anchor_kind, anchor_id)
            sequence = len(self._comments(ctx.connection, ctx.matter_id)) + 1
            comment = Comment(
                comment_id=f"c-{sequence:03d}",
                matter_id=ctx.matter_id,
                anchor_kind=anchor_kind,
                anchor_id=anchor_id,
                anchor_excerpt=excerpt,
                created_on_version=ctx.version,
                author_id=ctx.actor.actor_id,
                author_role=ctx.actor.role,
                severity=severity,
                body=_require_text(body, 10, "comment body"),
                created_at=ctx.now,
            )
            self._save_comment(ctx.connection, ctx.matter_id, comment)
            self._event(
                ctx,
                "comment_added",
                f"{severity} comment on {anchor_kind} {anchor_id}.",
                {"comment_id": comment.comment_id, "severity": severity},
            )

        try:
            return self._execute(actor_id, matter_id, expected_revision, "comment", handler, stamp)
        except ValidationError as error:
            raise InvalidCommandError(str(error)) from error

    def _anchor_excerpt(self, ctx: _Ctx, anchor_kind: str, anchor_id: str) -> str:
        """A comment must point at something that exists in the current version."""

        if anchor_kind == "finding":
            match = next(
                (
                    f
                    for f in self._findings(ctx.connection, ctx.matter_id, ctx.version)
                    if f.key == anchor_id
                ),
                None,
            )
            if match:
                return match.summary
        elif anchor_kind == "change":
            change = next(
                (
                    c
                    for c in self._changes(ctx.connection, ctx.matter_id, ctx.version)
                    if c.id == anchor_id
                ),
                None,
            )
            if change:
                return f"{change.original_text} -> {change.final_text}"
        elif anchor_kind == "deliverable_section" and anchor_id in DELIVERABLE_SECTIONS:
            return anchor_id.replace("_", " ")
        elif anchor_kind == "source_span" and (index := self._document(ctx)) is not None:
            paragraph = next(
                (p for p in index.paragraphs if f"para:{p.text_hash}" == anchor_id), None
            )
            if paragraph:
                return paragraph.text
        raise InvalidCommandError(
            f"comment anchor {anchor_kind}:{anchor_id} does not exist in version {ctx.version}"
        )

    def _comment_for(self, ctx: _Ctx, comment_id: str) -> Comment:
        comment = next(
            (
                c
                for c in self._comments(ctx.connection, ctx.matter_id)
                if c.comment_id == comment_id
            ),
            None,
        )
        if comment is None:
            raise NotFoundError(f"matter {ctx.matter_id} has no comment {comment_id}")
        return comment

    def respond_comment(
        self,
        actor_id,
        matter_id,
        expected_revision,
        *,
        comment_id,
        body,
        evidence_refs=(),
        stamp=None,
    ):
        def handler(ctx: _Ctx) -> None:
            comment = self._comment_for(ctx, comment_id)
            roles: tuple[Role, ...] = REVIEW_ROLES
            if comment.addressed_to == "business_requester":
                roles = (*REVIEW_ROLES, "business_requester")
            self._require_access(ctx, roles)
            comment.responses.append(
                CommentResponse(
                    author_id=ctx.actor.actor_id,
                    author_role=ctx.actor.role,
                    body=_require_text(body, 10, "response"),
                    evidence_refs=_check_evidence_refs(list(evidence_refs)),
                    created_at=ctx.now,
                )
            )
            self._save_comment(ctx.connection, ctx.matter_id, comment)
            self._event(
                ctx,
                "comment_response_added",
                f"Response on {comment_id}.",
                {"comment_id": comment_id, "kind": comment.kind},
            )

        return self._execute(
            actor_id, matter_id, expected_revision, "respond_comment", handler, stamp
        )

    def resolve_comment(
        self,
        actor_id,
        matter_id,
        expected_revision,
        *,
        comment_id,
        resolution,
        evidence_refs=(),
        stamp=None,
    ):
        def handler(ctx: _Ctx) -> None:
            self._require_access(ctx, REVIEW_ROLES)
            comment = self._comment_for(ctx, comment_id)
            if comment.state != "open":
                raise InvalidCommandError(f"comment {comment_id} is not open")
            refs = _check_evidence_refs(list(evidence_refs))
            actor = ctx.actor
            if comment.kind == "coverage_gap":
                allowed = actor.role in {"matter_owner", "final_approver"}
            elif comment.kind == "clarification":
                allowed = actor.actor_id == comment.author_id
                if not any(r.author_role == comment.addressed_to for r in comment.responses):
                    raise InvalidCommandError(
                        "the clarification has no answer from its addressee yet"
                    )
            elif comment.severity == "critical":
                # The person whose work is criticised cannot close the criticism.
                allowed = actor.actor_id == comment.author_id or actor.role == "final_approver"
            else:
                allowed = True
            if not allowed:
                raise PermissionDeniedError(
                    f"{actor.actor_id} may not resolve {comment.kind} {comment_id}"
                )
            if comment.blocking and not refs:
                raise InvalidCommandError(
                    "resolving a blocking comment requires supporting evidence"
                )
            comment.state = "resolved"
            comment.resolution = _require_text(resolution, 10, "resolution")
            comment.resolution_evidence = refs
            comment.resolved_by, comment.resolved_at = actor.actor_id, ctx.now
            self._save_comment(ctx.connection, ctx.matter_id, comment)
            self._event(
                ctx,
                "comment_resolved",
                f"{comment_id} resolved.",
                {"comment_id": comment_id, "kind": comment.kind, "evidence_refs": refs},
            )

        return self._execute(
            actor_id, matter_id, expected_revision, "resolve_comment", handler, stamp
        )

    def reopen_comment(
        self, actor_id, matter_id, expected_revision, *, comment_id, reason, stamp=None
    ):
        def handler(ctx: _Ctx) -> None:
            self._require_access(ctx, REVIEW_ROLES)
            comment = self._comment_for(ctx, comment_id)
            if comment.state != "resolved":
                raise InvalidCommandError(f"comment {comment_id} is not resolved")
            comment.state, comment.reopen_count = "open", comment.reopen_count + 1
            comment.responses.append(
                CommentResponse(
                    author_id=ctx.actor.actor_id,
                    author_role=ctx.actor.role,
                    body="Reopened: " + _require_text(reason, 10, "reopen reason"),
                    created_at=ctx.now,
                )
            )
            self._save_comment(ctx.connection, ctx.matter_id, comment)
            self._event(
                ctx, "comment_reopened", f"{comment_id} reopened.", {"comment_id": comment_id}
            )

        return self._execute(
            actor_id, matter_id, expected_revision, "reopen_comment", handler, stamp
        )

    def decide_change(
        self,
        actor_id,
        matter_id,
        expected_revision,
        *,
        change_id,
        outcome,
        reason="",
        amended_text=None,
        source_support_confirmed=False,
        stamp=None,
    ):
        def handler(ctx: _Ctx) -> None:
            self._require_access(ctx, ("matter_owner", "specialist_reviewer"))
            if ctx.matter["state"] not in DECISION_STATES:
                raise InvalidCommandError(
                    f"changes cannot be decided in state {ctx.matter['state']}"
                )
            changes = self._changes(ctx.connection, ctx.matter_id, ctx.version)
            change = next((c for c in changes if c.id == change_id), None)
            if change is None:
                raise NotFoundError(f"version {ctx.version} has no change {change_id}")
            actor = ctx.actor
            # Specialist clauses are decided by that specialist, all others by the owner.
            if change.specialist_role and actor.specialty != change.specialist_role:
                raise PermissionDeniedError(
                    f"{change_id} needs a decision from {change.specialist_role}"
                )
            if not change.specialist_role and actor.role != "matter_owner":
                raise PermissionDeniedError(f"{change_id} is decided by the matter owner")
            previous = {
                "decision": change.decision,
                "amended_text": change.amended_text,
                "reason": change.decision_reason,
            }
            text = " ".join((reason or "").split())
            if outcome == "accepted":
                change.amended_text = None
            elif outcome == "rejected":
                text = _require_text(reason, 20, "reason for keeping the counterparty wording")
                change.amended_text = None
            elif outcome == "amended":
                text = _require_text(reason, 20, "reason for the amended wording")
                wording = " ".join((amended_text or "").split())
                if not wording or wording == change.proposed_text:
                    raise InvalidCommandError(
                        "an amendment needs wording that differs from the proposal"
                    )
                if has_non_xml_char(wording):
                    raise InvalidCommandError(
                        "the amended wording holds characters a Word document cannot hold"
                    )
                change.amended_text = wording
            elif outcome == "clarification_requested":
                text = _require_visible_text(reason, 10, "clarification question")
            else:
                raise InvalidCommandError(
                    "outcome must be accepted, rejected, amended or clarification_requested"
                )
            if outcome in {"accepted", "amended"} and not source_support_confirmed:
                raise InvalidCommandError(
                    "confirm that you checked the cited source supports the wording; the "
                    "automated checks do not establish that"
                )
            change.decision, change.decision_reason = outcome, text or None
            change.decided_by, change.decided_at = actor.actor_id, ctx.now
            change.source_support_confirmed_by = (
                actor.actor_id if source_support_confirmed else None
            )
            change.carried_from_version = None
            self._save_change(ctx.connection, ctx.matter_id, ctx.version, change)
            self._decision(
                ctx,
                "change_decision",
                outcome,
                text or "accepted as proposed",
                target_id=change_id,
                payload={
                    "previous": previous,
                    "original_text": change.original_text,
                    "proposed_text": change.proposed_text,
                    "amended_text": change.amended_text,
                    "source_support_confirmed": bool(source_support_confirmed),
                },
            )
            payload: dict[str, Any] = {"change_id": change_id, "outcome": outcome}
            if outcome == "clarification_requested":
                sequence = len(self._comments(ctx.connection, ctx.matter_id)) + 1
                clarification = Comment(
                    comment_id=f"c-{sequence:03d}",
                    matter_id=ctx.matter_id,
                    kind="clarification",
                    anchor_kind="change",
                    anchor_id=change_id,
                    anchor_excerpt=f"{change.original_text} -> {change.proposed_text}",
                    created_on_version=ctx.version,
                    author_id=actor.actor_id,
                    author_role=actor.role,
                    addressed_to="business_requester",
                    severity="major",
                    body=text,
                    created_at=ctx.now,
                )
                self._save_comment(ctx.connection, ctx.matter_id, clarification)
                payload["comment_id"] = clarification.comment_id
            self._event(ctx, "change_decided", f"{change_id}: {outcome}.", payload)

        return self._execute(
            actor_id, matter_id, expected_revision, "decide_change", handler, stamp
        )

    def specialist_signoff(self, actor_id, matter_id, expected_revision, *, note, stamp=None):
        def handler(ctx: _Ctx) -> None:
            self._require_access(ctx, ("specialist_reviewer",))
            if ctx.matter["state"] != "review":
                raise InvalidCommandError("a specialist signs off while the matter is in review")
            text = _require_text(note, 20, "sign-off note")
            pending = [
                c.id
                for c in self._changes(ctx.connection, ctx.matter_id, ctx.version)
                if c.specialist_role == ctx.actor.specialty
                and c.decision not in {"accepted", "rejected", "amended"}
            ]
            if pending:
                raise InvalidCommandError(f"undecided specialist changes: {', '.join(pending)}")
            self._decision(
                ctx,
                "specialist_signoff",
                "signed_off",
                text,
                payload={"specialty": ctx.actor.specialty},
            )
            self._event(
                ctx,
                "specialist_signed_off",
                f"{ctx.actor.specialty} sign-off on version {ctx.version}.",
            )

        return self._execute(
            actor_id, matter_id, expected_revision, "specialist_signoff", handler, stamp
        )

    def request_revision(
        self, actor_id, matter_id, expected_revision, *, comment_ids, note, stamp=None
    ):
        def handler(ctx: _Ctx) -> None:
            ctx.extra["comment_ids"] = list(comment_ids)
            text = _require_text(note, 20, "revision reason")
            self._transition(ctx, "request_revision")
            withdrawn = self._invalidate(
                ctx, ("final_approval",), f"revision requested by {ctx.actor.actor_id}"
            )
            ctx.body.assessment = apply_review_decision(
                ctx.body.assessment,
                ReviewDecision(
                    reviewer=ctx.actor.display_name, state="revision_requested", note=text
                ),
                decided_at=ctx.now,
            )
            self._save_body(ctx)
            self._decision(
                ctx,
                "revision_request",
                "revision_requested",
                text,
                payload={"comment_ids": list(comment_ids)},
            )
            self._event(
                ctx,
                "revision_requested",
                text,
                {"comment_ids": list(comment_ids), "approvals_withdrawn": withdrawn},
            )

        return self._execute(
            actor_id, matter_id, expected_revision, "request_revision", handler, stamp
        )

    def reopen_review(self, actor_id, matter_id, expected_revision, *, reason, stamp=None):
        """Reopen the review of an approved matter directly. A reviewer types the reason.

        From ``approved`` and from ``ready_for_delivery`` to ``review``, for the roles that
        may request a revision, whether or not the approval still counts (ADR 0014, the
        owner's decision of 2026-12-01). It is the way to a new approval where nothing has
        to be revised: no comment is named, and no revision is requested, answered or
        submitted.

        It does to the final approval what ``request_revision`` does. Every final approval
        of the matter is cancelled in the decision record, so no way back to a state in
        which ``approve`` is open leaves an earlier approval standing
        (``_bound_by_the_earlier_recipe`` relies on that). The assessment of the version
        gets a review decision in the same step, so it is not left approved or exportable
        once its approval is cancelled; it reads ``needs_review``, because no revision was
        requested. A specialist sign-off is left as it is, as a revision request leaves it:
        it is bound to the version and its content, which do not change here. A package
        that was prepared stays stored and is no longer offered. One event records the
        actor and the reason. Nothing else changes: no version, no comment, no assignment
        and no row of the decision record is added.
        """

        def handler(ctx: _Ctx) -> None:
            ctx.extra["reason"] = reason
            left = ctx.matter["state"]
            self._transition(ctx, "reopen_review")
            text = " ".join(str(reason).split())
            withdrawn = self._invalidate(
                ctx, ("final_approval",), f"review reopened by {ctx.actor.actor_id}"
            )
            ctx.body.assessment = apply_review_decision(
                ctx.body.assessment,
                ReviewDecision(
                    reviewer=f"{ctx.actor.display_name} [{ctx.actor.actor_id}, simulated role]",
                    state="needs_review",
                    note=f"Review reopened: {text}",
                ),
                decided_at=ctx.now,
            )
            self._save_body(ctx)
            self._event(
                ctx,
                "review_reopened",
                text,
                {"from_state": left, "approvals_withdrawn": withdrawn},
            )

        return self._execute(
            actor_id, matter_id, expected_revision, "reopen_review", handler, stamp
        )

    def submit_revision(self, actor_id, matter_id, expected_revision, *, note, stamp=None):
        def handler(ctx: _Ctx) -> None:
            text = _require_text(note, 20, "revision note")
            self._transition(ctx, "submit_revision")
            self._event(ctx, "revision_submitted", text)

        return self._execute(
            actor_id, matter_id, expected_revision, "submit_revision", handler, stamp
        )

    def resume_review(self, actor_id, matter_id, expected_revision, *, stamp=None):
        def handler(ctx: _Ctx) -> None:
            self._transition(ctx, "resume_review")
            self._event(ctx, "review_resumed", "Review resumed on the revised matter.")

        return self._execute(
            actor_id, matter_id, expected_revision, "resume_review", handler, stamp
        )

    def approve(self, actor_id, matter_id, expected_revision, *, note, stamp=None):
        def handler(ctx: _Ctx) -> None:
            text = _require_text(note, 30, "approval note")
            self._transition(ctx, "approve")
            # The parent assessment and the pilot decision are approved in one step,
            # so neither can be approved without the other. The assessment's audit entry
            # takes the command's time, the time the approval event records.
            ctx.body.assessment = apply_review_decision(
                ctx.body.assessment,
                ReviewDecision(
                    reviewer=f"{ctx.actor.display_name} [{ctx.actor.actor_id}, simulated role]",
                    state="approved",
                    note=text,
                ),
                decided_at=ctx.now,
            )
            self._save_body(ctx)
            self._decision(
                ctx,
                "final_approval",
                "approved",
                text,
                payload={"tier": ctx.actor.approval_tier},
                bind_review=True,
            )
            self._event(
                ctx,
                "approved",
                f"Final approval on version {ctx.version}.",
                {"tier": ctx.actor.approval_tier},
            )

        return self._execute(actor_id, matter_id, expected_revision, "approve", handler, stamp)

    def amend_matter(
        self,
        actor_id,
        matter_id,
        expected_revision,
        *,
        reason,
        facts=None,
        instructions=None,
        matter_fields=None,
        routing_fields=None,
        decision_authority=None,
        document_name=None,
        document=None,
        playbook=None,
        stamp=None,
    ):
        """Change matter content. A substantive change creates a new version."""

        def handler(ctx: _Ctx) -> None:
            self._require_access(ctx, ("business_requester", "matter_owner"))
            playbook_changed = (
                playbook is not None and playbook.content_hash() != ctx.body.playbook_hash
            )
            if playbook_changed and ctx.actor.role != "matter_owner":
                raise PermissionDeniedError("only the matter owner may change the playbook")
            text = _require_text(reason, 10, "amendment reason")
            old = ctx.body.intake
            data = old.model_dump(mode="json")
            edits: list[tuple[str, str, str]] = []
            for key, value in (facts or {}).items():
                edits.append((f"fact:{key}", old.facts.get(key, ""), str(value)))
                data["facts"][key] = str(value)
            # A matter that holds an older text keeps it until someone changes this fact.
            if data["facts"].get(SIGNATURE_DATE) != old.facts.get(SIGNATURE_DATE):
                problem = signature_date_problem(
                    data["facts"], may_be_empty=ctx.matter["state"] == "intake"
                )
                if problem is not None:
                    raise InvalidCommandError(problem)
            if instructions is not None:
                edits.append(("instructions", old.instructions, instructions))
                data["instructions"] = instructions
            if decision_authority is not None:
                edits.append(("decision_authority", old.decision_authority, decision_authority))
                data["decision_authority"] = decision_authority
            for key, value in (matter_fields or {}).items():
                name = "source_refs" if key == "source_refs" else f"matter:{key}"
                edits.append((name, canonical(data["matter"].get(key)), canonical(value)))
                data["matter"][key] = value
            for key, value in (routing_fields or {}).items():
                if key not in {
                    "value_band",
                    "personal_data",
                    "non_eea_transfer",
                    "uncapped_liability",
                }:
                    raise InvalidCommandError(f"unknown routing field {key}")
                edits.append((f"routing:{key}", canonical(data[key]), canonical(value)))
                data[key] = value
            new_document = (
                document if document is not None else bytes(ctx.version_row["document_blob"])
            )
            if document is not None:
                edits.append(
                    (
                        "document",
                        ctx.version_row["document_sha256"],
                        hashlib.sha256(document).hexdigest(),
                    )
                )
            new_playbook = playbook or ctx.body.playbook
            if playbook is not None:
                edits.append(("playbook", ctx.body.playbook_hash, playbook.content_hash()))
            try:
                new_intake = PilotIntake.model_validate(data)
            except ValidationError as error:
                raise InvalidCommandError(str(error)) from error
            changed = [(name, before, after) for name, before, after in edits if before != after]
            substantive = [
                name
                for name, before, after in changed
                if is_substantive_change(name, before, after)
            ]
            if not changed:
                raise InvalidCommandError("the amendment changes nothing")
            if not substantive:
                # Recorded in the event log; the reviewed version stays untouched.
                if new_intake.matter.title != old.matter.title:
                    ctx.connection.execute(
                        "UPDATE matters SET title = ? WHERE matter_id = ?",
                        (new_intake.matter.title, ctx.matter_id),
                    )
                self._event(
                    ctx,
                    "non_substantive_edit",
                    text,
                    {"fields": [{"field": n, "before": b, "after": a} for n, b, a in changed]},
                )
                return
            invalidated = self._invalidate(
                ctx,
                ("specialist_signoff", "final_approval"),
                f"substantive change to {', '.join(substantive)} created version {ctx.version + 1}",
            )
            new_version = ctx.version + 1
            _, system_ms = self._build_version(
                ctx.connection,
                matter_id=ctx.matter_id,
                version=new_version,
                intake=new_intake,
                document_name=document_name or ctx.version_row["document_name"],
                document=new_document,
                playbook=new_playbook,
                created_by=ctx.actor.actor_id,
                reason=text,
                now=ctx.now,
            )
            ctx.connection.execute(
                "UPDATE matters SET title = ? WHERE matter_id = ?",
                (new_intake.matter.title, ctx.matter_id),
            )
            if ctx.matter["state"] in REASSESSMENT_SOURCES:
                ctx.new_state = "revised"
            ctx.extra["current_version"] = new_version
            self._event(
                ctx,
                "matter_amended",
                text,
                {
                    "new_version": new_version,
                    "substantive_fields": substantive,
                    "decisions_invalidated": invalidated,
                    "reassessed": True,
                },
                system_ms=system_ms,
            )

        return self._execute(actor_id, matter_id, expected_revision, "amend_matter", handler, stamp)

    def restore_version(
        self, actor_id, matter_id, expected_revision, *, version, reason, stamp=None
    ):
        """Recover an earlier version by copying it forward as a new version."""

        with self.store.reading() as connection:
            body, row = self._version(connection, matter_id, version)
        return self.amend_matter(
            actor_id,
            matter_id,
            expected_revision,
            reason=f"restore version {version}: {reason}",
            facts=body.intake.facts,
            instructions=body.intake.instructions,
            decision_authority=body.intake.decision_authority,
            matter_fields=body.intake.matter.model_dump(mode="json"),
            routing_fields={
                key: getattr(body.intake, key)
                for key in ("value_band", "personal_data", "non_eea_transfer", "uncapped_liability")
            },
            playbook=body.playbook,
            document_name=row["document_name"],
            document=bytes(row["document_blob"]),
            stamp=stamp,
        )

    def _read_the_answer_before_a_file_is_written(self, ctx: _Ctx) -> None:
        """Read the view an export is answered with before the export writes a file.

        A command is answered with the matter as its actor sees it afterwards, and a
        stored row that view cannot read rolls the command back (``_execute``). The rows
        of a command are rolled back with it. The files of an export are not: they are on
        the disk when the handler returns. Until 2026-12-08 ``export_internal_review`` on
        a matter in ``revision_requested`` whose latest revision request could not be read
        was answered that error and left the files of a draft that no manifest and no
        event recorded. So the two exports ask here, once they are allowed and before
        their first file is written, and the error of the row is answered with nothing on
        the disk. The view read here is the one of the matter before the export. The view
        ``_execute`` reads afterwards reads the same stored rows and the two the export
        wrote, the manifest and the event. Reads only.
        """

        self._view(ctx.connection, ctx.actor.actor_id, ctx.matter_id)

    def export_internal_review(self, actor_id, matter_id, expected_revision, *, stamp=None):
        def handler(ctx: _Ctx) -> None:
            self._require_access(ctx, REVIEW_ROLES)
            eligibility = self._eligibility(ctx, "internal_review")
            if not eligibility.eligible:
                raise ExportBlockedError(eligibility)
            self._read_the_answer_before_a_file_is_written(ctx)
            started = time.perf_counter()
            manifest = deliverable.write_internal_review_export(
                self._package_data(ctx, eligibility),
                self._new_export_folder(ctx, "internal_review"),
            )
            self._store_manifest(ctx, "internal_review", manifest)
            self._event(
                ctx,
                "internal_review_exported",
                "Internal review draft written locally.",
                {"files": [f["name"] for f in manifest["files"]]},
                system_ms=round((time.perf_counter() - started) * 1000, 3),
            )

        return self._execute(
            actor_id, matter_id, expected_revision, "export_internal_review", handler, stamp
        )

    def prepare_delivery(self, actor_id, matter_id, expected_revision, *, stamp=None):
        def handler(ctx: _Ctx) -> None:
            self._transition(ctx, "prepare_delivery")
            eligibility = self._eligibility(ctx, "delivery_package")
            if not eligibility.eligible:
                raise ExportBlockedError(eligibility)
            self._read_the_answer_before_a_file_is_written(ctx)
            started = time.perf_counter()
            manifest = deliverable.write_delivery_package(
                self._package_data(ctx, eligibility),
                self._new_export_folder(ctx, "delivery_package"),
            )
            self._store_manifest(ctx, "delivery_package", manifest)
            self._event(
                ctx,
                "delivery_package_prepared",
                "Approved delivery package written locally; nothing was sent.",
                {"files": [f["name"] for f in manifest["files"]]},
                system_ms=round((time.perf_counter() - started) * 1000, 3),
            )

        return self._execute(
            actor_id, matter_id, expected_revision, "prepare_delivery", handler, stamp
        )

    def accept_delivery(self, actor_id, matter_id, expected_revision, *, note, stamp=None):
        def handler(ctx: _Ctx) -> None:
            ctx.extra["note"] = note
            self._transition(ctx, "accept_delivery")
            # The acceptance is of the package that stands, so its stored rows are read
            # as the package route reads them. A manifest that cannot be read stops the
            # acceptance with the route's error, and nothing is written.
            self._standing_manifest(ctx)
            ctx.extra["closed_outcome"] = "delivered_locally_and_accepted"
            self._decision(ctx, "acceptance", "accepted", " ".join(note.split()))
            self._event(ctx, "delivery_accepted", "Requester accepted the local delivery package.")

        return self._execute(
            actor_id, matter_id, expected_revision, "accept_delivery", handler, stamp
        )

    def withdraw(self, actor_id, matter_id, expected_revision, *, note, stamp=None):
        def handler(ctx: _Ctx) -> None:
            self._require_access(ctx, WITHDRAWAL_ROLES)
            # The requester and the record read this reason, so only the characters a reader
            # sees count toward the minimum, as for the triage reasons.
            text = _require_visible_text(note, 20, "withdrawal reason")
            self._invalidate(ctx, ("specialist_signoff", "final_approval"), "matter withdrawn")
            # A withdrawal also records a rejected review decision on the parent assessment,
            # in the same step and whatever state the matter had reached, so the assessment
            # is not left approved or exportable once its approval is cancelled. A review
            # decision needs a note of 20 characters; the reason alone has that many. Its
            # audit entry takes the command's time, the time the withdrawal event records.
            ctx.body.assessment = apply_review_decision(
                ctx.body.assessment,
                ReviewDecision(
                    reviewer=f"{ctx.actor.display_name} [{ctx.actor.actor_id}, simulated role]",
                    state="rejected",
                    note=f"Matter withdrawn without delivery: {text}",
                ),
                decided_at=ctx.now,
            )
            self._save_body(ctx)
            ctx.new_state, ctx.extra["closed_outcome"] = "closed", "withdrawn_without_delivery"
            self._event(ctx, "matter_withdrawn", text)

        return self._execute(actor_id, matter_id, expected_revision, "withdraw", handler, stamp)

    COMMANDS = (
        "submit_intake",
        "complete_triage",
        "assign",
        "start_review",
        "comment",
        "respond_comment",
        "resolve_comment",
        "reopen_comment",
        "decide_change",
        "specialist_signoff",
        "request_revision",
        "reopen_review",
        "submit_revision",
        "resume_review",
        "approve",
        "amend_matter",
        "restore_version",
        "export_internal_review",
        "prepare_delivery",
        "accept_delivery",
        "withdraw",
        "decline",
        "mark_duplicate",
        "snooze",
        "answer_snooze",
        "end_snooze",
    )

    def execute(
        self,
        actor_id: str,
        matter_id: str,
        command: str,
        expected_revision: int,
        args: dict[str, Any] | None = None,
        stamp: Stamp | None = None,
    ) -> dict[str, Any]:
        """Dispatch a named command; the entry point for the API and scenario scripts."""

        if command not in self.COMMANDS:
            raise InvalidCommandError(f"unknown command {command}")
        try:
            # A reason to reopen that is no text counts as none, and its gate says so (ADR 0014).
            # Behind the actor, the matter and the revision, and before the stamp.
            known = [*inspect.signature(getattr(self, command)).parameters][3:-1]
            for name, value in (args or {}).items():
                if name in known and command != "reopen_review":
                    _check_argument(name, value)
            return getattr(self, command)(
                actor_id, matter_id, expected_revision, stamp=stamp, **(args or {})
            )
        except TypeError as error:
            raise InvalidCommandError(f"invalid arguments for {command}: {error}") from error

    # ------------------------------------------------------------ deliverables

    def _store_manifest(self, ctx: _Ctx, kind: str, manifest: dict[str, Any]) -> None:
        ctx.connection.execute(
            "INSERT INTO deliverable_manifests (matter_id, version, kind, content_hash, review_hash, "
            "body, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                ctx.matter_id,
                ctx.version,
                kind,
                self._current_content_hash(ctx.body, ctx.version_row),
                self._review_hash(ctx),
                json.dumps(manifest, sort_keys=True),
                ctx.now,
            ),
        )

    def _standing_package(self, ctx: _Ctx) -> tuple[sqlite3.Row | None, str | None]:
        """The delivery manifest whose package may be opened now, or why none may.

        A package is offered only while its delivery stands: while the matter is ready
        for delivery and the evidence ``accept_delivery`` needs holds (asked here, not
        restated, so the two cannot drift apart), and after the requester accepted that
        delivery. A withdrawal, a revision request, a reopened review, a new version, a
        comment written, resolved or reopened after the package was prepared, or another
        final approver in place of the one who approved ends it. A change to a comment
        ends it for good (``_reviewed_comment``); the earlier approver assigned again
        brings it back. The stored manifest and its files stay where they are, for the
        audit trail.

        Whether the package of a delivery that stands can be opened is asked apart, of
        its stored manifest and its page, in one place for ``accept_delivery``, the route
        and every view (``_standing_manifest``).

        ``(None, None)`` means that no package was ever prepared.
        """

        latest = self._latest_delivery_manifest(ctx)
        if latest is None:
            return None, None
        state, outcome = ctx.matter["state"], ctx.matter["closed_outcome"]
        if state == "ready_for_delivery":
            standing, _ = self._ev_delivery_manifest_current(ctx)
            return (latest, None) if standing else (None, self._why_the_delivery_ended(ctx, latest))
        if state == "closed" and outcome == "delivered_locally_and_accepted":
            # A closed matter accepts no command, so the latest manifest is the one the
            # acceptance was checked against. The acceptance is recorded on a version and
            # a content hash; the manifest that is served must carry the same two.
            accepted = ctx.connection.execute(
                "SELECT version, content_hash FROM decisions WHERE matter_id = ? AND "
                "kind = 'acceptance' ORDER BY decision_id DESC LIMIT 1",
                (ctx.matter_id,),
            ).fetchone()
            if accepted is not None and (latest["version"], latest["content_hash"]) == (
                accepted["version"],
                accepted["content_hash"],
            ):
                return latest, None
            return None, PACKAGE_NOT_THE_ACCEPTED_ONE
        if outcome == "withdrawn_without_delivery":
            return None, PACKAGE_WITHDRAWN
        if self._left_by_reopening(ctx):
            return None, PACKAGE_REVIEW_REOPENED
        return None, PACKAGE_CHANGED

    @staticmethod
    def _left_by_reopening(ctx: _Ctx) -> bool:
        """Whether the matter left the delivery of its latest package by ``reopen_review``.

        Asked for a matter that is not ready for delivery and not closed. Three commands
        take a matter out of ``ready_for_delivery`` while it stays open: a revision
        request, an amendment that makes a new version, and ``reopen_review``. The answer
        is yes where the first of their events after the latest package was prepared is
        the reopening. ``PACKAGE_CHANGED`` says that the matter changed after the package
        was prepared, and a reopening changes nothing in the matter, so that sentence is
        not said of it. Where a revision request or a new version came first, the matter
        did change before any reopening, and the sentence stays as it was. Reads only.
        """

        after = [
            row["event_type"]
            for row in ctx.connection.execute(
                "SELECT event_type FROM events WHERE matter_id = ? AND seq > (SELECT MAX(seq) "
                "FROM events WHERE matter_id = ? AND event_type = 'delivery_package_prepared') "
                "ORDER BY seq",
                (ctx.matter_id, ctx.matter_id),
            )
        ]
        left = {"revision_requested", "matter_amended", "review_reopened"}
        return next((name for name in after if name in left), None) == "review_reopened"

    def _why_the_delivery_ended(self, ctx: _Ctx, manifest: sqlite3.Row) -> str:
        """The sentence for a matter that stays ready for delivery after its delivery ended.

        ``PACKAGE_CHANGED`` names a cause: the matter changed after the package was
        prepared. It is said where that is so, or where it was always said: a reviewed
        state that is not the one the package was prepared on, another final approver, or
        evidence that fails for another reason. A matter that got a new version is no
        longer ready for delivery and is not asked here. In three cases the matter can be
        exactly as it was when the package was prepared, and the sentence that names no
        cause is said instead (``PACKAGE_NOT_APPROVED_NOW``):

        - The package is bound to the reviewed state as it was computed until
          2026-11-30, without the count of how often a comment was reopened, and by that
          recipe the reviewed state is the one the package was prepared on. Only a store
          written before that day holds such a package, for a matter in which a comment
          had been reopened before the package was prepared. Its approval has to be given
          again (ADR 0013), although nothing in the matter has to have changed.
        - The reviewed state is the one the package was prepared on, and the export gate
          holds the matter because its records name a comment that the store does not
          hold for it (``_comments_not_in_store``). Under the key the store had until
          2026-11-30 the comment can have been lost before the package was prepared.
        - The same with a document that was not read (``_document_problem``), which until
          2026-12-31 did not hold a package.
        """

        if manifest["review_hash"] != self._review_hash(ctx):
            earlier = self._bound_by_the_earlier_recipe(
                ctx, manifest["review_hash"], "delivery_package_prepared"
            )
            return PACKAGE_NOT_APPROVED_NOW if earlier else PACKAGE_CHANGED
        lost = self._comments_not_in_store(ctx.connection, ctx.matter_id, [ctx.body])
        unread = self._document_problem(ctx) is not None
        return PACKAGE_NOT_APPROVED_NOW if lost or unread else PACKAGE_CHANGED

    def _bound_by_the_earlier_recipe(self, ctx: _Ctx, stored: str | None, event_type: str) -> bool:
        """Whether ``stored`` is a reviewed state of the recipe in use until 2026-11-30.

        ``stored`` is the hash the standing final approval or the latest delivery manifest
        is bound to, and it is not the reviewed state as it is now. The answer is yes
        where two things hold. The earlier recipe gives ``stored`` for the matter as it
        is, so every comment is in the state it had. And no comment was reopened after
        the event that recorded the binding, the latest event of ``event_type``: an
        approval that is not invalidated is the latest one, because every way back to a
        state in which ``approve`` is open invalidates the approvals before it. The
        second is needed because the two recipes give one hash while no comment was ever
        reopened. A hash of today's recipe, bound while no count was above zero, also
        equals the earlier recipe's once a comment was resolved and reopened afterwards,
        and that matter did change. With both, the comments are as they were at the
        binding, so the only reason left for the difference is the recipe. Where the
        event is not found, the answer is no. Reads only.
        """

        if stored != self._review_hash(ctx, count_reopenings=False):
            return False
        # The types of the matter's events, the latest first.
        later = [
            row["event_type"]
            for row in ctx.connection.execute(
                "SELECT event_type FROM events WHERE matter_id = ? ORDER BY seq DESC",
                (ctx.matter_id,),
            )
        ]
        return event_type in later and "comment_reopened" not in later[: later.index(event_type)]

    def _obligations(
        self, ctx: _Ctx, changes: list[StoredChange], names: dict[str, str]
    ) -> list[dict[str, str]]:
        assigned = self._assigned(ctx.connection, ctx.matter_id)
        actors = {a: self._actor(ctx.connection, a) for ids in assigned.values() for a in ids}
        owner = next(iter(assigned.get("matter_owner", [])), "")

        def responsible(role_label: str) -> str:
            specialist = next(
                (a.actor_id for a in actors.values() if a.specialty == role_label), owner
            )
            return names.get(specialist, "unassigned")

        try:
            signature = date.fromisoformat(ctx.body.intake.facts.get(SIGNATURE_DATE, ""))
        except ValueError:
            signature = None

        def due(days_before: int) -> str:
            return (signature - timedelta(days=days_before)).isoformat() if signature else "not set"

        rows: list[dict[str, str]] = []
        for change in changes:
            rule = ctx.body.playbook.rule(change.rule_id or "")
            if (
                rule is None
                or not rule.exception_obligation
                or change.decision not in {"rejected", "amended"}
            ):
                continue
            rows.append(
                {
                    "obligation": rule.exception_obligation,
                    "arises_from": f"{rule.topic} ({'exception accepted' if change.decision == 'rejected' else 'fallback wording agreed'})",
                    "owner_role": rule.obligation_owner_role,
                    "owner": responsible(rule.obligation_owner_role),
                    "due": due(rule.obligation_due_days_before_signature),
                }
            )
        for commitment in ctx.body.assessment.customer_commitments:
            rows.append(
                {
                    "obligation": f"Record and track the customer commitment: {commitment.commitment}",
                    "arises_from": "Intake commitment register",
                    "owner_role": commitment.owner_role,
                    "owner": responsible(commitment.owner_role),
                    "due": due(0),
                }
            )
        return rows

    def _package_data(self, ctx: _Ctx, eligibility: ExportEligibility) -> deliverable.PackageData:
        problem = self._document_problem(ctx)
        if problem is not None:
            raise InvalidCommandError(
                f"no export can be written, the document of version {ctx.version} was not read: "
                f"{problem}"
            )
        changes = self._changes(ctx.connection, ctx.matter_id, ctx.version)
        names = {
            a.actor_id: f"{a.display_name} ({a.actor_id})"
            for a in self.list_actors_in(ctx.connection)
        }
        decisions = [
            dict(row)
            for row in ctx.connection.execute(
                "SELECT * FROM decisions WHERE matter_id = ? ORDER BY decision_id", (ctx.matter_id,)
            )
        ]
        return deliverable.PackageData(
            matter_id=ctx.matter_id,
            title=ctx.body.intake.matter.title,
            state=ctx.new_state or ctx.matter["state"],
            version=ctx.version,
            content_hash=self._current_content_hash(ctx.body, ctx.version_row),
            review_hash=self._review_hash(ctx),
            document_name=ctx.version_row["document_name"],
            document=bytes(ctx.version_row["document_blob"]),
            intake=ctx.body.intake,
            routing=ctx.body.routing,
            playbook_ref=f"{ctx.body.playbook.playbook_id}@v{ctx.body.playbook.version}",
            playbook_hash=ctx.body.playbook_hash,
            findings=self._findings(ctx.connection, ctx.matter_id, ctx.version),
            changes=changes,
            comments=self._comments(ctx.connection, ctx.matter_id),
            decisions=decisions,
            obligations=self._obligations(ctx, changes, names),
            source_support=[self._source_support(ctx, change) for change in changes],
            eligibility=eligibility,
            chain_root=self.store.verify_chain(ctx.connection, ctx.matter_id).chain_root_hash or "",
            actor_names=names,
            generated_at=ctx.now,
            proposed_at=ctx.version_row["created_at"],
        )

    def list_actors_in(self, connection: sqlite3.Connection) -> list[Actor]:
        """Every actor record, for the names in the files an export writes.

        A record that cannot be read stops the export with the error that names the actor.
        """

        return [
            self._actor_record(r["body"], r["actor_id"])
            for r in connection.execute("SELECT actor_id, body FROM actors")
        ]

    # ---------------------------------------------------------- source support

    def _source_support(self, ctx: _Ctx, change: StoredChange) -> dict[str, Any]:
        """Report three separate things: whether the reference is allowed, whether the
        quoted text is really at that place in that source version, and whether a
        person confirmed that the source supports the wording."""

        rule = ctx.body.playbook.rule(change.rule_id or "")
        sources: list[dict[str, Any]] = []
        for ref in change.source_refs:
            allow = verify_source_ref(ref)
            entry: dict[str, Any] = {
                "source_ref": ref,
                "allowlist_check": {
                    "status": allow.status,
                    "category": allow.category,
                    "reason": allow.reason,
                    "establishes": "the reference uses a permitted source prefix; nothing about its content",
                },
            }
            if ref.startswith(ctx.body.playbook.playbook_id):
                quoted = rule is not None and (
                    change.operation == "delete_paragraph"
                    or rule.standard_text == change.proposed_text
                )
                entry["source_version"] = {
                    "playbook": ctx.body.playbook.playbook_id,
                    "version": ctx.body.playbook.version,
                    "sha256": ctx.body.playbook_hash,
                }
                entry["quote_check"] = {
                    "method": "exact text comparison with the playbook rule",
                    "status": "quote_found" if quoted else "quote_not_found",
                    "establishes": "the proposed wording is the wording of this playbook rule in this playbook version",
                }
            else:
                found = False
                index = self._document(ctx)
                if change.anchor is not None and index is not None:
                    paragraph = next(
                        (
                            p
                            for p in index.paragraphs
                            if p.text_hash == change.anchor.paragraph_hash
                        ),
                        None,
                    )
                    found = paragraph is not None and change.original_text in paragraph.text
                entry["source_version"] = {
                    "document": ctx.version_row["document_name"],
                    "matter_version": ctx.version,
                    "sha256": ctx.version_row["document_sha256"],
                }
                entry["quote_check"] = {
                    "method": "exact text match at the recorded locator",
                    "status": "quote_found" if found else "quote_not_found",
                    "establishes": "the quoted counterparty wording is present at that locator in this document version",
                }
            sources.append(entry)
        amended = change.decision == "amended"
        return {
            "change_id": change.id,
            "proposition": change.rationale,
            "sources": sources,
            "wording_origin": (
                "reviewer-authored amendment; not playbook text"
                if amended
                else "playbook standard text"
            ),
            "human_review": {
                "required": True,
                "question": "Does the cited source support this wording for this matter?",
                "status": (
                    "confirmed"
                    if change.source_support_confirmed_by
                    else "not_applicable" if change.decision == "rejected" else "pending"
                ),
                "confirmed_by": change.source_support_confirmed_by,
            },
            "not_verified_by_software": "whether the playbook position is legally correct or suitable for this customer",
        }

    # -------------------------------------------------------------------- views

    def list_matters(self, actor_id: str) -> list[dict[str, Any]]:
        """The matters the actor may read. Writes nothing.

        A business requester's entry also carries ``requester_status_label``, the label of
        the status their matter view gives, so the list does not show them a pilot state
        that the status contradicts. Every other role gets the entry as it always was.

        The label is built from the matter's stored rows, the ones the requester's view of
        it reads: its current version, its comments, its manifests, with the files the
        manifest of an offered package lists and its page, and, where the export gate is
        asked, its proposed changes and the records of the actors who decided. If
        one of them cannot be read, or the row of the current version is missing, the list
        keeps the matter and every other one. That entry has no label. It carries
        ``requester_status_error`` instead, the message the matter's own view answers
        with, so no label is invented for the matter, the matter is not left out and the
        fault is not hidden. Until 2026-11-30 the whole list stopped with that error, and
        the requester could open none of their matters from the room.

        Only a fault in the rows of that one matter is kept in its entry
        (``UnreadableRowError`` and ``MissingVersionError`` that name the matter). Any
        other error stops the list as before: an unknown actor, the record of the actor
        who asks, which is read first and is no matter's row, and every other kind.
        """

        with self.store.reading() as connection:
            actor = self._actor(connection, actor_id)
            rows = connection.execute(
                "SELECT * FROM matters ORDER BY created_at, matter_id"
            ).fetchall()
            matters = []
            for row in rows:
                if not self._can_read(connection, actor, row):
                    continue
                entry = {
                    key: row[key]
                    for key in (
                        "matter_id",
                        "title",
                        "state",
                        "current_version",
                        "revision",
                        "closed_outcome",
                    )
                }
                if actor.role == "business_requester":
                    try:
                        ctx = self._context(connection, actor_id, row["matter_id"], Stamp())
                        comments, _, standing, reason = self._read_for_view(ctx)
                        status = self._requester_status(ctx, standing, comments, reason)
                        entry["requester_status_label"] = status["label"]
                    except (UnreadableRowError, MissingVersionError) as error:
                        if error.matter_id != row["matter_id"]:
                            raise
                        entry["requester_status_error"] = str(error)
                matters.append(entry)
            return matters

    def _read_for_view(
        self, ctx: _Ctx
    ) -> tuple[list[Comment], list[dict[str, Any]], sqlite3.Row | None, str | None]:
        """What every view of a matter reads first: comments, manifests, standing package.

        The matter view reads them here, in this order, and so does the requester's matter
        list. A row that cannot be read therefore gives the list the error the view
        answers with, also where more than one row of the matter is damaged. The package
        of a delivery that stands is offered only if it can be opened
        (``_standing_manifest``). Reads only.
        """

        comments = self._comments(ctx.connection, ctx.matter_id)
        manifests = [
            {
                "manifest_id": r["manifest_id"],
                "version": r["version"],
                "kind": r["kind"],
                "created_at": r["created_at"],
                **self._manifest_body(r),
            }
            for r in ctx.connection.execute(
                "SELECT * FROM deliverable_manifests WHERE matter_id = ? ORDER BY manifest_id",
                (ctx.matter_id,),
            )
        ]
        # Decided once, here: the package route gives the same answer and the room shows
        # it as it is. The reason is null while a package may be opened and when none was
        # ever prepared.
        standing, reason = self._standing_package(ctx)
        if standing is not None:
            # The package of a delivery that stands is offered only if it can be opened,
            # asked as the route and ``accept_delivery`` ask it. The requester's view hands
            # that manifest on and tells the requester to accept, so it is answered the
            # error, and their list carries it. A reviewer's view still answers: it says
            # that the package may not be opened, with the route's message as the reason.
            try:
                self._standing_manifest(ctx, standing)
            except UnreadableRowError as error:
                if ctx.actor.role == "business_requester":
                    raise
                standing, reason = None, str(error)
        return comments, manifests, standing, reason

    def _requester_status(
        self,
        ctx: _Ctx,
        standing: sqlite3.Row | None,
        comments: list[Comment],
        reason: str | None,
    ) -> dict[str, Any]:
        """What the requester is told about the matter: stage, explanation and next step.

        The one place that puts together the facts ``requester_status`` needs. The matter
        view and the matter list both ask here, so the label in the list is the label of
        the status in the view. ``standing`` and ``reason`` are the caller's answer from
        ``_standing_package`` and ``comments`` are the matter's comments as the caller
        read them; none is worked out again. Reads only.

        Whether a package can be prepared now is decided here, once, and by asking: the
        transition ``prepare_delivery`` as the state machine lists it from the matter's
        state, and the evidence that transition names (``export_gate_passes``). No state
        but ``approved`` has that transition, so the answer is false in every other
        state, and ``requester_status`` reads it for ``approved`` only. An approved matter
        whose ``prepare_delivery`` would be refused is therefore not shown to its
        requester as a package that is being prepared, whatever the gate's reason is. The
        reason itself is not handed on: it can name a reviewer, a check, a hold or a
        comment, and none of those is the requester's to see.
        """

        _, events, now = self._events_and_now(ctx.connection, ctx.matter_id)
        snooze = latest_snooze(events, *matter_clock(events, now))
        questions = [c for c in comments if c.addressed_to == "business_requester"]
        prepare = find_transition(ctx.matter["state"], "prepare_delivery")
        return requester_status(
            ctx.matter["state"],
            closed_outcome=ctx.matter["closed_outcome"],
            open_questions=sum(c.state == "open" for c in questions),
            snooze=snooze if snooze and snooze["active"] else None,
            closure=self._closure(ctx.connection, ctx),
            # The same answer as "package" in the matter view, so the status cannot tell
            # the requester to accept a delivery that the room no longer offers.
            delivery_stands=standing is not None,
            # The explanation of a delivery that ended names the cause the room names, and
            # none where the room names none.
            changed_after_package=reason != PACKAGE_NOT_APPROVED_NOW,
            package_can_be_prepared=prepare is not None
            and all(item["ok"] for item in self._evidence(ctx, prepare.evidence)),
        )

    def view_matter(self, actor_id: str, matter_id: str) -> dict[str, Any]:
        with self.store.reading() as connection:
            return self._view(connection, actor_id, matter_id)

    def _view(
        self, connection: sqlite3.Connection, actor_id: str, matter_id: str
    ) -> dict[str, Any]:
        """The matter as the actor may see it, read on ``connection``. Writes nothing.

        ``view_matter`` reads it on a connection of its own. A command reads it on the
        connection of its transaction, after its writes and before they are committed
        (``_execute``), so the answer to the command is the view of what it wrote, and a
        row the view cannot read stops the command.
        """

        ctx = self._context(connection, actor_id, matter_id, Stamp())
        if not self._can_read(connection, ctx.actor, ctx.matter):
            raise PermissionDeniedError(f"{actor_id} has no access to matter {matter_id}")
        matter = {key: ctx.matter[key] for key in ctx.matter.keys()}
        comments, manifests, standing, reason = self._read_for_view(ctx)
        base: dict[str, Any] = {
            "identity_notice": IDENTITY_NOTICE,
            "actor": ctx.actor.model_dump(),
            "matter": matter,
            "intake": ctx.body.intake.model_dump(mode="json"),
            "required_facts": required_fact_checklist(ctx.body.intake.facts),
            "external_delivery_allowed": False,
        }
        base["package"] = {"may_open": standing is not None, "reason": reason}
        if ctx.actor.role == "business_requester":
            # Requesters see status, questions addressed to them and the approved package.
            clarifications = [c for c in comments if c.addressed_to == "business_requester"]
            base["clarifications"] = [c.model_dump() for c in clarifications]
            # Only the manifest of the package that may be opened now, so a delivery
            # that has ended is not listed beside "package" saying that it cannot be
            # opened. Every stored manifest stays in the reviewers' "manifests".
            base["delivery"] = [
                m
                for m in manifests
                if standing is not None and m["manifest_id"] == standing["manifest_id"]
            ]
            base["requester_status"] = self._requester_status(ctx, standing, comments, reason)
            base["view"] = "requester_summary"
            return base
        changes = self._changes(connection, matter_id, ctx.version)
        assigned = self._assigned(connection, matter_id)
        allowed = []
        # Evidence that depends on the caller's input, or on who the caller is, is only
        # meaningful when that caller attempts the command.
        skipped = {
            "revision_reason_recorded",
            "reopening_reason_recorded",
            "acceptance_recorded",
            "closure_reason_recorded",
            "duplicate_original_visible",
        }
        if ctx.actor.role != "final_approver":
            skipped.add("approver_authorised")
        for transition in allowed_commands(ctx.matter["state"]):
            probe = _Ctx(
                connection,
                ctx.actor,
                ctx.matter,
                ctx.body,
                ctx.version_row,
                Stamp(),
                ctx.now,
                new_state=transition.target,
            )
            names = tuple(n for n in transition.evidence if n not in skipped)
            allowed.append(
                {
                    "command": transition.command,
                    "target": transition.target,
                    "roles": list(transition.roles),
                    "evidence": self._evidence(probe, names),
                }
            )
        # The chain check, the timeline, the timing and the snooze cover the same rows,
        # read once; versions and decisions are read after them, so every version an
        # event names is present.
        rows, events, now = self._events_and_now(connection, matter_id)
        snooze = latest_snooze(events, *matter_clock(events, now))
        verification, chain_break = self.store.check_events(rows)
        chain = verification.model_dump()
        decisions = [
            dict(r)
            for r in connection.execute(
                "SELECT decision_id, version, kind, target_id, actor_id, role, outcome, note, created_at, invalidated_at, invalidated_reason FROM decisions WHERE matter_id = ? ORDER BY decision_id",
                (matter_id,),
            )
        ]
        versions = [
            dict(r)
            for r in connection.execute(
                "SELECT version, content_hash, document_name, document_sha256, created_at FROM matter_versions WHERE matter_id = ? ORDER BY version",
                (matter_id,),
            )
        ]
        base.update(
            {
                "view": "review_room",
                "version": {
                    "version": ctx.version,
                    "content_hash": self._current_content_hash(ctx.body, ctx.version_row),
                    "review_hash": self._review_hash(ctx),
                    "document": {
                        "name": ctx.version_row["document_name"],
                        "sha256": ctx.version_row["document_sha256"],
                    },
                    "playbook": {
                        "id": ctx.body.playbook.playbook_id,
                        "version": ctx.body.playbook.version,
                        "sha256": ctx.body.playbook_hash,
                    },
                    "routing": ctx.body.routing.model_dump(),
                    "required_final_tier": ctx.body.required_final_tier,
                    "required_specialties": ctx.body.required_specialties,
                    "scope_exclusions": self._scope_exclusions(ctx.body),
                    "missing_facts": ctx.body.missing_facts,
                },
                "assessment": ctx.body.assessment.model_dump(mode="json"),
                "readiness": self._evidence(
                    ctx,
                    (
                        "intake_complete",
                        "sources_usable",
                        "reviewers_available",
                        "decision_authority_agreed",
                    ),
                ),
                "findings": [
                    f.model_dump() for f in self._findings(connection, matter_id, ctx.version)
                ],
                "changes": [
                    {**c.model_dump(), "playbook_position": self._playbook_position(ctx, c)}
                    for c in changes
                ],
                "source_support": [self._source_support(ctx, c) for c in changes],
                "comments": [{**c.model_dump(), "blocking": c.blocking} for c in comments],
                "assignments": assigned,
                "decisions": decisions,
                "allowed": allowed,
                "eligibility": self._eligibility(ctx, "delivery_package").model_dump(by_alias=True),
                "manifests": manifests,
                "versions": versions,
                "audit_chain": chain,
                "timeline": build_timeline(rows, versions, decisions, chain, chain_break),
                "timing": matter_timing(
                    matter_id,
                    ctx.body.intake,
                    events,
                    closed=ctx.matter["state"] in TERMINAL_STATES,
                    # Closed without delivery: no resolution target applies.
                    withdrawn=ctx.matter["state"] in {"declined", "duplicate"}
                    or ctx.matter["closed_outcome"] == "withdrawn_without_delivery",
                    now=now,
                ),
                # The latest snooze, running or not, on the matter's clock. A snooze is
                # timed on the server's clock when the room sends it, so the bounds the
                # room offers come from that clock too.
                "snooze": snooze,
                "snooze_limits": {
                    "max_days": SNOOZE_MAX_DAYS,
                    "server_now": now,
                    "latest_until": _days_after(now, SNOOZE_MAX_DAYS),
                },
            }
        )
        return base

    def _events_and_now(
        self, connection: sqlite3.Connection, matter_id: str
    ) -> tuple[list[Any], list[dict[str, Any]], str]:
        """The matter's event rows, the same with parsed payloads, and the service clock.

        The clock is read after the rows, so no event shown is later than it.
        """

        rows, events = self._event_rows(connection, matter_id)
        return rows, events, self.clock.now()

    @staticmethod
    def _event_rows(
        connection: sqlite3.Connection, matter_id: str
    ) -> tuple[list[Any], list[dict[str, Any]]]:
        rows = connection.execute(
            "SELECT * FROM events WHERE matter_id = ? ORDER BY seq", (matter_id,)
        ).fetchall()
        return rows, [{**dict(r), "payload": payload_object(r["payload"]) or {}} for r in rows]

    def _closure(self, connection: sqlite3.Connection, ctx: _Ctx) -> dict[str, Any] | None:
        """Why legal closed the matter in triage, as the requester may see it.

        The reason a person typed, and the original matter only when the requester also
        asked for that one; otherwise its ID is withheld.
        """

        if ctx.matter["state"] not in {"declined", "duplicate"}:
            return None
        row = connection.execute(
            "SELECT * FROM decisions WHERE matter_id = ? AND kind IN ('decline', 'duplicate') "
            "ORDER BY decision_id DESC LIMIT 1",
            (ctx.matter_id,),
        ).fetchone()
        if row is None:
            return None
        original = row["target_id"] if row["kind"] == "duplicate" else None
        shown = None
        if original is not None:
            requesters = self._assigned(connection, original).get("business_requester", [])
            shown = original if ctx.actor.actor_id in requesters else None
        return {"reason": row["note"], "original_matter_id": shown}

    @staticmethod
    def _playbook_position(ctx: _Ctx, change: StoredChange) -> dict[str, str] | None:
        """The playbook's own wording for the rule behind a change; nothing is generated."""

        rule = ctx.body.playbook.rule(change.rule_id or "")
        if rule is None:
            return None
        return {
            "rule_id": rule.rule_id,
            "topic": rule.topic,
            "standard_position": rule.standard_position,
            "fallback_position": rule.fallback_position,
            "rationale": rule.rationale,
        }

    def reader(self, actor_id: str, matter_id: str) -> tuple[Actor, int]:
        """The actor, if they may read the matter, and its current revision. Writes nothing."""

        with self.store.reading() as connection:
            actor = self._actor(connection, actor_id)
            matter = self._matter(connection, matter_id)
            if not self._can_read(connection, actor, matter):
                raise PermissionDeniedError(f"{actor_id} has no access to matter {matter_id}")
            return actor, int(matter["revision"])

    def history(self, actor_id: str, matter_id: str) -> dict[str, Any]:
        """Every version, decision and event of a matter, for recovery and audit."""

        with self.store.reading() as connection:
            ctx = self._context(connection, actor_id, matter_id, Stamp())
            if ctx.actor.role == "business_requester" or not self._can_read(
                connection, ctx.actor, ctx.matter
            ):
                raise PermissionDeniedError(
                    f"{actor_id} has no access to the history of {matter_id}"
                )
            versions = []
            for row in connection.execute(
                "SELECT * FROM matter_versions WHERE matter_id = ? ORDER BY version", (matter_id,)
            ):
                body = self._version_body(row)
                versions.append(
                    {
                        "version": row["version"],
                        "created_at": row["created_at"],
                        "created_by": body.created_by,
                        "reason": body.reason,
                        "content_hash": row["content_hash"],
                        "document_name": row["document_name"],
                        "document_sha256": row["document_sha256"],
                        "facts": body.intake.facts,
                        "instructions": body.intake.instructions,
                        "changes": [
                            c.model_dump()
                            for c in self._changes(connection, matter_id, row["version"])
                        ],
                    }
                )
            rows = connection.execute(
                "SELECT * FROM events WHERE matter_id = ? ORDER BY seq", (matter_id,)
            ).fetchall()
            events = []
            for r in rows:
                payload, parsed = load_payload(r["payload"])
                event = {
                    k: stored_text(r[k]) if isinstance(r[k], bytes) else r[k]
                    for k in r.keys()
                    if k != "payload"
                }
                event["payload"] = payload
                if not parsed:  # tampered: keep what is stored, for the audit
                    event["payload_raw"] = stored_text(r["payload"])
                events.append(event)
            return {
                "matter_id": matter_id,
                "versions": versions,
                "events": events,
                "audit_chain": self.store.check_events(rows)[0].model_dump(),
            }

    def package_file(self, actor_id: str, matter_id: str) -> Path:
        """The customer package of a delivery that stands. Refused in every other case.

        The file is opened from the folder the manifest of that delivery names, which
        for a second package of one version is a folder of its own (``_new_export_folder``).
        A folder that is not one of the matter's own under the export root is refused
        with the error of a manifest that cannot be read, and no file is opened
        (``_manifest_folder``). So is a manifest that lists a name that is not one plain
        file name, and a package page that is a link out of the folder: the route follows
        no link out of the folder of the manifest (``_standing_manifest``).

        A delivery that stands but whose file is gone from the export folder is a fault in
        the store. It is answered as not found, with the file named, so the reader learns
        what is missing.
        """

        with self.store.reading() as connection:
            ctx = self._context(connection, actor_id, matter_id, Stamp())
            if not self._can_read(connection, ctx.actor, ctx.matter):
                raise PermissionDeniedError(f"{actor_id} has no access to matter {matter_id}")
            body, folder = self._standing_manifest(ctx)
            path = folder / PACKAGE_PAGE
            if not path.is_file():
                raise NotFoundError(
                    "the package file of this delivery is missing from the export folder: "
                    f"{body['folder']}/{PACKAGE_PAGE}"
                )
            return path

    def version_document(self, actor_id: str, matter_id: str, version: int) -> bytes:
        with self.store.reading() as connection:
            ctx = self._context(connection, actor_id, matter_id, Stamp())
            if ctx.actor.role == "business_requester" or not self._can_read(
                connection, ctx.actor, ctx.matter
            ):
                raise PermissionDeniedError(f"{actor_id} has no access to documents of {matter_id}")
            return bytes(self._version(connection, matter_id, version)[1]["document_blob"])
