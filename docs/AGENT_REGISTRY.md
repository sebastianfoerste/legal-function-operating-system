# Agent registry

A team that lets AI agents help with requests can name them in a registry: which requests each
may handle, what it may do, which person's approval that needs, and who answers for it.
`legal-function-os agents show` checks and prints the registry. `legal-function-os agents log`
decides each action an agent asked for against it and logs the outcome. The code is
[`agent_registry.py`](../src/legal_function_os/agent_registry.py).

```bash
legal-function-os agents show --registry agents.json --input requests.csv
legal-function-os agents log --registry agents.json --actions actions.json --input requests.csv --out logs
legal-function-os audit-trail verify logs/agent-actions.jsonl --head DIGEST
```

Without files, both use the bundled synthetic ones; the results are
[`examples/agent-registry.md`](../examples/agent-registry.md) and
[`examples/agent-actions.jsonl`](../examples/agent-actions.jsonl). The agents, limits and tiers
in them are illustrative, not a recommendation.

**No decision changes.** Queue, risk, service level and approval chain come from the rules. A
request keeps its owner and its own approval chain whatever an agent did.

## The registry file

`legal-function-os.agent-registry.v1`: an object with `schema`, `name`, `agents` and, if you
like, `description`. Every key of an agent is required:

| Key | Value |
| --- | --- |
| `agent_id` | `agent-` and lower-case letters, digits or single hyphens; unique |
| `purpose` | What the agent is for |
| `status` | `active` or `suspended` |
| `accountable_role` | The role of the person who answers for the agent, not a name. One that [names an agent](#when-a-name-is-an-agents) is refused |
| `request_types` | The request types it may handle. One the policy does not route is named in a note |
| `max_risk` | The highest risk it may handle: `LOW`, `MEDIUM` or `HIGH` |
| `permissions` | Action to approval tier: `Reviewer`, `Legal Ops Lead`, `General Counsel` or `Board note` |

The actions a registry can give are `summarise_request`, `list_missing_facts`,
`review_clauses` and `draft_document`. It can never give `approve_request`,
`send_externally`, `sign_document`, `change_routing` or `change_policy`: a file that tries is
refused. Prefix your own keys with `x_`. The problems of the agents are reported together, with
exit status 2; one at the top level of the file is reported first.
A key given twice in one object is refused before anything else is checked, here and in the
actions file, because a program would read only the last value.

## The actions file

`legal-function-os.agent-actions.v1`: an object with `schema` and `actions`, in the order they
were asked for.

```json
{
  "agent_id": "agent-contract-drafter",
  "request_id": "REQ-1003",
  "action": "draft_document",
  "approval": {
    "tier": "Reviewer",
    "approved_by": "Approver A (synthetic)",
    "note": "Draft compared with the template.",
    "decision_digest": "the digest that triage prints for the request, 64 hex digits"
  }
}
```

Leave `approval` out until a person has approved.

## Outcomes

| Outcome | When |
| --- | --- |
| `refused` | The agent is not registered or suspended, was not given the action, or does not handle the type; the risk is above its highest; or the request is not in the input. An approval does not lift a refusal |
| `awaiting_approval` | Within its limits, but no approval counts yet: none is recorded, its tier is too low, the name or a note of at least 20 visible characters is missing, it names an agent, or its `decision_digest` is not the current one |
| `approved` | The file records the approval of a person at the tier of the permission or a higher one, with the current `decision_digest` of the request |

Every action gets one record with its outcome and the tier it needs. A refusal names every
reason; for an approval that does not count yet, only the first one is named. The header
carries the digest of the registry. The approver's name and note are not copied. Refused
actions are reported and do not fail the run. The log has the format and the check of the
[audit trail](AUDIT_TRAIL.md).

### When a name is an agent's

`approved_by` names an agent when it holds the words of a registered `agent_id` in their order
and next to each other, whatever signs or spaces are between them or none at all, or when it
starts with `agent-` or `agent_`. Upper case, characters nobody sees and forms such as full-width letters
make no difference. So `agent_contract_drafter`, `AgentContractDrafter` and "Approved by agent
contract drafter" name an agent, and "Agent Smith" is a person as long as no `agent-smith` is
registered. An action approved in the name of an agent is not refused: it waits for the approval
of a person.

## In the board pack

`legal-function-os board-pack --agent-log logs/agent-actions.jsonl` counts the requests with an
`approved` action for their current `decision_digest` as AI-assisted. The log has to verify and
to have been written under the same policy. A request without one is **unknown, not zero**, so
the pack gives a share only when every request has one, else a lower bound, and with none no
figure.

## What it does not do

- It runs no agent, calls no model and blocks nothing at run time. It decides about actions
  that were reported to it, and it cannot see one nobody reported.
- It does not see an agent's output. An approval covers the action for the request, not a
  particular text.
- An approval ends when its `decision_digest` is no longer the current one. That digest covers
  the nine fields the rules read ([ADR 0016](adr/0016-digests-and-share-approvals.md)), the
  policy and the version of the rules. A change to the description, the counterparty, the facts
  or the deadline does not end the approval.
- An approval names neither the agent nor the action. Copied to another action on the same
  request, it counts there too if its tier is high enough.
- Names, roles and tiers are not authenticated. Whoever can edit the actions file can write an
  approval into it. Letters that only look like those of an `agent_id`, such as Cyrillic ones,
  are not recognised, and neither is an `agent_id` joined to another word, such as
  `agentcontractdrafterbot`. An agent's name written like that counts as a person's.
