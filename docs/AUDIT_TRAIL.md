# Audit trail

`legal-function-os audit-trail export` writes what the rules decided for a request file as a
hash-chained log. `legal-function-os audit-trail verify` checks such a log for changes. The code
is [`audit_trail.py`](../src/legal_function_os/audit_trail.py); the log of the bundled
synthetic requests is [`examples/audit-trail.jsonl`](../examples/audit-trail.jsonl).

```bash
legal-function-os audit-trail export --policy policy.json --input requests.csv --out logs
legal-function-os audit-trail verify logs/audit-trail.jsonl --head DIGEST
```

`export` prints the **head** on standard error: the hash of the last record. Keep it apart
from the log, for example in the minutes of the sign-off, and always pass it to `verify`:
some changes [show only with it](#what-verify-finds).

## What is logged

The log changes no decision and adds none. It copies what `triage` decides for the same input
and policy. Requests that do not pass validation stop the run, and no log is written.

| Record (`kind`) | Per | Payload |
| --- | --- | --- |
| `header` | log | Log name, policy name, period, number of requests and `record_count`, which counts every record, the header included |
| `intake` | request | Position in the input, title, type, `accepted`, and the validation warnings for it |
| `routing` | request | Risk, priority, queue, service levels, external counsel, escalations, board attention and the reasons |
| `approval` | request | The approval chain and its last tier, the binding approver |
| `share_approval` | request, only with `--approvals` | The current share digest, how the [share approval](CLI.md#share-approvals) relates to it, and whether the entry is released |

The `approval` record says who **must** approve under the rules. It is no record that a person
did. The name and the note of a share approval are not copied.

## The format

One JSON object per line, UTF-8, each line in the canonical form of
[ADR 0016](adr/0016-digests-and-share-approvals.md) (keys sorted, no spaces). Each record has
exactly these ten keys:

| Key | Value |
| --- | --- |
| `schema` | `legal-function-os.audit-trail.v1` |
| `sequence` | 1 for the header, then one more per record |
| `kind`, `request_id`, `payload` | As in the table of records; `request_id` is `null` in the header |
| `policy_digest`, `rules_version` | The [digest](CLI.md#digests) of the policy and the version of the rules, in every record |
| `decision_digest` | The digest `triage` prints for the request; `null` in the header |
| `previous_hash` | The `record_hash` of the record before it; `null` in the header |
| `record_hash` | SHA-256 of the canonical text of the record without this key |

There is no time in it. Nothing reads a clock, so the same input, policy and rules give the
same bytes and the same head.

## What `verify` finds

| Change | How it shows |
| --- | --- |
| A value was changed | `record_hash` is not the digest of the record |
| A value was changed and the record's own hash recomputed | The next record's `previous_hash` does not match. The last record has no next one: there it shows only with `--head` |
| A record was deleted, added, repeated or moved | `sequence` and `previous_hash` do not follow |
| Records were cut from the end or added there | The header counts another number of records than the file holds |
| A line was written another way (spacing, key order, a repeated key) | It is not the canonical text of its record |
| The hashes from the changed record to the end were recomputed, or the whole log was rewritten | Only with `--head`: the last hash is not the expected head |

Every problem is listed with its line. Exit status 0 means that the log verifies, and 2 that it
does not or cannot be read. A byte order mark, Windows line endings and blank lines are
accepted. `--format json` prints the result as `legal-function-os.audit-trail-verification.v1`.

## What it does not show

- The hashes are **not signatures**. Whoever can edit the file can recompute the hashes from
  the changed record to the end, and without `--head` such a log verifies. For the last record
  that is one hash. A last record cut off together with a changed header is the same case.
- It does not show who wrote the log or when.
- It shows what the rules decide for an input. It does not show that the input was true.

The log of agent actions ([AGENT_REGISTRY.md](AGENT_REGISTRY.md)) has the same format and the
same check.
