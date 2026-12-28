"""A registry of the AI agents that may handle requests, and a log of what they asked to do.

A registry file (``legal-function-os.agent-registry.v1``) names each agent, the request
types and the highest risk it may handle, the human role that answers for it, and its
permissions: the actions it may take, each with the approval tier a person needs to approve
the result. ``legal-function-os agents show`` checks the file and prints it with the agents
that may act on each request. ``legal-function-os agents log`` reads the actions agents
asked for, decides each one against the registry and writes the outcomes as a log chained
by ``audit_trail.py``, which ``audit-trail verify`` checks.

- An action is ``refused`` when the agent is not registered or suspended, was not given the
  action, or the request is unknown, of another type or above its highest risk. Every reason
  is logged. Otherwise it is ``approved`` when a person at the tier of the permission or a
  higher one has approved it for the request as it is now (the approval records the decision
  digest), and ``awaiting_approval`` until then.
- No registry can give an agent an action in ``NEVER_ACTIONS``: approving, sending, signing,
  routing and changing the policy stay with people and the rules, and an agent's name on an
  approval counts for nothing.
- Nothing here changes a decision. Queue, risk, service level and approval chain come from
  ``decide``, and a request keeps its own approval chain whatever an agent did.

The registry runs no agent and calls no model. It records what was asked for and what was
allowed; it cannot see an action nobody reported. docs/AGENT_REGISTRY.md describes the files.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from legal_function_os.audit_trail import build_log, read_verified_log
from legal_function_os.bundled import (
    JsonLimitError,
    bundled_path,
    not_utf8,
    parse_json,
    read_utf8,
    repeated_keys,
)
from legal_function_os.canonical import UNPAIRED_SURROGATE, canonical_digest, canonical_problems
from legal_function_os.policy import Policy, default_policy, policy_digest
from legal_function_os.rules import APPROVAL_TIERS, Decision, decide
from legal_function_os.shared_space import MIN_NOTE_LENGTH, _documented
from legal_function_os.validation import EXTENSION_PREFIXES, suggest
from legal_function_os.visible_text import NOT_SEEN, in_markdown, visible_length

REGISTRY_SCHEMA = "legal-function-os.agent-registry.v1"
ACTIONS_SCHEMA = "legal-function-os.agent-actions.v1"
VIEW_SCHEMA = "legal-function-os.agent-registry-view.v1"
REGISTRY_FILE = "agent_registry.json"
ACTIONS_FILE = "agent_actions.json"
LOG_FILE = "agent-actions.jsonl"
# The log of the agents' actions, as its header names it, and the kind of its records.
ACTION_LOG = "agent-actions"
ACTION_KIND = "agent_action"

RISKS = ("LOW", "MEDIUM", "HIGH")
STATUSES = ("active", "suspended")
# What an agent can be given. Each result is a draft or a note that a person approves.
ACTIONS = {
    "summarise_request": "Summarise the request for the reviewer",
    "list_missing_facts": "List the facts the request leaves open",
    "review_clauses": "Compare clauses with a playbook",
    "draft_document": "Draft a document or an answer for review",
}
# What no registry can give an agent, and who does it.
NEVER_ACTIONS = {
    "approve_request": "a person approves",
    "send_externally": "a person sends",
    "sign_document": "a person signs",
    "change_routing": "the rules route",
    "change_policy": "a person changes the policy",
}
APPROVED, AWAITING, REFUSED = "approved", "awaiting_approval", "refused"
OUTCOMES = (APPROVED, AWAITING, REFUSED)

AGENT_KEYS = (
    "agent_id",
    "purpose",
    "status",
    "accountable_role",
    "request_types",
    "max_risk",
    "permissions",
)
ACTION_KEYS = ("agent_id", "request_id", "action", "approval")
APPROVAL_KEYS = ("tier", "approved_by", "note", "decision_digest")
AGENT_ID = re.compile(r"agent-[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
# The tables of Unicode 3.2, which every version of Python carries beside its own, so that a
# name is read the same way in each.
_UNICODE = unicodedata.ucd_3_2_0
# Where a word starts in a name such as AgentContractDrafter.
_CAPITAL = re.compile("(?<=[a-z0-9])(?=[A-Z])")
# The underscore and the dashes of Unicode, without those that NFKC turns into one of these.
_DASHES = re.compile(
    "[_\u058a\u05be\u1400\u1806\u2010-\u2015\u2053\u2212\u2e17\u2e1a\u2e3a\u2e3b\u2e40\u2e5d"
    "\u301c\u3030\u30a0\U00010d6e\U00010ead]"
)


class AgentFileError(ValueError):
    """A registry, actions file or action log that cannot be used; ``problems`` lists why."""

    def __init__(self, source: str, problems: list[str]) -> None:
        super().__init__(f"{source}: " + "; ".join(problems))
        self.source = source
        self.problems = problems


@dataclass(frozen=True)
class Agent:
    agent_id: str
    purpose: str
    status: str
    accountable_role: str
    request_types: tuple[str, ...]
    max_risk: str
    permissions: Mapping[str, str]  # action -> the approval tier its result needs

    def limits(self, decision: Decision) -> list[str]:
        """Why this agent may not act on a request, or an empty list."""

        found = []
        if self.status != "active":
            found.append(f"the agent is {self.status}")
        if decision.type not in self.request_types:
            found.append(f"the agent does not handle requests of type {decision.type!r}")
        if RISKS.index(decision.risk) > RISKS.index(self.max_risk):
            found.append(f"the risk {decision.risk} is above the agent's highest, {self.max_risk}")
        return found

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "purpose": self.purpose,
            "status": self.status,
            "accountable_role": self.accountable_role,
            "request_types": list(self.request_types),
            "max_risk": self.max_risk,
            "permissions": dict(self.permissions),
        }


@dataclass(frozen=True)
class AgentRegistry:
    name: str
    agents: tuple[Agent, ...]

    def get(self, agent_id: str) -> Agent | None:
        return next((agent for agent in self.agents if agent.agent_id == agent_id), None)

    def handlers(self, decision: Decision) -> list[str]:
        """The agents that may act on a request; who owns it stays the queue of the decision."""

        return [agent.agent_id for agent in self.agents if not agent.limits(decision)]


def registry_digest(registry: AgentRegistry) -> str:
    """SHA-256 over the name and every value of every agent, in the order of the file."""

    return canonical_digest(
        {"name": registry.name, "agents": [agent.to_dict() for agent in registry.agents]}
    )


# --- Names -------------------------------------------------------------------


def _words(text: str) -> list[str]:
    """The words of ``text`` in small letters. Whatever is no letter and no digit ends a word."""

    parted = _CAPITAL.sub(" ", NOT_SEEN.sub(" ", text))
    kept = "".join(char if _UNICODE.category(char)[0] in "LN" else " " for char in parted)
    return kept.casefold().split()


def names_agent(name: str, agent_ids: Iterable[str]) -> bool:
    """Whether ``name`` is the name of an agent and so not the one of a person.

    It is when some of its words, next to each other and written together, are one of
    ``agent_ids`` without its hyphens, or when it starts with ``agent-``. So a sign, a space or
    a character nobody sees between the letters of an id makes no difference, and neither do
    letter case and forms such as full-width letters. Not recognised are a letter that only
    looks like another one, such as a Cyrillic one, and an id that is joined to another word.
    """

    folded = _UNICODE.normalize("NFKC", name)
    if _DASHES.sub("-", NOT_SEEN.sub("", folded)).casefold().strip().startswith("agent-"):
        return True
    words = _words(folded)
    ids = {agent_id.replace("-", "") for agent_id in agent_ids}
    longest = max(map(len, ids), default=0)  # an id has no more words than letters
    return any(
        "".join(words[start:end]) in ids
        for start in range(len(words))
        for end in range(start + 1, min(start + longest, len(words)) + 1)
    )


# --- Reading -----------------------------------------------------------------


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and visible_length(value) > 0


def _hint(value: Any, choices: Iterable[str]) -> str:
    guess = suggest(value, list(choices)) if isinstance(value, str) else None
    return f" (did you mean {guess!r}?)" if guess else ""


def _keys(item: Mapping[str, Any], known: tuple[str, ...], required: tuple[str, ...]) -> list[str]:
    problems = [
        f"unknown key {key!r}{_hint(key, known)}; prefix your own keys with x_"
        for key in item
        if key not in known and not key.startswith(EXTENSION_PREFIXES)
    ]
    return problems + [f"{key}: missing" for key in required if key not in item]


def _one_of(where: str, value: Any, choices: tuple[str, ...]) -> list[str]:
    if isinstance(value, str) and value in choices:
        return []
    return [f"{where}: {value!r} is not one of {', '.join(choices)}{_hint(value, choices)}"]


def _load(path: str | None, bundled: str) -> tuple[Any, str]:
    source = f"bundled synthetic {bundled}" if path is None else path
    if path == "-":
        raise AgentFileError("standard input", ["standard input is not read; save a file and pass its path"])
    try:
        text = read_utf8(bundled_path(bundled) if path is None else path)
        payload = parse_json(text)
        # A suspended agent could otherwise be made active further down in the same object.
        problems = repeated_keys(text)
    except OSError as exc:
        reason = f"cannot read the file: {exc.strerror or exc}"
    except UnicodeDecodeError as exc:
        reason = f"cannot read the file: {not_utf8(exc)}"
    except json.JSONDecodeError as exc:
        reason = f"not valid JSON: {exc}"
    except JsonLimitError as exc:
        reason = str(exc)
    else:
        if problems:
            raise AgentFileError(source, problems)
        return payload, source
    raise AgentFileError(source, [reason]) from None


def _envelope(
    payload: Any, schema: str, required: tuple[str, ...], listed: str, optional: tuple[str, ...] = ()
) -> list[str]:
    if not isinstance(payload, dict):
        return [f"expected a JSON object with the schema {schema!r}"]
    problems = _keys(payload, (*required, *optional), required)
    if payload.get("schema", schema) != schema:
        problems.append(f"schema: expected {schema!r}, got {payload['schema']!r}")
    if not isinstance(payload.get(listed, []), list):
        problems.append(f"{listed}: expected an array")
    # Such text has no digest and cannot be written to a file.
    problems += [
        f"{where}: {reason}"
        for where, reason in canonical_problems(payload)
        if reason == UNPAIRED_SURROGATE
    ]
    return problems


def _permission_problems(permissions: Any) -> list[str]:
    if not isinstance(permissions, dict) or not permissions:
        return ["permissions: expected an object that maps at least one action to an approval tier"]
    problems = []
    for action, tier in permissions.items():
        if action in NEVER_ACTIONS:
            problems.append(f"permissions.{action}: no agent can be given this; {NEVER_ACTIONS[action]}")
        elif action not in ACTIONS:
            problems.append(
                f"permissions.{action}: not an action{_hint(action, ACTIONS)}; use one of {', '.join(ACTIONS)}"
            )
        else:
            problems += _one_of(f"permissions.{action}", tier, APPROVAL_TIERS)
    return problems


def _agent_problems(item: Any, agent_ids: list[str]) -> list[str]:
    if not isinstance(item, dict):
        return ["expected a JSON object"]
    problems = _keys(item, AGENT_KEYS, AGENT_KEYS)
    agent_id, role, types = item.get("agent_id"), item.get("accountable_role"), item.get("request_types")
    if "agent_id" in item and not (isinstance(agent_id, str) and AGENT_ID.match(agent_id)):
        problems.append("agent_id: expected agent- and lower-case letters, digits or single hyphens")
    if "purpose" in item and not _is_text(item["purpose"]):
        problems.append("purpose: expected a text that is not empty")
    if "accountable_role" in item and (not _is_text(role) or names_agent(str(role), agent_ids)):
        problems.append("accountable_role: expected the role of a person, not an agent")
    if "request_types" in item and not (
        isinstance(types, list) and types and all(_is_text(each) for each in types)
    ):
        problems.append("request_types: expected an array of at least one request type")
    if "status" in item:
        problems += _one_of("status", item["status"], STATUSES)
    if "max_risk" in item:
        problems += _one_of("max_risk", item["max_risk"], RISKS)
    if "permissions" in item:
        problems += _permission_problems(item["permissions"])
    return problems


def parse_registry(payload: Any, source: str) -> AgentRegistry:
    """The registry in a decoded file. Raises AgentFileError with every problem at once."""

    problems = _envelope(payload, REGISTRY_SCHEMA, ("schema", "name", "agents"), "agents", ("description",))
    if problems:
        raise AgentFileError(source, problems)
    if not _is_text(payload["name"]):
        problems.append("name: expected a text that is not empty")
    listed = [item.get("agent_id") for item in payload["agents"] if isinstance(item, dict)]
    agent_ids = [each for each in listed if isinstance(each, str) and AGENT_ID.match(each)]
    seen: dict[str, int] = {}
    for number, item in enumerate(payload["agents"], start=1):
        agent_id = item.get("agent_id") if isinstance(item, dict) else None
        where = f"agent {number} ({agent_id})" if isinstance(agent_id, str) else f"agent {number}"
        problems += [f"{where}: {problem}" for problem in _agent_problems(item, agent_ids)]
        if isinstance(agent_id, str):
            if agent_id in seen:
                problems.append(f"{where}: agent_id repeats agent {seen[agent_id]}")
            seen.setdefault(agent_id, number)
    if problems:
        raise AgentFileError(source, problems)
    return AgentRegistry(
        name=payload["name"],
        agents=tuple(
            Agent(
                agent_id=item["agent_id"],
                purpose=item["purpose"],
                status=item["status"],
                accountable_role=item["accountable_role"],
                request_types=tuple(dict.fromkeys(item["request_types"])),
                max_risk=item["max_risk"],
                permissions=dict(item["permissions"]),
            )
            for item in payload["agents"]
        ),
    )


def load_registry(path: str | None = None) -> AgentRegistry:
    """The registry at ``path``, or the bundled synthetic one."""

    return parse_registry(*_load(path, REGISTRY_FILE))


def registry_notes(registry: AgentRegistry, policy: Policy) -> list[str]:
    """The request types an agent is registered for that the policy does not route."""

    return [
        f"{agent.agent_id}: the policy routes no request type {name!r}{_hint(name, policy.routing)}"
        for agent in registry.agents
        for name in agent.request_types
        if name not in policy.routing
    ]


def _approval_problems(approval: Any) -> list[str]:
    if not isinstance(approval, dict):
        return ["approval: expected an object"]
    problems = [f"approval: {problem}" for problem in _keys(approval, APPROVAL_KEYS, ("tier",))]
    if "tier" in approval:
        problems += _one_of("approval.tier", approval["tier"], APPROVAL_TIERS)
    digest = approval.get("decision_digest")
    if digest not in (None, "") and not (isinstance(digest, str) and _DIGEST.match(digest)):
        problems.append(
            "approval.decision_digest: expected 64 lower-case hex digits, as 'legal-function-os "
            "triage' prints them"
        )
    return problems


def parse_actions(payload: Any, source: str) -> list[dict[str, Any]]:
    """The actions in a decoded file. Raises AgentFileError with every problem at once.

    An agent or an action nobody registered is no problem of the file: asking for it is
    refused and logged.
    """

    problems = _envelope(payload, ACTIONS_SCHEMA, ("schema", "actions"), "actions")
    if problems:
        raise AgentFileError(source, problems)
    for number, item in enumerate(payload["actions"], start=1):
        if not isinstance(item, dict):
            problems.append(f"action {number}: expected a JSON object")
            continue
        found = _keys(item, ACTION_KEYS, ACTION_KEYS[:3])
        found += [
            f"{key}: expected a text that is not empty"
            for key in ACTION_KEYS[:3]
            if key in item and not _is_text(item[key])
        ]
        if item.get("approval"):
            found += _approval_problems(item["approval"])
        problems += [f"action {number}: {problem}" for problem in found]
    if problems:
        raise AgentFileError(source, problems)
    return list(payload["actions"])


def load_actions(path: str | None = None) -> list[dict[str, Any]]:
    """The actions at ``path``, or the bundled synthetic ones."""

    return parse_actions(*_load(path, ACTIONS_FILE))


# --- Deciding and logging ----------------------------------------------------


def _approval_note(
    registry: AgentRegistry, approval: Mapping[str, Any] | None, required: str, decision: Decision
) -> str | None:
    """Why an approval does not cover an action, or None where it does."""

    if not approval:
        return f"no approval is recorded; it needs {required} or a higher tier"
    if not _documented(dict(approval)):
        return f"the approval needs a name and a note of at least {MIN_NOTE_LENGTH} visible characters"
    if names_agent(approval["approved_by"], (agent.agent_id for agent in registry.agents)):
        return "an agent cannot approve; the approval names one"
    if APPROVAL_TIERS.index(approval["tier"]) < APPROVAL_TIERS.index(required):
        return f"approved by {approval['tier']}; it needs {required} or a higher tier"
    if not approval.get("decision_digest"):
        return "the approval records no decision digest; approve again against the current one"
    if approval["decision_digest"] != decision.decision_digest:
        return "the approval does not match the current decision digest of the request"
    return None


def decide_action(
    registry: AgentRegistry, action: Mapping[str, Any], decision: Decision | None
) -> dict[str, Any]:
    """The outcome of one action an agent asked for, with every reason for it.

    ``decision`` is what the rules decided for the request, None for a request that is not
    in the input. It is read and never changed.
    """

    agent = registry.get(action["agent_id"])
    name = action["action"]
    reasons: list[str] = []
    if agent is None:
        reasons.append("the agent is not registered")
    if name in NEVER_ACTIONS:
        reasons.append(f"no agent can be given this action; {NEVER_ACTIONS[name]}")
    elif agent is not None and name not in agent.permissions:
        reasons.append("the agent was not given this action")
    if decision is None:
        reasons.append("the request is not in the input")
    elif agent is not None:
        reasons += agent.limits(decision)
    required = agent.permissions.get(name) if agent is not None else None
    outcome = REFUSED
    if not reasons and required is not None and decision is not None:
        note = _approval_note(registry, action.get("approval"), required, decision)
        outcome = APPROVED if note is None else AWAITING
        reasons = [] if note is None else [note]
    return {
        "agent_id": action["agent_id"],
        "action": name,
        "outcome": outcome,
        "reasons": reasons,
        "required_tier": required,
        "approved_tier": action["approval"]["tier"] if outcome == APPROVED else None,
    }


def build_action_log(
    registry: AgentRegistry,
    actions: list[dict[str, Any]],
    requests: list[dict[str, Any]],
    policy: Policy | None = None,
) -> list[dict[str, Any]]:
    """The hash-chained log of ``actions``, one record each in the order they were asked for.

    The header names the registry and its digest. The approver's name and note are not
    copied. The requests are expected to be valid, as for the decision log.
    """

    rules = policy if policy is not None else default_policy()
    decisions = {request["id"]: decide(request, rules) for request in requests}
    entries = []
    for position, action in enumerate(actions, start=1):
        decision = decisions.get(action["request_id"])
        entries.append(
            {
                "kind": ACTION_KIND,
                "request_id": action["request_id"],
                "decision_digest": decision.decision_digest if decision else None,
                "payload": {"position": position, **decide_action(registry, action, decision)},
            }
        )
    header = {
        "registry": registry.name,
        "registry_digest": registry_digest(registry),
        "action_count": len(actions),
    }
    return build_log(ACTION_LOG, rules, entries, header)


def outcome_counts(records: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    found = Counter(r["payload"]["outcome"] for r in records if r["kind"] == ACTION_KIND)
    return {outcome: found[outcome] for outcome in OUTCOMES}


def assisted_requests(
    text: str, requests: list[dict[str, Any]], policy: Policy | None = None
) -> set[str]:
    """The ids of the requests with an approved action of an agent in a log of actions.

    The log has to verify, be a log of actions, and have been written under this policy. It is
    checked without its head: ``audit-trail verify --head`` does that. A record counts only for
    the request as it is now, by its decision digest. A request that is not returned has no
    approved action in the log. That is no evidence that no AI was used for it. Raises
    AuditTrailError or AgentFileError.
    """

    rules = policy if policy is not None else default_policy()
    records = read_verified_log(text)
    if records[0]["payload"].get("log") != ACTION_LOG:
        raise AgentFileError("action log", [f"its header does not name it a log of {ACTION_LOG}"])
    if records[0]["policy_digest"] != policy_digest(rules):
        raise AgentFileError("action log", ["it was written under another policy; write it again"])
    current = {decide(request, rules).decision_digest: request["id"] for request in requests}
    return {
        current[record["decision_digest"]]
        for record in records
        if record["kind"] == ACTION_KIND
        and record["payload"].get("outcome") == APPROVED
        and record["decision_digest"] in current
    }


# --- Reporting ---------------------------------------------------------------


def build_registry_view(
    registry: AgentRegistry, requests: list[dict[str, Any]], policy: Policy | None = None
) -> dict[str, Any]:
    """The registry with, per request, its owner under the rules and the agents that may act."""

    rules = policy if policy is not None else default_policy()
    handlers = []
    for request in requests:
        decision = decide(request, rules)
        handlers.append(
            {
                "request_id": decision.request_id,
                "type": decision.type,
                "risk": decision.risk,
                "owner_queue": decision.queue,
                "binding_approver": decision.approval_chain[-1],
                "agents": registry.handlers(decision),
            }
        )
    return {
        "schema": VIEW_SCHEMA,
        "registry": registry.name,
        "registry_digest": registry_digest(registry),
        "policy": rules.name,
        "policy_digest": policy_digest(rules),
        "agents": [agent.to_dict() for agent in registry.agents],
        "actions": dict(ACTIONS),
        "never_actions": dict(NEVER_ACTIONS),
        "requests": handlers,
        "review_gate": "Every action needs the documented approval of a person at the named tier.",
        "external_action_allowed": False,
    }


def _cell(value: Any) -> str:
    return in_markdown(" ".join(str(value).split())).replace("|", "\\|")


def render_registry_markdown(view: Mapping[str, Any]) -> str:
    lines = [
        "# Agent registry",
        "",
        f"_Registry: {_cell(view['registry'])}_",
        "",
        f"_Registry digest: `{view['registry_digest']}`_",
        "",
        f"_Policy: {_cell(view['policy'])}_",
        "",
        "Agents that may help with requests, and the person's approval each action needs. The "
        "rules decide queue, risk, service level and approval chain; no agent changes them, and "
        "a request keeps its own approval chain. Not legal advice.",
        "",
        "## Agents",
        "",
        "| Agent | Purpose | Status | Accountable role | Request types | Highest risk |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for agent in view["agents"]:
        types = ", ".join(_cell(name) for name in agent["request_types"])
        lines.append(
            f"| {agent['agent_id']} | {_cell(agent['purpose'])} | {agent['status']} "
            f"| {_cell(agent['accountable_role'])} | {types} | {agent['max_risk']} |"
        )
    lines += [
        "", "## Permissions", "",
        "| Agent | Action | What it is | Approval needed from |", "| --- | --- | --- | --- |",
    ]
    for agent in view["agents"]:
        for action, tier in agent["permissions"].items():
            lines.append(f"| {agent['agent_id']} | {action} | {view['actions'][action]} | {tier} or higher |")
    lines += ["", "No registry can give an agent these actions:", ""]
    lines += [f"- `{action}`: {who}" for action, who in view["never_actions"].items()]
    lines += [
        "", "## Requests", "",
        "| Request | Type | Risk | Owner queue | Binding approver | Agents that may act |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in view["requests"]:
        lines.append(
            f"| {_cell(row['request_id'])} | {_cell(row['type'])} | {row['risk']} | {_cell(row['owner_queue'])} "
            f"| {row['binding_approver']} | {', '.join(row['agents']) or 'none'} |"
        )
    return "\n".join([*lines, "", f"_{view['review_gate']}_"]) + "\n"


def write_registry_view(view: Mapping[str, Any], output_dir: Path) -> list[Path]:
    files = {
        "agent-registry.md": render_registry_markdown(view),
        "agent-registry.json": json.dumps(view, indent=2, ensure_ascii=False) + "\n",
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (output_dir / name).write_text(text, encoding="utf-8")
    return [output_dir / name for name in files]
