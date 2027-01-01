# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A site-agnostic harness for careful, approval-gated scraping pipelines. It holds **no site and no
data**: a consumer project supplies a source plug-in, its record schemas and a `pipeline.toml`, and
gets the CLI, the safety checks and the tooling from this flake. This repo's own root `pipeline.toml`
is the **example consumer** (`examples/example_site`, CLI `examplesite`, on the reserved
`example.invalid` domain); the tests, hooks and flake apps all run against it.

## Commands

Nix with flakes is the only prerequisite.

```sh
nix develop                          # python + deps, editable CLI, pinned Chromium, ruff, gitleaks
git add -A                           # flakes ignore untracked files: stage new files before ANY nix command
nix flake check                      # THE test suite: builds the package (pytest runs inside it) + every gate
nix develop -c pytest -q             # faster loop; finish with `nix flake check` anyway
nix develop -c pytest -q tests/test_approvals.py::test_name   # one test
nix fmt                              # treefmt (nixfmt + ruff format); checks.formatting fails on any diff
nix build .#checks.aarch64-darwin.<name>                       # one flake check (e.g. cli-spec-drift)
EXAMPLE_DATA="$(mktemp -d)" nix run . -- --help                # the example CLI; it needs a data root
nix run .#env-doctor                 # which catalogued env vars are set (names only)
```

Generated files, each with a drift check that fails CI when stale:

| File | Regenerate | Check |
|---|---|---|
| `docs/cli.md` | `examplesite cli spec --format md > docs/cli.md` | `cli-spec-drift` |
| `examples/example_site/CLAUDE.md` (route block) | `examplesite claude-md --write --file examples/example_site/CLAUDE.md` | `claude-md-drift` |

## Architecture

- **`pipeline.toml` is the one declaration** (`pipeline.v1`, `schemas/pipeline.v1.schema.json`):
  stages, their I/O, network class, typed data files and the consumer's world-visible names (CLI
  name, env prefix, data/state env vars). The run card, the store's file table, the CLI's env names
  and the Claude Code plugin's Bash hook all derive from it; nothing else lists them.
  `src/scrape_harness/pipeline.py` locates it (`$SCRAPE_HARNESS_PIPELINE`, then `$PRJ_ROOT`, then
  cwd) and merges an optional site overlay.
- **Plug-in seams** (`interfaces.py`): a `Source` (the site) or a `Driver` (fetch backend: impit
  HTTP, Playwright browser, offline fixture) registers under the `scrape_harness.sources` /
  `scrape_harness.drivers` entry-point groups. Every backend is a crawlee crawler behind one interface.
- **Every networked command is gated** (`cli.py` `gate()`, `approvals.py`): `--plan` prints a
  `plan_hash`; the operator signs that exact hash (`approve`); the run refuses (exit 10) without a
  matching, unexpired, unused approval. Approvals live in a hash-chained, signed ledger. Standing
  (panel) and bounded (refresh-chain) approvals are the two other signed kinds.
- **Stops are exit codes, never retries:** challenge page (5), site cooldown (6), politeness (7),
  egress check (8), not approved (10), site unreachable (12), incomplete (13), parse/yield stop or
  breaker trip (14). `crawl.py` defines them; `docs/reference/stages.md` maps them per stage.
- **Store** (`store.py`): append-only typed JSONL under the consumer's data root, which must be
  **outside any git repository** (the CLI refuses one inside).
- **Nix side:** `flake.nix` builds the package and the example consumer; `nix/consumer.nix` is the
  reusable consumer kit (apps, `leak-gate`, `public-gate`, `ship`, env-loading wrappers, the env
  catalogue). `templates/default` is what `nix flake init -t` gives a new consumer; template checks
  instantiate it.
- **The Claude Code plugin** is `plugins/scrape-harness`, listed by `.claude-plugin/marketplace.json`
  (marketplace `scrape-harness`; `packages.marketplace` is the same tree as one store path). The tests
  and `packages.plugin` read it from this rev. `hooks/shellseg.py` is vendored from
  `kattakath/plugin-lib` and never edited here (`checks.plugin-lib-parity`); its own suite is
  `checks.scrape-harness-cases`. Bump the plugin's version with every change to it.

## Rules that bite

- **Tests are offline.** On Linux the Nix sandbox has no network; on darwin the autouse `no_network`
  fixture (`tests/conftest.py`) fails any socket connect. Use `loopback_only` for local servers. Never
  add a test that needs a real site; fixtures are synthetic, never trimmed real pages.
- **No data in the repo**, ever: no crawled pages, records, logs, approvals, real URLs, names or
  coordinates. It is public, history included.
- Commits are signed; update `CHANGELOG.md` under `## [Unreleased]` with the change and the number
  or case behind it.
- Pacing, jitter and adaptive delay are signed into every plan: changing them moves every plan hash,
  so frozen hashes in tests must be re-recorded.
