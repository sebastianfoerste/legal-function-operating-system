# Shared workflow control contract

`legal-workflow-controls.v1` is the stable interoperability boundary between the legal function operating system and the supervised agent.

## Local state mappings

| Component | Local value | Shared value |
| --- | --- | --- |
| Legal function OS | `review_required` | `pending_review` |
| Legal function OS | `blocked` | `blocked` |
| Supervised agent | `needs_review` | `pending_review` |
| Supervised agent | `approved`, `rejected`, `revision_requested`, `escalated` | Same value |
| Supervised-agent pilot | `intake`, `triage`, `assignment`, `review`, `revised` | `pending_review` |
| Supervised-agent pilot | `revision_requested` | `revision_requested` |
| Supervised-agent pilot | `approved`, `ready_for_delivery`; `closed` after the requester accepted delivery | `approved` |
| Supervised-agent pilot | `declined`, `duplicate`; `closed` after a withdrawal | `rejected` |
| Supervised-agent pilot | any state but `declined`, `duplicate` and `closed` after a withdrawal, while a charter exclusion or blocked source holds the matter | `blocked` |

In the pilot, `rejected` means a person closed the matter without delivery and no approval stands: legal declined it, legal closed it as a duplicate, or the requester or the matter owner withdrew it. It does not say that a reviewer rejected a draft. A withdrawal cancels every sign-off and approval on the matter, and it records a rejected review decision on the assessment stored in the current matter version, so a matter withdrawn after its final approval is `rejected` too and the version the withdrawal closes keeps no approved or exportable assessment. The review note of a withdrawn matter is the withdrawal reason and the actor recorded for it, and `export_allowed` is false for every closed matter. A closed matter is reported `approved` only when the requester accepted the delivery of the approved package.

The contract keeps external actions disabled. Export can become allowed only after an approved human decision, a documented review note and any component-specific integrity checks. Source references remain synthetic or explicitly approved public sources. Audit events may use the supervised agent's hash chain, while the base legal function workflow can emit unhashed events until it adopts the same integrity mechanism.

The contract does not create legal conclusions and does not authorize publication, filing, delivery or outreach.

The pilot workflow in `supervised-agent/src/pilot` consumes this repository's own contracts instead of defining new ones. It takes queue, service levels and the approval tier from `legal_function_os.rules.decide`, exports its events in `legal-function-os.service-event-ledger.v1` for the outcome control tower, and exports each matter in this shared contract. A submitted matter that was withdrawn, declined or marked a duplicate closes in that ledger with the event `closed_without_completion` and a reason category, at the scripted time of its closing. v1 has no such event, so a ledger that holds one is written in `legal-function-os.service-event-ledger.v2`, which is v1 plus that event, and a ledger that holds none is written in v1 as before ([ADR 0015](../docs/adr/0015-ledger-closed-without-completion.md)). Neither ledger format has a schema file here: `src/legal_function_os/outcome_control_tower.py` defines both, and ADR 0015 holds the second in full.

## Request input contract

[`legal-request.v1.schema.json`](legal-request.v1.schema.json) is the JSON Schema for one
legal request as the CLI reads it. It is generated from the same constants the
validator and the rules use (`python scripts/build_contracts.py`), and a test fails if
the committed file drifts. The human-readable version is
[`docs/INPUT_FORMAT.md`](../docs/INPUT_FORMAT.md).

## Policy contract

[`legal-function-policy.v1.schema.json`](legal-function-policy.v1.schema.json) is the
JSON Schema for a policy file: the value bands, queues, service levels and thresholds
the rules apply. It is generated from the policy checks in
`src/legal_function_os/policy.py` by the same script, and a test fails if the
committed file drifts. The checks a schema cannot express, such as a threshold
naming one of the file's own value bands, are described in
[`docs/CUSTOMIZE.md`](../docs/CUSTOMIZE.md).

## Digest test vector

[`digest-test-vector.v1.json`](digest-test-vector.v1.json) holds expected values for the
canonical JSON form and for the policy, decision and share digests that
[ADR 0016](../docs/adr/0016-digests-and-share-approvals.md) defines: sample values with their
canonical text and SHA-256, one synthetic policy with its digest, and two synthetic requests
with the objects that are hashed and the decision and share digests. The second request
leaves out every optional field or sets it to null, which shows the values that count then.
`scripts/build_digest_test_vector.js` computes the file in JavaScript, without the Python
package:

```bash
node scripts/build_digest_test_vector.js > contracts/digest-test-vector.v1.json
```

`tests/test_digests.py` and `tests/test_shared_space.py` compare it with the Python code. The
decision and share digests in it belong to one version of the rules, so a new
`RULES_VERSION` needs the file written again.
