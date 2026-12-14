import json
from pathlib import Path

from src.cli import build_parser, run

ROOT = Path(__file__).resolve().parents[1]
# The changelog entry of release 0.4.0 on the format of the change set, by its opening
# words, the command line of v0.3.0 it gives, the name of the format the command writes
# now, the keys the format had under its first name, `document.change-set.v1`, and the
# keys it gained. tests/test_research_docs.py of the parent holds the entry in full.
CHANGE_SET_ENTRY_OPENING = (
    "- Supervised agent: the change set that `--collaboration-output-dir` writes is "
)
CHANGE_SET_COMMAND = (
    "python -m src.cli --input examples/matters/saas_msa_deviation.json "
    "--collaboration-output-dir DIR"
)
CHANGE_SET_FORMAT = "document.change-set.v2"
CHANGE_SET_V1_KEYS = (
    "schema",
    "source_digest",
    "playbook_version",
    "changes",
    "sourcePreserved",
    "exportAllowed",
)
CHANGE_SET_NEW_KEYS = ("assessment_id", "playbook_id", "coverageProblems", "allChangesDecided")


def test_cli_writes_json_and_review_packet(tmp_path):
    json_output = tmp_path / "assessment.json"
    packet_output = tmp_path / "packet.md"
    commitments_output = tmp_path / "commitments.json"
    sources_output = tmp_path / "sources.json"
    review_runner_output = tmp_path / "review-runner.json"
    manifest_output = tmp_path / "manifest.json"
    trust_cockpit_output = tmp_path / "trust-cockpit.md"
    trust_cockpit_json_output = tmp_path / "trust-cockpit.json"
    audit_chain_output = tmp_path / "audit-chain.json"
    parser = build_parser()
    args = parser.parse_args(
        [
            "--input",
            "examples/matters/enterprise_dpa.json",
            "--json-output",
            str(json_output),
            "--packet-output",
            str(packet_output),
            "--commitments-output",
            str(commitments_output),
            "--sources-output",
            str(sources_output),
            "--review-runner-output",
            str(review_runner_output),
            "--manifest-output",
            str(manifest_output),
            "--trust-cockpit-output",
            str(trust_cockpit_output),
            "--trust-cockpit-json-output",
            str(trust_cockpit_json_output),
            "--audit-chain-output",
            str(audit_chain_output),
        ]
    )

    payload = run(args)

    assert payload["export_allowed"] is False
    assert json.loads(json_output.read_text(encoding="utf-8"))["assessment_id"].startswith("loa_")
    assert "LegalOps Review Packet" in packet_output.read_text(encoding="utf-8")
    commitments = json.loads(commitments_output.read_text(encoding="utf-8"))
    assert commitments["assessment_id"] == payload["assessment_id"]
    assert len(commitments["commitments"]) == 3
    sources = json.loads(sources_output.read_text(encoding="utf-8"))
    assert sources["assessment_id"] == payload["assessment_id"]
    assert sources["source_verifications"][0]["status"] == "pass"
    review_runner = json.loads(review_runner_output.read_text(encoding="utf-8"))
    assert review_runner["schema"] == "legal-ops-agent.source-verified-review-packet-run.v1"
    assert review_runner["assessment_id"] == payload["assessment_id"]
    assert review_runner["policy_envelope"]["external_actions_allowed"] is False
    assert "LegalOps Review Packet" in review_runner["markdown_packet"]
    manifest = json.loads(manifest_output.read_text(encoding="utf-8"))
    assert manifest["schema"] == "legal-ops-agent.artifact-manifest.v1"
    assert manifest["assessment_id"] == payload["assessment_id"]
    assert manifest["local_integrity_signature"]["algorithm"] == "sha256"
    assert len(manifest["local_integrity_signature"]["value"]) == 64
    assert {item["name"] for item in manifest["artifacts"]} == {
        "assessment_json",
        "review_packet_markdown",
        "customer_commitment_register_json",
        "source_verification_json",
        "source_verified_review_packet_runner_json",
    }
    trust_cockpit = json.loads(trust_cockpit_json_output.read_text(encoding="utf-8"))
    assert trust_cockpit["schema"] == "legal-ops-agent.trust-cockpit.v1"
    assert trust_cockpit["assessment_id"] == payload["assessment_id"]
    assert trust_cockpit["decision_summary"]["export_allowed"] is False
    assert trust_cockpit["review_gate"]["external_actions_allowed"] is False
    assert trust_cockpit["artifact_summary"]["artifact_count"] == 5
    assert "LegalOps Trust Cockpit" in trust_cockpit_output.read_text(encoding="utf-8")
    audit_chain = json.loads(audit_chain_output.read_text(encoding="utf-8"))
    assert audit_chain["verified"] is True
    assert audit_chain["event_count"] == 1


