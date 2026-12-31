"""CLI for the synthetic industrial robotics RaaS deal decision pack."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from legal_function_os.bundled import (
    JsonLimitError,
    bundled_path,
    not_in_encoding,
    not_utf8,
    parse_json,
    read_utf8,
    unwritable,
)
from legal_function_os.raas_deal_desk import (
    build_raas_deal_pack,
    render_raas_markdown,
    write_raas_outputs,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a review-gated RaaS deal decision pack from synthetic JSON."
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Path to one synthetic RaaS deal JSON object. Defaults to the bundled deal.",
    )
    parser.add_argument("--out", default=None, help="Output directory for reviewer artifacts.")
    parser.add_argument("--quiet", action="store_true", help="Do not print the markdown pack.")
    parser.add_argument(
        "--fail-on-blocker",
        action="store_true",
        help="Exit non-zero when the signing gate is blocked.",
    )
    args = parser.parse_args(argv)

    try:
        source = Path(args.input) if args.input else bundled_path("raas_deal.json")
        deal = parse_json(read_utf8(source))
        if not isinstance(deal, dict):
            raise ValueError("RaaS deal input must be one JSON object")
        pack = build_raas_deal_pack(deal)
    except UnicodeDecodeError as exc:
        print(f"cannot read {source}: {not_utf8(exc)}", file=sys.stderr)
        return 2
    except JsonLimitError as exc:
        print(f"{source}: {exc}", file=sys.stderr)
        return 2
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    problem = unwritable([args.out])
    if problem:
        print(problem, file=sys.stderr)
        return 2
    if not args.quiet:
        try:
            print(render_raas_markdown(pack))
        except UnicodeEncodeError as exc:
            print(not_in_encoding(exc), file=sys.stderr)
            return 2
    if args.out:
        try:
            write_raas_outputs(pack, Path(args.out))
        except OSError as exc:
            print(f"cannot write {exc.filename or args.out}: {exc.strerror}", file=sys.stderr)
            return 2
    if args.fail_on_blocker and pack.signing_gate["status"] == "blocked":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
