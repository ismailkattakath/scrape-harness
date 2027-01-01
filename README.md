# scrape-harness

[![ci](https://github.com/ismailkattakath/scrape-harness/actions/workflows/ci.yml/badge.svg)](https://github.com/ismailkattakath/scrape-harness/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/github/license/ismailkattakath/scrape-harness)](LICENSE)
[![Nix flake](https://img.shields.io/badge/Nix-flake-5277C3.svg?logo=nixos&logoColor=white)](flake.nix)

A site-agnostic harness for careful, approval-gated scraping pipelines

## Background

The harness drives; a model or a person only assists. Every networked run is bounded, signed off
by the operator, polite, and stops at the first sign that the site does not want it.

The harness holds no site. A **consumer** project supplies the site-specific parts (a source
plug-in, its record schemas and a `pipeline.toml`) and gets the CLI, the safety checks and the
tooling from this flake. [What it gives a consumer](docs/explanation/what-it-gives.md) lists the pieces.

**No data here.** This repository holds code, schemas and generic configuration only. Crawled
pages, records, logs and approvals live under the consumer's data and state roots, outside any
git tree. `.gitignore` refuses the common data formats as a second line.

## Install

You need [Nix](https://nixos.org/download) with flakes enabled.

```sh
nix develop                     # python + deps, the editable CLI, pinned Chromium, ruff, gitleaks
nix flake check                 # build the package (pytest runs inside it) and every gate
nix run .#env-doctor            # which catalogued env vars are set (names only, never values)
nix fmt                         # treefmt: nixfmt + ruff format
```

## Usage

This repository's own `pipeline.toml` is the **example consumer**
([`examples/example_site`](examples/example_site)): a synthetic site on the reserved
`example.invalid` domain. The harness's tests run against it, so no test ever reaches a real site.

```sh
EXAMPLE_DATA="$(mktemp -d)" nix run . -- --help        # the example consumer's CLI (it needs a data root)
nix flake init -t github:ismailkattakath/scrape-harness  # start your own consumer
```

| Read | For |
|---|---|
| [Start a consumer](docs/tutorials/start-a-consumer.md) | the template, its `FILL-ME` values and the first `nix flake check` |
| [What it gives a consumer](docs/explanation/what-it-gives.md) | approvals, careful crawling, challenge stops, the breaker, the store, the gates |
| [The networked stages](docs/reference/stages.md) | fetch-ads selection, crawl-lists modes, the refresh chain and its exit codes |
| [Flake outputs](docs/reference/flake-outputs.md) | packages, apps, `lib`, `consumerTools` and the env-loading apps |
| [Command reference](docs/cli.md) | every command and flag (generated) |
| [Preflight](docs/preflight.md) · [Incremental sync](docs/sync.md) | the preflight checks; which ad pages get a GET, and why |
| [SH-0001: dual-use posture](docs/decisions/SH-0001-dual-use-posture.md) | what could be misused, the safeguards that ship on by default, and why the code stays public |

[`examples/example_site`](examples/example_site) with the root [`pipeline.toml`](pipeline.toml) is a
complete consumer (`examplesite`) on a synthetic site (`example.invalid`): the harness's own tests,
hooks and flake apps run against it.

### Claude Code plugin

`plugins/scrape-harness` (marketplace `scrape-harness`, `.claude-plugin/`) holds the hooks, agents,
runbooks and monitor for a consumer project: every rule comes from its `pipeline.toml`. It ships with
the harness it guards, so both come from one rev. A consumer's generated `.claude/settings.json`
enables it (`<cli> claude-settings --write`). Without Nix:

```
/plugin marketplace add kattakath/scrape-harness
/plugin install scrape-harness@scrape-harness
```

With Nix, `packages.marketplace` is the same tree as one store path, to register as a directory
marketplace. `checks.scrape-harness-cases` runs the plugin's own suite, and `checks.plugin-lib-parity`
holds its `hooks/shellseg.py` byte-identical to `kattakath/plugin-lib` at the locked rev.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Please read the
[Code of Conduct](https://github.com/ismailkattakath/.github/blob/main/.github/CODE_OF_CONDUCT.md). Report security issues privately, as
[SECURITY.md](SECURITY.md) describes.

## License

[MIT](LICENSE) © 2026 Ismail Kattakath
