# 0016. One canonical form for digests, and a share approval counts only for the request it was given for

- Status: Accepted (2026-12-23)
- Date: 2026-12-22
- Amends [ADR 0011](0011-requester-vocabulary.md), Decision 2: fields are added to
  `legal-function-os.shared-space.v1`, and entries it released before are withheld.
- Uses the form that [ADR 0012](0012-intake-guidance.md) gave a guidance review, and applies
  to a share approval what [ADR 0013](0013-approval-bound-to-the-reviewed-state.md) records
  for the final approval in the supervised agent's pilot.

## Context

**A policy could not be named exactly.** `triage` printed the name of the policy it applied,
and the board pack printed none. Two files can carry the same name and different
thresholds, so an output did not say which thresholds it rests on, and a person who
approved the thresholds had nothing to refer to that changes when they change.

**A share approval named a request by its id alone.** The shared space released an entry when
an approval for its id carried a name and a note of at least 20 characters. An approval
given for a request below EUR 50,000 went on releasing the entry after the same request had
moved above EUR 1 million with uncapped liability, although its approval chain had grown
from the Reviewer to General Counsel and a board note. The entry also shows the title, the
queue, the service level, the deadline and what the requester has to do, and each of them
could change after the approval.

**The repository had several ways to hash JSON.** They differ in the spaces between the parts
and in how they write characters outside ASCII, and none refuses a value that another
program would write differently. A digest that a person records and another program checks
needs one form.

## Decision

1. **One canonical form.** `src/legal_function_os/canonical.py` writes a value as JSON with
   the keys of every object sorted, no spaces between the parts, and every character as it is
   (only the quotation mark, the backslash and the control characters below U+0020 are
   escaped). The digest is the SHA-256 of that text in UTF-8, in lower-case hex. For the
   values accepted here this is the text of RFC 8785 (JSON Canonicalization Scheme).
   Refused are the values that programs write or sort differently: a number with a decimal
   point or an exponent, a whole number beyond 2^53 - 1, a key with a character above U+FFFF
   (Python sorts keys by code point, RFC 8785 by UTF-16 code unit), text with an unpaired
   surrogate, and any type JSON does not have. Nothing is converted to text.
2. **The policy digest** is the digest of the policy as the rules apply it
   (`Policy.to_dict()`): every value of the file, without `$schema` and without the keys that
   start with `x_` or `_`. A sign-off noted in such a key therefore does not change the digest
   it names. The one exception is `routing.by_type`: every key there is a request type, also
   one that starts with `x_` or `_`, and part of the digest. A policy without a canonical form
   is refused when it is read, with the place of the problem. `triage`, `board-pack`,
   `policy show`, `validate --coverage` and the MCP tools `triage_requests` and `board_pack`
   give the name of the policy and this digest. The Markdown of `policy show` and `validate --coverage`
   prints a text of the policy that would not read as itself, because of white space or an
   invisible character, in quotation marks with that character as an escape, so nobody signs
   off a name the rules do not match. A request type with such a character stays valid, and a
   note on standard error names it. What a Markdown renderer would take for markup in a text of
   the policy is escaped with a backslash, so the text reads as itself on the rendered page
   too.
3. **The rules carry a version.** `RULES_VERSION` in `src/legal_function_os/rules.py` is a
   whole number that goes up with every change of what `decide()` returns for some request and
   policy, a wording included. A test compares the decisions for more than 20,000 requests
   under three policies with a recorded digest and fails when they change under the same
   number. The status of a shared-space entry, `blocked` for a P1 blocker or a missed service
   level and `in_review` otherwise, is not part of `decide()`; a change of that rule needs a
   new `RULES_VERSION` as well.
4. **The decision digest**, `decision_digest` on every decision, is the digest of this object:

   ```text
   {"policy_digest": ..., "request": {...}, "rules_version": 1}
   ```

   `request` holds the nine fields `decide()` reads (`DECISION_FIELDS`): `id`, `title`,
   `type`, `value_band`, `personal_data`, `non_eea_transfer`, `uncapped_liability`, `urgency`
   and `sla_breached`. Each is taken as the rules read it, and a field that is null counts as
   left out: a flag is then `false`, the value band the lowest band of the policy, the urgency
   `standard` and the type `""`. A log exported again with every default written out gives the
   same digest. Requests with one decision digest get one decision, its wording included: the
   reasons name a missing urgency as `standard`, and the decision gives a missing type as
   `unknown`. A test records which fields `decide()` reads, for requests without a type too,
   so a tenth one cannot be read without joining the digest.
