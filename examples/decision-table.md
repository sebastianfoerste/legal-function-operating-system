# Decision table

_Policy: Default illustrative policy_

_Policy digest: `f4a1617d0d02c71d6a046d82af5673c1f581e7136a54cc9e11b04e8428842fc5`_

The value bands, queues, service levels and thresholds the rules shipped with. Illustrative internal guardrails for synthetic requests, not a recommendation: run legal-function-os init to write your own.

Value bands, lowest first: "none", "<50k", "50k-250k", "250k-1m", ">1m".

## Approval matrix

Who signs off before a request can close. A tier whose condition is not met is left out of the chain.

| Approver | Signs off | Then goes to |
| --- | --- | --- |
| Reviewer | Every request | Legal Ops Lead |
| Legal Ops Lead | Value band "50k-250k" or above | General Counsel |
| General Counsel | Value band "250k-1m" or above, or HIGH risk | Board note |
| Board note | Value band ">1m" or above | Nobody; the chain ends here |

## Risk

The highest risk that applies counts, and the decision names each reason for it.

| Risk | When | Reason given |
| --- | --- | --- |
| HIGH | Personal data transferred outside the EEA | Personal data transferred outside the EEA. |
| HIGH | Value band ">1m" or above | Value over EUR 1 million. |
| HIGH | Uncapped liability | Uncapped liability exposure. |
| HIGH | A dispute at value band "250k-1m" or above | Dispute value of EUR 250,000 or more. |
| MEDIUM | Value band "250k-1m" or above | Value from EUR 250,000 to EUR 1 million. |
| MEDIUM | Personal data processed | Personal data processed. |
| MEDIUM | Request type corporate | Type 'corporate' carries elevated baseline risk. |
| MEDIUM | Request type fundraising | Type 'fundraising' carries elevated baseline risk. |
| MEDIUM | Request type ai_governance | Type 'ai_governance' carries elevated baseline risk. |
| LOW | Otherwise | No elevated-risk signals detected. |

## Priority by urgency and risk

| Urgency | LOW risk | MEDIUM risk | HIGH risk |
| --- | --- | --- | --- |
| blocker | P1_blocker | P1_blocker | P1_blocker |
| high | P2_high | P2_high | P2_high |
| standard | P3_standard | P3_standard | P2_high |
| low | P4_low | P3_standard | P2_high |

## Service levels

| Priority | Respond within, business hours | Resolve within, business days |
| --- | --- | --- |
| P1_blocker | 4 | 1 |
| P2_high | 8 | 3 |
| P3_standard | 16 | 5 |
| P4_low | 40 | 10 |

## Routing

| Request type | Queue |
| --- | --- |
| commercial_contract | Commercial |
| vendor_review | Commercial |
| dpa | Privacy |
| privacy_query | Privacy |
| ai_governance | Legal Ops (AI) |
| corporate | Corporate / GC |
| fundraising | Corporate / GC |
| employment | Employment |
| dispute | Litigation |
| ip | Commercial |
| A type that is not listed, or none | General |
| Any request with a non-EEA transfer | Privacy |

## External counsel

| When | Referral |
| --- | --- |
| A dispute at value band "250k-1m" or above | External: litigation counsel |
| Request type corporate or fundraising | External: corporate counsel |
| Request type ai_governance with a non-EEA transfer | External: cross-border AI/privacy specialist |
| Otherwise | in-house |

## Escalations

| When | Escalation | Board attention |
| --- | --- | --- |
| The SLA was missed | SLA breached: escalate to Legal Ops Lead. | no |
| HIGH risk with urgency blocker | High-risk blocker: escalate to General Counsel immediately. | no |
| Value band ">1m" or above | Value over EUR 1 million: add to board awareness list. | yes |
| Every dispute | Active dispute: notify General Counsel. | from value band "250k-1m" |

## Rules that stay in code

No policy sets these; they are rules version 1. The policy digest does not cover them; every decision digest covers the version.

- Every approval chain starts with the Reviewer, and HIGH risk adds General Counsel whatever the value.
- Personal data with a non-EEA transfer is HIGH risk, and so is uncapped liability. Personal data alone is at least MEDIUM risk.
- The priority follows from urgency and risk, as the priority table shows.
- A non-EEA transfer decides the queue whatever the request type.
- The rules name four request types themselves: dispute, corporate, fundraising, ai_governance. Their referrals and the dispute escalation apply to a request that names the type, also when the routing table does not list it.
- A missed SLA and a HIGH-risk blocker are escalated under every policy. The policy sets no wording for these two or for a dispute.
- A request whose type is missing or not listed is flagged for manual triage.
- A request without a value band counts as the lowest band, and one without an urgency as "standard".

## Sign-off

This table records no sign-off and approves nothing. Whoever signs it off can record that in the policy file under a key of their own, for example `"x_approved_by"`, together with the digest. Keys that start with `x_` or `_` are not part of the digest, so the note does not change it. The exception is `routing.by_type`: every key there is a request type and part of the digest. A change to any value that the policy sets gives another digest.
