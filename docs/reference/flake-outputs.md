# Flake outputs

`nix flake show` lists every output; this page says what each kind is for.

| Output | Use |
|---|---|
| `packages.default` / `apps.default` | the example consumer's CLI |
| `packages.plugin` | the Claude Code plugin at the pinned revision |
| `apps.env-doctor`, `apps.leak-gate`, `apps.public-gate`, `apps.ship` | the consumer tools |
| `apps.examplesite`, `apps.preflight`, `apps.cli-spec` | the CLI with the checkout's env files loaded (see below) |
| `apps.bench` | one offline benchmark of the built example CLI on its synthetic fixture site: a `bench.v1` JSON of peak RSS, bytes per page, results per request and change rate (`checks.bench` runs it in the sandbox) |
| `apps.message-gate` | refuses commit messages (on stdin) that name a private consumer or an operator session, with the pattern `checks.no-consumer-names` applies to the tree; `.ci-land/check` runs it over the commits being landed (`checks.message-gate-refuses` plants both kinds) |
| `apps.refresh` | the one update of the data, `<cli> refresh` end to end (see below) |
| `lib` | for a consumer flake (`nix eval .#lib --apply builtins.attrNames` lists them); `consumerTools` is below; `namesGate { pkgs, src, privateNames ? null, planted ? [ ] }` is the public-repo names gate `checks.no-consumer-names` runs (file:line only), over `adultVocab` and an optional private-names pattern |
| `templates.default` | the consumer skeleton |
| `checks` | every gate, run by `nix flake check`: the package (pytest runs inside it), lint and formatting, the CLI smoke, the schema, template and drift gates |

## Consumer tools

`scrape-harness.lib.consumerTools` is the one generator of a consumer's
tools. It reads the consumer's `pipeline.toml` `[consumer]` table. The
harness builds its own example consumer's tools with it.

| Argument | Gives |
|---|---|
| `pkgs`, `consumer` | `env-doctor`, `leak-gate`, `public-gate`, `ship` |
| `cliPackage` | `apps.<cli>`, `apps.preflight`, `apps.cli-spec`, `apps.refresh` (and `appPackages`) |
| `secretItems` | the Keychain item NAME `apps.refresh` reads each secret env var from, e.g. `{ SITE_API_KEY = "site:api:key"; }` |
| `cliSpecDoc` (+ `pipeline`) | `checks.cli-spec-drift` |

A consumer merges `apps`, `appPackages` and `checks` into its own outputs.

`nix run .#<cli> -- refresh --dry-run` runs the CLI from any shell:

- It loads `.env`, `.env.local` and `.envrc.local` from the checkout root,
  the files the `.envrc` loads.
- It loads them only when direnv allows the checkout's `.envrc`. A checkout
  never allowed, edited since, or with no `.envrc` is refused (exit 4). Run
  `direnv allow` once. A checkout with none of the files needs no allow.
- A name that `.envrc.local` sets or changes beats an exported one, as in a
  direnv shell. A dotenv file sets only names still unset.
- `.envrc.local` is plain shell, sourced after the dotenv files. direnv's
  own functions are not there.
- It refuses (exit 4) outside a git checkout of this consumer, and when a
  loaded file points `SCRAPE_HARNESS_PIPELINE` outside the checkout.
- It prints no value.

`nix run .#preflight -- refresh` is `<cli> preflight refresh`.
`nix run .#cli-spec -- --format md` is `<cli> cli spec --format md`.

`nix run .#refresh [-- <refresh options>]` is the whole on-demand update,
so an agent never assembles it by hand:

1. It reads the secret env var names the refresh needs from
   `<cli> preflight refresh --json` (names only; a resume needs only its
   unfinished steps'). Each one not already set is read by
   `secret exec NAME=<item>`: the item is `secretItems.NAME`, or
   `$NAME_ITEM` when set. A needed name with no item refuses (exit 2).
2. It runs `<cli> preflight refresh` under that `secret exec`. A MISSING
   row stops it (exit 2) before any plan.
3. It runs `<cli> refresh --approve-network <options>`. With no live
   approval, that saves the plan, prints the `plan_hash` and exits 10: the
   operator signs it with `<cli> approve <plan_hash>` (Touch ID), then runs
   the app again. A paid step stops it (exit 3) with its count; the
   operator confirms it by passing `--<step>-count N`. The app never
   supplies a count.

The exit code is always the CLI's own. The app passes `--approve-network`
itself, so the scrape-harness plugin's guard asks the operator before
`nix run .#refresh` starts, as it does for any approved networked run.

Systems: `systems` in [`flake.nix`](../../flake.nix); `aarch64-darwin` is the target.
