# legal-function-operating-system

[![ci](https://github.com/sebastianfoerste/legal-function-operating-system/actions/workflows/ci.yml/badge.svg)](https://github.com/sebastianfoerste/legal-function-operating-system/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
[![MIT](https://img.shields.io/badge/license-MIT-green)](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/LICENSE)

**Legal requests in → risk, owner, SLA, approval tier and a board pack out — deterministic rules, no LLM in the decision path.**

![Terminal output of the board pack: executive summary, board-attention table and SLA breach, generated from synthetic requests](https://raw.githubusercontent.com/sebastianfoerste/legal-function-operating-system/main/docs/demo.svg)

> All bundled data is synthetic. Every consequential decision requires human review.
> This repository does not provide legal or accounting advice.

## Try it in one command

No clone needed (Python 3.10 or later, standard library only):

```bash
uvx legal-function-os
```

Or install it with `pip install legal-function-os`.

`raas-deal-desk` is the second entry point (deal decision pack). Both accept `--input` ([request format](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/docs/INPUT_FORMAT.md)).

## Example output

From the output of the command above:

```text
## Executive summary

- **8** legal requests handled · **5** high-risk
- **5** require GC sign-off · **3** flagged for board attention
- **3** external-counsel referrals · **1** SLA breach
```

Full pack: [`examples/board-pack.md`](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/examples/board-pack.md). `legal-function-os policy show` prints the thresholds and rules behind it as [one table](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/examples/decision-table.md), and both carry the same policy digest.

## MCP server and Claude Code plugin

```bash
/plugin marketplace add sebastianfoerste/legal-function-operating-system
/plugin install legal-function-os@legal-function-os

uvx --python 3.15 --from "legal-function-os[mcp]" legal-function-os-mcp
```

Four read-only tools: `triage_requests`, `board_pack`, `dpa_review`, `legal_request_schema`. The `mcp` extra runs on Python 3.10 to 3.15; the plugin pins 3.15. Details: [docs/OVERVIEW.md](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/docs/OVERVIEW.md#mcp-server-and-claude-code-plugin).

## Run from a clone

```bash
git clone https://github.com/sebastianfoerste/legal-function-operating-system
cd legal-function-operating-system
make install && make test && make demo
```

The full gate, `make check`, also runs the supervised agent and needs pinned tools: see [CONTRIBUTING.md](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/CONTRIBUTING.md).

## Links

- [Artifacts in a browser](https://sebastianfoerste.github.io/legal-function-operating-system/): deal room, outcome control tower, approval matrix, intake page, decision cockpit
- [Case study](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/CASE_STUDY.md) · [Industrial RaaS case study](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/RAAS_CASE_STUDY.md)
- [Overview](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/docs/OVERVIEW.md): what is inside, DPA clause review, known limitations · [Modules](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/docs/MODULES.md) · [CLI reference](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/docs/CLI.md)
- [Verification manifest](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/docs/verification-manifest.json) · [Contributing](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/CONTRIBUTING.md)

## License

MIT. See [`LICENSE`](https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/LICENSE).
