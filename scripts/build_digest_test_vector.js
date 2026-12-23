#!/usr/bin/env node
/* Print contracts/digest-test-vector.v1.json, computed without the Python package.

   node scripts/build_digest_test_vector.js > contracts/digest-test-vector.v1.json

This is a second implementation of docs/adr/0016-digests-and-share-approvals.md. The core's
tests compare its output with the committed file and with the Python code. Raise
RULES_VERSION here together with the one in src/legal_function_os/rules.py. Synthetic data. */

"use strict";

const crypto = require("crypto");

const RULES_VERSION = 1;

// The text of RFC 8785 for the values the record accepts. sort() compares UTF-16 code units.
function canonical(value) {
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  if (value !== null && typeof value === "object") {
    const members = Object.keys(value).sort().map((key) => JSON.stringify(key) + ":" + canonical(value[key]));
    return "{" + members.join(",") + "}";
  }
  return JSON.stringify(value);
}

function digest(value) {
  return crypto.createHash("sha256").update(Buffer.from(canonical(value), "utf8")).digest("hex");
}

const SAMPLES = [
  { b: [3, 1, 2], a: { z: null, y: true }, B: -7 },
  {
    title: "Prüfung der Verträge: Müller & Söhne",
    note: '"quoted", back\\slash, solidus /, tab\t, line\nbreak',
  },
  { control: "\u0001\u001f\u007f", separators: "\u2028\u2029", "emoji in a value": "\u{1F600}" },
  [],
  {},
  "",
  0,
  Number.MAX_SAFE_INTEGER,
  false,
  null,
];

const POLICY = {
  schema: "legal-function-os.policy.v1",
  name: "Beispiel GmbH, Rechtsabteilung (synthetic)",
  description:
    "Every threshold starts at a band of its own, so that no two of them can be mistaken for one another.",
  value_bands: [
    "ohne Wert", "<10k", "10k-50k", "50k-100k", "100k-250k", "250k-500k", "500k-1m", "1m-5m", "5m-10m", ">10m",
  ],
  routing: {
    by_type: {
      commercial_contract: "Verträge",
      dpa: "Datenschutz",
      ai_governance: "KI-Recht",
      corporate: "Gesellschaftsrecht",
      fundraising: "Gesellschaftsrecht",
      dispute: "Prozessführung",
      "prüfauftrag": "Verträge",
    },
    unknown_type: "Eingang",
    non_eea_transfer: "Datenschutz",
  },
  sla: {
    P1_blocker: { response_hours: 2, resolution_days: 1 },
    P2_high: { response_hours: 6, resolution_days: 2 },
    P3_standard: { response_hours: 12, resolution_days: 4 },
    P4_low: { response_hours: 30, resolution_days: 9 },
  },
  approval: { legal_ops_lead_from: "<10k", general_counsel_from: "50k-100k", board_note_from: "500k-1m" },
  risk: {
    high_from: { value_band: "250k-500k", reason: "Value from EUR 250,000." },
    medium_from: { value_band: "10k-50k", reason: "Value from EUR 10,000." },
    dispute_high_from: { value_band: "100k-250k", reason: "Dispute from EUR 100,000." },
    elevated_types: ["corporate", "ai_governance"],
  },
  external_counsel: { dispute_from: "1m-5m" },
  escalation: {
    board_awareness_from: { value_band: "5m-10m", message: "Value from EUR 5 million: tell the board." },
    dispute_board_attention_from: ">10m",
  },
  x_approved_by: "Kim Example (synthetic), 2026-12-01",
};

// The second request leaves out what a request can leave out, and its type is null.
const REQUESTS = [{
  id: "REQ-2001",
  title: "Klageerwiderung Müller & Söhne (synthetic)",
  type: "dispute",
  counterparty: "Müller & Söhne (synthetic)",
  value_band: "100k-250k",
  personal_data: true,
  uncapped_liability: null,
  urgency: "high",
  deadline: "2027-01-15",
  awaiting_business_input: true,
  x_matter_number: "M-1",
}, {
  id: "REQ-2002",
  title: "Anfrage ohne weitere Angaben (synthetic)",
  type: null,
}];

// Your own keys are not part of the policy digest.
const { x_approved_by: _note, ...applied } = POLICY;
const policyDigest = digest(applied);

function digestsOf(request) {
  const flag = (name) => request[name] === true;
  const decisionInput = {
    policy_digest: policyDigest,
    request: {
      id: request.id,
      title: request.title,
      type: request.type ?? "",
      value_band: request.value_band ?? POLICY.value_bands[0],
      personal_data: flag("personal_data"),
      non_eea_transfer: flag("non_eea_transfer"),
      uncapped_liability: flag("uncapped_liability"),
      urgency: request.urgency ?? "standard",
      sla_breached: flag("sla_breached"),
    },
    rules_version: RULES_VERSION,
  };
  const shareInput = {
    decision_digest: digest(decisionInput),
    released: {
      awaiting_business_input: flag("awaiting_business_input"),
      deadline: request.deadline ?? null,
    },
  };
  return {
    request,
    decision_digest_input: decisionInput,
    decision_digest: digest(decisionInput),
    share_digest_input: shareInput,
    share_digest: digest(shareInput),
  };
}

const vector = {
  schema: "legal-function-os.digest-test-vector.v1",
  about:
    "Synthetic data. Expected values for the canonical JSON form and the three digests that docs/adr/0016-digests-and-share-approvals.md defines. An implementation that computes other values does not follow that record.",
  canonical_json: SAMPLES.map((value) => ({ value, canonical: canonical(value), sha256: digest(value) })),
  policy: POLICY,
  policy_digest: policyDigest,
  requests: REQUESTS.map(digestsOf),
};

// The invisible characters of the samples are escaped, so the file shows them.
const visible = (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0");
process.stdout.write(JSON.stringify(vector, null, 2).replace(/[\u007f\u2028\u2029]/g, visible) + "\n");
