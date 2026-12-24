# Contributing

A personal, public-safe prototype. Issues and corrections are welcome, especially on
the rule thresholds (value bands, SLA targets, approval tiers), which are illustrative
defaults.

Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md). Report
security issues privately, as described in [SECURITY.md](SECURITY.md). The issue
forms cover bugs, rule changes and new request types.

## Ground rules

1. **Synthetic data only.** Never add real requests, client data, or personal data.
2. **Deterministic.** Same input, same output. No network or model calls in the rules or board pack.
3. **Legible rules.** Each rule stays a short, readable function with an explained decision.
4. **Human in the loop.** Every approval chain must end with a human tier.
5. **Not legal advice.** Keep the framing as an operations/triage artifact.

## Working on it

```bash
make install         # standard library only
make test            # must pass before any PR
make demo            # regenerate the committed artifacts in examples/
make lint            # Ruff and mypy on the core and its tests; needs the pinned tools (below)
make coverage        # statement coverage of the core with a floor; same pinned tools
make package-check   # build the wheel, install it in a clean environment and run it
make check           # the full gate: tests, regenerated artifacts, manifest, contracts,
                     # site links, the supervised agent's gate, and patch hygiene
```

`make install`, `make test` and `make demo` need nothing beyond Python. `make lint`,
`make coverage` and `make check` need pinned third-party tools, which `make install-dev`
installs into the current environment (use a virtual environment):

```bash
python3 -m venv .venv && . .venv/bin/activate
make install-dev     # requirements-dev.txt (ruff, mypy, coverage) and, for make agent-check,
                     # supervised-agent/requirements.txt and supervised-agent/requirements-dev.txt
make check
```

`make agent-check` (part of `make check`) runs `make -C supervised-agent check`, which
needs Python 3.13 or later and the agent's runtime and dev dependencies. CI runs all of
these: the core tests on Python 3.10 to 3.15, the `mcp` extra, lint and coverage, the
wheel and the agent gate (there with the review-room browser tests required). Record
user-facing changes under "Unreleased" in [CHANGELOG.md](CHANGELOG.md).

## Adding or changing a rule

1. Edit the relevant function in `src/legal_function_os/rules.py` (or aggregation in `board_pack.py`).
2. Add a test in `tests/test_rules.py` covering the new behaviour.
3. If the change alters what `decide()` returns, raise `RULES_VERSION` in the same file and in
   `scripts/build_digest_test_vector.js`, write the test vector again
   ([contracts/README.md](contracts/README.md#digest-test-vector)), record the value the
   failing test in `tests/test_digests.py` names, and put the new share digest of `REQ-1001`
   into the example in [docs/CLI.md](docs/CLI.md#share-approvals). Share approvals given
   under the earlier version stop counting
   ([ADR 0016](docs/adr/0016-digests-and-share-approvals.md)). The status of an entry in the
   shared space, `blocked` or `in_review`, is set in `shared_space.py` and not by `decide()`;
   a change of that rule needs a new `RULES_VERSION` as well.
4. Run `make test` and `make demo`; commit the regenerated `examples/`.

For the industrial robotics deal desk, keep the public facade stable in
`src/legal_function_os/raas_deal_desk.py`. Add domain logic to the relevant RaaS
module, add coverage in `tests/test_raas_deal_desk.py`, and keep every external
action blocked until a named human approval is recorded.

## Releasing

A release is prepared as a pull request, and only the maintainer publishes it.

1. The pull request raises `__version__` in `src/legal_function_os/__init__.py`, gives the
   entries under "Unreleased" in `CHANGELOG.md` the heading `## [<version>] - <date>` with
   its compare links, sets `version` and `date-released` in `CITATION.cff` and the
   placeholder in `.github/ISSUE_TEMPLATE/bug_report.yml`, and adds the release notes as
   `docs/releases/v<version>.md`. `tests/test_release_consistency.py` fails until these
   places agree. "Unreleased" stays as a heading above the new one. The date is the day
   the release is prepared, and it stands in the changelog heading and in `date-released`
   only.
2. An agent or contributor never sets a tag, never publishes a release and never uploads
   a package.
3. After merging, the maintainer publishes a GitHub release with the tag `v<version>` on
   `main`. The first line of the notes file is its title and the rest is its text.
   `release.yml` uploads nothing to PyPI unless the repository variable `PYPI_PUBLISH` is
   `true`, which is one of the conditions of owner decision 9 in the
   [adaptation plan](docs/research/adaptation-plan.md).