5. **The share digest** covers what a share approval releases. It is the digest of this object:

   ```text
   {"decision_digest": ..., "released": {"awaiting_business_input": ..., "deadline": ...}}
   ```

   A deadline that is left out is `null`. The entry shows the deadline as `next_update_due` and
   words `requester_action` by `awaiting_business_input`. No decision reads either, so they
   are bound here and leave the decision digest alone.
6. **An approval records the share digest.** The approvals file (`--approvals`) maps a request
   id to `approved_by`, `note` and `share_digest`, the value `legal-function-os triage` prints
   for the request. The entry says how the approval stands in `approval_binding`, and why it is
   withheld in `approval_note`:

   | `approval_binding` | When | `approval_note` | Entry |
   | --- | --- | --- | --- |
   | `null` | No approval, or one without a name or a note of 20 visible characters | `null` | withheld |
   | `matches` | The recorded digest is the current one | `null` | released |
   | `stale` | Another digest is recorded | approval does not match the current digest: the request, the policy or the rules differ from what was approved | withheld |
   | `unverifiable` | No digest is recorded | approval records no digest; approve again against the current digest | withheld |

   An approval is documented when its name has at least one visible character and its note at
   least 20 visible characters, a run of white space counted as one. Not visible are the format
   characters, the control characters and the other characters nobody reads, a fixed list in
   `src/legal_function_os/visible_text.py` that holds the characters by which the pilot counts
   its reasons ([ADR 0010](0010-triage-verbs.md)); a test compares the two. An approval that is
   not documented, or whose request is not in the log, is used for nothing, and the command that
   reads the file names it on standard error.

   The digest covers the policy, so `triage` and the command that reads the approvals need the
   same `--policy`. A digest taken under another policy or for another request is `stale` as
   well, although nothing changed: the code sees that two digests differ, not why.

   A `share_digest` that is left out, `null` or `""` counts as no digest recorded. Anything
   else that is not 64 lower-case hex digits is refused before anything is written, with exit
   status 2.
7. **The counts.** The summary of the shared space counts `approval_stale` and
   `approval_unverifiable`. The board pack shows the same summary under "Share approvals" when
   it is given the approvals (`board-pack --approvals`), and `share_approvals` is `null` when
   it is not.
8. **`shared-space.v1` stays v1.** Five fields are added: `approval_binding` and
   `approval_note` on an entry, the two counts in the summary, and `approval_binding_rule`
   beside `share_gate`. No field is renamed or removed, and `share_gate` and the German
   sentences keep their words. The output carries no digest, no approver and no note of the
   approver: a requester who sees a digest could try values for the fields they are not shown
   until it matches.
9. **One test vector.** [`contracts/digest-test-vector.v1.json`](../../contracts/digest-test-vector.v1.json)
   holds a synthetic policy, two synthetic requests, one of them with every optional field left
   out or null, and the expected text and digests.
   `scripts/build_digest_test_vector.js` computes it without the Python package, and the
   core's tests compare the two. Another program that checks these digests can test itself
   against it.

## Consequences

- **Approvals recorded before this change release nothing.** Each has to be given again
  against the current share digest. Keeping them would have kept the defect for every
  approval that exists.
- Any change to the policy, a reworded description included, ends every share approval, and so
  does a new `RULES_VERSION`. The binding is deliberately broad: which change matters for an
  approval is for the approver to say.
- A digest is not a signature. Anyone who can edit the approvals file can write a name and copy
  the digest `triage` prints. The binding shows that the request, the policy or the rules
  differ from what the approval recorded. It does not show which of them differs, when it
  changed or who recorded the approval.
- The digests are not a fingerprint that hides the request: someone who has a digest and most
  of the fields can find the rest by trying values.
- A request with an unpaired surrogate in a text of a field the format names is now an error in
  `validate`, in `dependencies` at any depth, with the place. It passed the check before, and
  `triage`, or the command that writes the field to a file, then stopped with a traceback.
- Besides the tests, only the command line and the board pack read the shared space. The
  command line names on standard error each request that is withheld although an approval for it
  is documented, and the board pack counts the approvals when it is given them (Decision 7).
  When ADR 0011 was written, only the tests read it.
- **Older digests stay as they are.** They are stored or published, and a new form would change
  them without a gain. In the core these are `source_digest` in
  `src/legal_function_os/raas_sources.py` and the `resource_digest` of the knowledge portal
  in `src/legal_function_os/collaboration_workspace.py`. In the supervised agent they are
  all of its digests, among them the audit hash in `supervised-agent/models.py`, the hash
  chain of the pilot's store and `canonical_sha256` in
  `supervised-agent/src/pilot/evidence/harness_review.py`. `guidance_digest` in
  `src/legal_function_os/intake_page.py` already gives the digest of Decision 1. A new digest
  in the core uses `canonical_digest`.

