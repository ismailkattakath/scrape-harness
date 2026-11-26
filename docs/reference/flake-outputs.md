# Flake outputs

`nix flake show` lists every output; this page says what each kind is for.

| Output | Use |
|---|---|
| `packages.default` / `apps.default` | the example consumer's CLI |
| `packages.plugin` | the Claude Code plugin at the pinned revision |
| `apps.env-doctor`, `apps.leak-gate`, `apps.public-gate`, `apps.ship` | the consumer tools |
| `apps.examplesite`, `apps.preflight`, `apps.cli-spec` | the CLI with the checkout's env files loaded (see below) |
| `lib` | for a consumer flake (`nix eval .#lib --apply builtins.attrNames` lists them); `consumerTools` is below |
| `templates.default` | the consumer skeleton |
| `checks` | every gate, run by `nix flake check`: the package (pytest runs inside it), lint and formatting, the CLI smoke, the schema, template and drift gates |

## Consumer tools

`scrape-harness.lib.consumerTools` is the one generator of a consumer's
tools. It reads the consumer's `pipeline.toml` `[consumer]` table. The
harness builds its own example consumer's tools with it.

| Argument | Gives |
|---|---|
| `pkgs`, `consumer` | `env-doctor`, `leak-gate`, `public-gate`, `ship` |
| `cliPackage` | `apps.<cli>`, `apps.preflight`, `apps.cli-spec` (and `appPackages`) |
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

Systems: `systems` in [`flake.nix`](../../flake.nix); `aarch64-darwin` is the target.