def test_the_collaboration_bundle_holds_the_change_set_the_changelog_names(tmp_path, monkeypatch):
    # v0.3.0 wrote `document.change-set.v1` with the key `exportAllowed` for this command
    # line, and no changelog entry said that the format changed until release 0.4.0 was
    # prepared. The entry is read here, and its command line is run as it stands, with a
    # new folder in place of `DIR`: what the entry says the command writes now is what it
    # writes.
    changelog = (ROOT.parent / "CHANGELOG.md").read_text(encoding="utf-8")
    release = changelog.split("\n## [0.4.0]", 1)[1].split("\n## [", 1)[0]
    changed = release.split("### Changed", 1)[1].split("\n### ", 1)[0]
    [entry] = [line for line in changed.splitlines() if line.startswith(CHANGE_SET_ENTRY_OPENING)]
    new_keys = ", ".join(f"`{key}`" for key in CHANGE_SET_NEW_KEYS[:-1])
    for sentence in (
        f"{CHANGE_SET_ENTRY_OPENING}`{CHANGE_SET_FORMAT}`, and it has no `exportAllowed` key. ",
        f"Under v0.3.0 `{CHANGE_SET_COMMAND}`, run in `supervised-agent/`, wrote "
        "`DIR/document-change-set.json` with the schema `document.change-set.v1`, the key "
        "`exportAllowed` and two proposed changes with one and the same wording. ",
        f"The same command now writes the schema `{CHANGE_SET_FORMAT}` without `exportAllowed`, "
        f"with the new keys {new_keys} and `{CHANGE_SET_NEW_KEYS[-1]}`, and with no proposed "
        "change: without `--collaboration-source-docx` there is no document to locate a "
        "change in. ",
        "`supervised-agent/tests/test_cli.py` runs the command against this entry, ",
    ):
        assert entry.count(sentence) == 1, sentence

    *program, input_flag, matter, folder_flag, folder = CHANGE_SET_COMMAND.split()
    assert program == ["python", "-m", "src.cli"] and folder == "DIR"
    # The command is run in `supervised-agent/`, whatever directory the suite was started
    # in. Without SOURCE_DATE_EPOCH the matter list is dated by its fixed default, so the
    # run reads nothing of the machine's environment.
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv("SOURCE_DATE_EPOCH", raising=False)
    bundle = tmp_path / "bundle"
    run(build_parser().parse_args([input_flag, matter, folder_flag, str(bundle)]))

    assert sorted(path.name for path in bundle.iterdir()) == [
        "document-change-set.json",
        "matter-list.json",
        "matter-timeline.json",
        "review-room.html",
    ]
    written = json.loads((bundle / "document-change-set.json").read_text(encoding="utf-8"))
    assert written["schema"] == CHANGE_SET_FORMAT
    assert "exportAllowed" not in written
    assert [key for key in CHANGE_SET_V1_KEYS if key not in written] == ["exportAllowed"]
    assert [key for key in written if key not in CHANGE_SET_V1_KEYS] == list(CHANGE_SET_NEW_KEYS)
    assert written["changes"] == []
