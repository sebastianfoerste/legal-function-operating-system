"""Fail when committed demo artifacts differ from deterministic regeneration."""

from __future__ import annotations

import tempfile
from pathlib import Path

from legal_function_os.cli import main as board_cli
from legal_function_os.raas_cli import main as raas_cli

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = (
    "board-pack.md",
    "board-pack.json",
    "legal-capacity-simulation.md",
    "legal-capacity-simulation.json",
    "legal-outcome-control-tower.md",
    "legal-outcome-control-tower.json",
    "legal-outcome-control-tower.html",
    "approval-matrix.md",
    "approval-matrix.json",
    "approval-matrix.html",
    "decision-table.md",
    "decision-table.json",
    "dpa-review.md",
    "dpa-review.json",
    "intake-page.html",
    "message-drafts.json",
    "message-drafts.md",
    "imported-requests.csv",
    "import-review.md",
    "import-review.json",
    "audit-trail.jsonl",
    "agent-registry.md",
    "agent-registry.json",
    "agent-actions.jsonl",
    "board-pack-with-outcomes/board-pack.md",
    "board-pack-with-outcomes/board-pack.json",
    "raas-deal-pack.md",
    "raas-deal-pack.json",
    "raas-deal-room.html",
    "raas-deal-desk.svg",
    "raas-source-manifest.json",
)
# The outcome control tower over the bundled v2 ledger, in its own folder of the examples.
LEDGER_V2 = "service-event-ledger-v2"
LEDGER_V2_EXPECTED = tuple(
    f"{LEDGER_V2}/legal-outcome-control-tower.{suffix}" for suffix in ("md", "json", "html")
)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp_dir:
        output = Path(tmp_dir)
        board_status = board_cli(
            [
                "--input",
                str(ROOT / "src" / "legal_function_os" / "data" / "sample_requests.json"),
                "--out",
                str(output),
                "--period",
                "Q2 2026 (synthetic)",
                "--capacity-scenarios",
                str(ROOT / "src" / "legal_function_os" / "data" / "capacity_scenarios.json"),
                "--capacity-output",
                str(output),
                "--events-input",
                str(ROOT / "src" / "legal_function_os" / "data" / "service_events.json"),
                "--outcome-config",
                str(ROOT / "src" / "legal_function_os" / "data" / "outcome_config.json"),
                "--outcome-output",
                str(output),
                "--approval-matrix-output",
                str(output),
                "--quiet",
            ]
        )
        tower_v2_status = board_cli(
            [
                "control-tower",
                "--events",
                str(ROOT / "src" / "legal_function_os" / "data" / "service_events_v2.json"),
                "--out",
                str(output / LEDGER_V2),
            ]
        )
        dpa_status = board_cli(["dpa-review", "--out", str(output)])
        raas_status = raas_cli(
            [
                "--input",
                str(ROOT / "src" / "legal_function_os" / "data" / "raas_deal.json"),
                "--out",
                str(output),
                "--quiet",
            ]
        )
        intake_status = board_cli(["intake-page", "--out", str(output)])
        drafts_status = board_cli(["message-drafts", "--out", str(output)])
        table_status = board_cli(["policy", "show", "--out", str(output)])
        import_status = board_cli(["request-import", "--out", str(output)])
        trail_status = board_cli(
            ["audit-trail", "export", "--period", "Q2 2026 (synthetic)", "--out", str(output)]
        )
        agents_status = board_cli(["agents", "show", "--out", str(output)])
        actions_status = board_cli(["agents", "log", "--out", str(output)])
        outcomes_status = board_cli(
            [
                "board-pack",
                "--period",
                "Q2 2026 (synthetic)",
                "--events",
                str(ROOT / "src" / "legal_function_os" / "data" / "service_events.json"),
                "--config",
                str(ROOT / "src" / "legal_function_os" / "data" / "outcome_config.json"),
                "--agent-log",
                str(output / "agent-actions.jsonl"),
                "--out",
                str(output / "board-pack-with-outcomes"),
            ]
        )
        statuses = (
            board_status,
            tower_v2_status,
            dpa_status,
            raas_status,
            intake_status,
            drafts_status,
            table_status,
            import_status,
            trail_status,
            agents_status,
            actions_status,
            outcomes_status,
        )
        if any(status != 0 for status in statuses):
            print("generated-artifact check could not regenerate the demo")
            return 1

        drift = []
        for name in (*EXPECTED, *LEDGER_V2_EXPECTED):
            committed = ROOT / "examples" / name
            generated = output / name
            if not committed.is_file():
                drift.append(f"missing committed artifact: examples/{name}")
            elif not generated.is_file():
                drift.append(f"missing regenerated artifact: {name}")
            elif committed.read_bytes() != generated.read_bytes():
                drift.append(f"generated artifact drift: examples/{name}")
        if drift:
            print("\n".join(drift))
            print("Run `make demo` and commit the regenerated artifacts.")
            return 1

    print("generated-artifact check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
