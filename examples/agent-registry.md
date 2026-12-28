# Agent registry

_Registry: Illustrative agent registry (synthetic)_

_Registry digest: `60616359886795e2dd4c0805777942a1c98c062e2271ea35a1a0160d11de5274`_

_Policy: Default illustrative policy_

Agents that may help with requests, and the person's approval each action needs. The rules decide queue, risk, service level and approval chain; no agent changes them, and a request keeps its own approval chain. Not legal advice.

## Agents

| Agent | Purpose | Status | Accountable role | Request types | Highest risk |
| --- | --- | --- | --- | --- | --- |
| agent-contract-drafter | Drafts low-risk commercial contracts from the team's own templates. | active | Legal Ops Lead | commercial_contract | LOW |
| agent-dpa-checker | Prepares the clause review of data processing agreements. | active | Privacy Counsel | dpa, privacy_query | HIGH |
| agent-intake-helper | Lists what a request leaves open before legal starts on it. | active | Legal Ops Lead | commercial_contract, vendor_review, employment, ip | MEDIUM |
| agent-old-summariser | Summarised every request until it was suspended. | suspended | Legal Ops Lead | commercial_contract, employment | MEDIUM |

## Permissions

| Agent | Action | What it is | Approval needed from |
| --- | --- | --- | --- |
| agent-contract-drafter | summarise_request | Summarise the request for the reviewer | Reviewer or higher |
| agent-contract-drafter | draft_document | Draft a document or an answer for review | Reviewer or higher |
| agent-dpa-checker | summarise_request | Summarise the request for the reviewer | Reviewer or higher |
| agent-dpa-checker | review_clauses | Compare clauses with a playbook | General Counsel or higher |
| agent-intake-helper | list_missing_facts | List the facts the request leaves open | Reviewer or higher |
| agent-old-summariser | summarise_request | Summarise the request for the reviewer | Reviewer or higher |

No registry can give an agent these actions:

- `approve_request`: a person approves
- `send_externally`: a person sends
- `sign_document`: a person signs
- `change_routing`: the rules route
- `change_policy`: a person changes the policy

## Requests

| Request | Type | Risk | Owner queue | Binding approver | Agents that may act |
| --- | --- | --- | --- | --- | --- |
| REQ-1001 | commercial_contract | HIGH | Commercial | Board note | none |
| REQ-1002 | dpa | HIGH | Privacy | General Counsel | agent-dpa-checker |
| REQ-1003 | commercial_contract | LOW | Commercial | Reviewer | agent-contract-drafter, agent-intake-helper |
| REQ-1004 | ai_governance | HIGH | Privacy | General Counsel | none |
| REQ-1005 | fundraising | HIGH | Corporate / GC | Board note | none |
| REQ-1006 | vendor_review | MEDIUM | Commercial | Legal Ops Lead | agent-intake-helper |
| REQ-1007 | dispute | HIGH | Litigation | General Counsel | none |
| REQ-1008 | employment | MEDIUM | Employment | Reviewer | agent-intake-helper |

_Every action needs the documented approval of a person at the named tier._
