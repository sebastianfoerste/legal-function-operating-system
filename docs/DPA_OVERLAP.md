# DPA checks here and in `dpa-review`: where they meet

This repository checks data processing agreements with the DPA clause review
([MODULES.md](MODULES.md#dpa-clause-review-avv--auftragsverarbeitungsvertrag-art-28-gdpr--dsgvo)).
A separate project,
[`dpa-and-data-transfer-review`](https://github.com/sebastianfoerste/dpa-and-data-transfer-review)
(package `dpa-review`), also checks them against Article 28 GDPR. This note records where
the checks of the two projects meet. "Here" is this repository and "there" is the other
project.

## What this note is, and what it is not

The note sets each row of this repository's playbook, with the citation this repository
states for it, beside the rule ids of the other project and the citations that project
states. It is a mapping of identifiers, not a statement that two checks are legally
equivalent. Two checks that name the same provision can read different things, as the
next section shows.

The note changes and replaces no rule, pattern, citation or example in either project,
and no command of either project reads it. The repository owner reviews the mapping.

Snapshot: this repository at version 0.4.0; the other project at `dpa-review` 0.1.0,
commit `8ec67c1` of 2026-12-24 on its `main` branch. Every identifier and citation in the
"there" columns is written as that commit states it, in `src/dpa_review/checks.py`,
`docs/rules.md` and `docs/input-format.md`.

## How the two differ in method

| Aspect | Here | There |
| --- | --- | --- |
| Reads | The text of each clause | Facts recorded about the agreement: JSON booleans, enums, lists and short descriptions. It works on a structured description, not on the contract text |
| Input | A JSON array of agreements. Each has an `id`, an optional `title` and `clauses`, an object of playbook key to clause text | One JSON object per agreement, with the sections `processing`, `art28_clauses`, `breach_notification`, `subprocessors`, `transfers` and, optionally, `ccpa`. An unknown key is refused |
| How a result is reached | Regular expressions for German and English terms, one set per statutory element. A row passes when every element is found. A term preceded by a negation within a few words counts as negated, not as found | Each rule reads one recorded fact, or a few. A flag that is `false`, `null` or omitted reads as "the agreement does not contain this" |
| Result | Per row `pass`, `review` or `missing`; per element `found`, `negated` or `missing`. `blocker_count` counts the `missing` rows | Per finding `PRESENT`, `MISSING` or `NEEDS_REVIEW`, with a severity (`HIGH`, `MEDIUM`, `LOW` or `INFO`). Per agreement a review state: `BLOCKED`, `NEEDS_REVIEW` or `CLEARED_FOR_REVIEW` |
| Output | JSON with the schema id `legal-function-os.dpa-review.v1`, and a Markdown table per agreement | A review packet as JSON and Markdown, and SARIF |
| Citation style | German: `Art. 28 Abs. 3 lit. a DSGVO` | English: `GDPR Art. 28(3)(a)`. Its rule catalogue marks every citation `VERIFY` at the snapshot: no check against the primary source is recorded |
| Languages | Labels in German and English; terms for German and English clause text | English |
| Covers | Art. 28(3) GDPR: points (a) to (h) and the second subparagraph | The clauses of Art. 28(2) to (4), the description of the processing, the processor's breach notice, transfers under Chapter V and CCPA service-provider terms |
| What it is for | Showing which statutory elements the wording of an agreement covers, as one module of this toolkit | A first-pass review packet for one agreement and its international transfers, built from a structured description |

## Table A: the playbook here, row by row

The rows are `DPA_PLAYBOOK` in
[`contract_intelligence.py`](../src/legal_function_os/contract_intelligence.py), in the
order of `CLAUSE_KEYS`. "Required: no" means that an absent clause yields `review`, not
`missing`. "Checks there" names the rule ids of the other project that stand beside the
row, or says "no counterpart".

| Row here | Citation here | Required | Elements here | Checks there | Note |
| --- | --- | --- | --- | --- | --- |
| `documented_instructions` | Art. 28 Abs. 3 lit. a DSGVO | yes | `documented_instructions`, `third_country_transfers` | `art28.process_on_documented_instructions` | One flag there (`GDPR Art. 28(3)(a)`), two elements here. The flag is described there by the documented instructions alone. The element `third_country_transfers` has no counterpart: the `transfer.*` rules there read the recorded transfer basis, not this wording. |
| `confidentiality_commitment` | Art. 28 Abs. 3 lit. b DSGVO | yes | `confidentiality` | `art28.confidentiality_commitment` | One flag there (`GDPR Art. 28(3)(b)`), one element here. The key is spelt the same in both projects (see [Cautions](#cautions)). |
| `security_measures` | Art. 28 Abs. 3 lit. c DSGVO | yes | `article_32_measures` | `art28.security_measures_art32` | One flag there (`GDPR Art. 28(3)(c) / Art. 32`), one element here. |
| `subprocessor_authorization` | Art. 28 Abs. 3 lit. d DSGVO | yes | `subprocessor_authorization` | `subprocessor.authorization`, `subprocessor.flowdown` | No rule there cites Art. 28(3)(d). The two rules cite `GDPR Art. 28(2)` and `GDPR Art. 28(4)`, the paragraphs named in the wording this repository quotes for lit. d. An enum and a flag there, one element here. That element is labelled for the prior authorisation; no element here is labelled for the flow-down (Table B). The key is spelt the same in both projects (see [Cautions](#cautions)). |
| `data_subject_rights_assistance` | Art. 28 Abs. 3 lit. e DSGVO | yes | `data_subject_rights` | `art28.assist_data_subject_requests` | One flag there (`GDPR Art. 28(3)(e)`), one element here. |
| `breach_and_dpia_assistance` | Art. 28 Abs. 3 lit. f DSGVO | yes | `security_of_processing`, `breach_notification`, `dpia`, `prior_consultation` | `art28.assist_security_breach` | One flag there (`GDPR Art. 28(3)(f)`), four elements here. `breach.processor_notifies` there is a separate rule with another citation (Table B). |
| `deletion_return` | Art. 28 Abs. 3 lit. g DSGVO | yes | `deletion_or_return` | `art28.delete_or_return_on_termination` | One flag there (`GDPR Art. 28(3)(g)`), one element here. |
| `audit_rights` | Art. 28 Abs. 3 lit. h DSGVO | yes | `information_to_demonstrate_compliance`, `audits_and_inspections` | `art28.audit_and_inspection_rights` | One flag there (`GDPR Art. 28(3)(h)`), two elements here. |
| `unlawful_instruction_notice` | Art. 28 Abs. 3 UAbs. 2 DSGVO | no | `informs_of_infringing_instruction` | no counterpart | No rule and no input key there for the second subparagraph of Art. 28(3). |

## Table B: checks there with no counterpart here

No row or element of the playbook here reads what these rules read. One rule stands in
both tables: `subprocessor.flowdown` meets the lit. d row through the paragraph it cites,
and no element here is labelled for it.

| Check there | Citation there | Reads |
| --- | --- | --- |
| `processing.subject_matter` | GDPR Art. 28(3) | `processing.subject_matter`: a description, or `true` |
| `processing.duration` | GDPR Art. 28(3) | `processing.duration`: a description, or `true` |
| `processing.nature_and_purpose` | GDPR Art. 28(3) | `processing.nature_and_purpose`: a description, or `true` |
| `processing.data_types` | GDPR Art. 28(3) | `processing.data_types`: a list of strings |
| `processing.data_subjects` | GDPR Art. 28(3) | `processing.data_subjects`: a list of strings |
| `subprocessor.flowdown` | GDPR Art. 28(4) | `art28_clauses.subprocessor_flowdown`: a boolean |
| `breach.processor_notifies` | GDPR Art. 33(2) | `breach_notification.processor_notifies_controller`, a boolean, and `breach_notification.timing`, the notice period as the agreement words it. No row here cites Art. 33(2); the lit. f element `breach_notification` here matches breach terms in the lit. f clause and reads no notice period |
| `transfer.<country>` | Set by the transfer basis; `GDPR Art. 44-46` for a destination in the EEA | `transfers.destinations`, `transfers.mechanisms` and further facts recorded per destination |
| `transfer.subprocessor.<name>` | `GDPR Art. 28(4) /` followed by the articles of the transfer basis | `subprocessors[].country`, `subprocessors[].transfer_mechanism` and further facts recorded per sub-processor |
| `transfer.impact_assessment` | GDPR Art. 46 (CJEU C-311/18); EDPB Recommendations 01/2020 | `transfers.transfer_impact_assessment`: a boolean |
| `ccpa.service_provider_terms` | Cal. Civ. Code §§ 1798.140(ag), 1798.100(d) (CCPA, as amended by the CPRA) | `ccpa.service_provider_terms`: a boolean |

## Cautions

- **The same key, another type of value.** `confidentiality_commitment` and
  `subprocessor_authorization` are keys in both projects. Here each holds the text of a
  clause, under `clauses`. There, under `art28_clauses`, the first is a JSON boolean and
  the second is one of `specific`, `general` and `none`. Neither project accepts the
  other's input file: this one expects an array of agreements, that one a single object.
- **A check in one project is not a check in the other.** A row that is `pass` here
  records no fact there, and a finding that is `PRESENT` there says nothing about the
  wording of a clause. Where Table A names a check there beside a row here, the two
  still differ in what they read: one flag there stands beside up to four elements here.
- **Neither output states that an agreement is lawful.** The review here states a
  coverage result of the statutory wording. It reads words, not meaning, and human
  review is required. The other project calls its output a first-pass review: even its
  state `CLEARED_FOR_REVIEW` still needs a lawyer's sign-off.

## How this note is kept current

[`tests/test_dpa_overlap.py`](../tests/test_dpa_overlap.py) reads Table A and compares
the "here" columns with `DPA_PLAYBOOK`: the keys in the order of `CLAUSE_KEYS`, each
citation, whether the row is required, and the element keys in order. A change of the
playbook here fails that test until this note is updated. The test also holds the rule
ids of both tables as a fixed mapping, so that they cannot change by accident, and it
checks that the review of the bundled agreements still equals
[`examples/dpa-review.json`](../examples/dpa-review.json).

The "there" columns are a snapshot of the commit named at the top. The test does not
read the other project, which is not present where the tests of this repository run, so
nothing fails here when a rule id or a citation changes there. A person then has to
compare this note with the other project's rule catalogue, update the tables, the
snapshot line and the mapping in the test, and the owner reviews the result.