## Alternatives rejected

- **Releasing an approval without a digest, with a marker.** The entry would still show what
  nobody approved, and a marker does not reach the requester who reads the status.
- **Reusing the decision digest for the approval.** The deadline and the open question to the
  business could then change after the approval and be released. Adding both to the decision
  digest would change the digest of a decision that is the same.
- **`shared-space.v2`.** A consumer of v1 reads the fields it knows and finds them unchanged.
  It sees fewer released entries, as it does whenever an approval is missing.
- **Hashing the policy file as it stands.** Its layout, the order of its keys and the note of
  the sign-off itself would change the digest.
- **Sorting keys the way RFC 8785 does, and accepting every key.** The core would carry its own
  JSON writer for request types no one has used. Refusing them keeps the standard library's.

## Left to the owner

- Whether an approval should also expire after a time. The core reads no clock, so the
  approvals file would have to carry the date it is compared with.

Note (2026-12-24): what the review of pull request #77 corrected. An independent review of
that day led to these corrections, and the owner's delegate decided them. No release holds
this record's change yet, so the sentences above are corrected in place.

- **Rules version 1 is what the first release with it will hold.** No release carries
  `RULES_VERSION`, so the wordings below changed under version 1 and the decisions were
  recorded for it again.
- **Decision 2, the keys of `routing.by_type`.** The sentence on the exception is new. The
  record, the table and the documents said without it that a key that starts with `x_` or `_`
  is not part of the digest. The rules read every key of that object as a request type, as
  they did before this record, so a note there changed the digest and became a route.
- **Decision 2, names as the rules match them.** The last three sentences are new. The table
  dropped white space at the ends of a name and joined a run of it, so it printed the type
  `dispute` for one with a space behind it, while a request of type `dispute` went to the
  queue for unknown types. On a rendered page a queue named `<open>` left an empty cell, and a
  description that began like a code fence or a comment hid the tables. The line that lists
  the value bands now puts each name in quotation marks, because a name can hold a comma. The
  JSON was exact and is unchanged. Letters that look alike, such as a Latin and a Cyrillic
  one, are still printed as they are.
- **Decision 3, what the test holds.** It said that the test compares the decisions for more
  than 5,000 requests. Those were made under the policy of the test vector alone, and nearly
  all of them gave a value band and an urgency. A dispute rule, a rule for a type that policy
  lacks and a rule for a request without a value band could change under the same number. The
  test now takes the default policy and a policy whose routing table lacks the four types the
  rules name as well, with every type, value band, urgency and flag, given and left out.
- **Decision 3, the status rule.** The sentence on the status of a shared-space entry is new.
  An approval releases that status, and no recorded decision shows a change of its rule.
- **Decision 4, one digest and one decision.** A null, a missing and an empty field already
  gave one digest, but the reasons said "urgency 'None'" for a null urgency, and the decision
  repeated a type that was not given as `null`, as an empty text or as `unknown`.
- **Decision 4, the fields.** The test on the fields `decide()` reads did not see what the
  risk rules read of a request without a type, because they were given a copy of it. They now
  read the request itself, and the test covers such requests.
- **Decision 6, why an approval is withheld.** The note for `stale` was "approval covers an
  earlier version". That is not true of a digest that `triage` printed without the `--policy`
  used later, or that belongs to another request. The note for `unverifiable` was "approval
  predates digest binding; approve again against the current digest", which is not true of an
  approval written later without a digest. The binding values, the field names and the two
  counts stay. The paragraph below the table is new.
- **Decision 6, what counts as documented.** The paragraph on it is new, and the table says
  "visible characters". A name and a note were judged without their white space only, so a
  name of zero-width spaces released an entry with nobody named. Which characters are left out
  was decided for the pilot's reasons on 2026-12-08. An approval used for nothing was named
  nowhere.
- **Decision 6, no digest.** The sentence on the refused digest did not say that `null` and
  `""` count as no digest recorded.
- **Consequences, unpaired surrogates.** The sentence said "in one of its texts". The check read
  the items of `dependencies` but nothing inside them, and it reads no field of your own,
  which no output repeats.
- **Consequences, what the binding shows.** The sentence said that the binding shows that a
  request changed after its approval was recorded. It shows a difference, and not that
  something changed or when.
