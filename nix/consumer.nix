# The consumer-facing tools of scrape-harness, as a function of a consumer's pipeline.toml [consumer]
# table: the env catalogue, env-doctor, leak-gate, public-gate and ship; with cliPackage, the env-loading
# apps (<cli>, preflight, cli-spec); with cliSpecDoc, checks.cli-spec-drift; with claudeMd,
# checks.claude-md-drift. The harness builds its own example consumer's
# tools with it exactly as a consumer flake does (`scrape-harness.lib.consumerTools`), so there is one copy.
{
  lib,
  # repo-kit's flake `lib` (secretExec, cliSpecDrift: the fleet twins' one home). Injected by the harness's
  # flake (lib.consumerTools and its own call), never by the consumer.
  repoKitLib,
  pkgs,
  consumer,
  extraCatalogue ? { }, # the consumer's own variables (e.g. an API key), same shape
  plugin ? "./plugin", # the plugin `ship`'s live smoke loads: the working tree's, or the harness's store path
  shipLocalChecks ? [ ], # shell commands `ship` runs on the HOST before the push (see ship-local-checks)
  public ? false, # true: the repo is (or becomes) public, so `ship` also runs public-gate (see below)
  # The consumer's built CLI package (bin/<cli>; its packages.default). Set: `apps.<cli>`, `apps.preflight`
  # and `apps.cli-spec` exist (see envLoader below). null: no apps, as before.
  cliPackage ? null,
  # The committed `cli spec --format md` render (e.g. ./docs/cli.md). Set, with cliPackage:
  # `checks.cli-spec-drift` fails when the built CLI renders anything else. null: no check.
  cliSpecDoc ? null,
  # A pipeline.toml for that check, only for a CLI that does not embed one (the harness's example does not).
  pipeline ? null,
  # The consumer's CLAUDE.md (e.g. ./CLAUDE.md), with the block `<cli> claude-md --write` fills. Set, with
  # cliPackage: `checks.claude-md-drift` fails when the block differs from the render against `plugin`
  # (pass the harness's packages.plugin store path). null: no check.
  claudeMd ? null,
  # The Keychain item NAME (never a value) each secret env var is read from by `apps.refresh`, e.g.
  # { SITE_API_KEY = "site:api:key"; }. A Nix argument like extraCatalogue, not a pipeline.toml key, so
  # neither pipeline.v1 nor the auto-updating plugin's guard changes. `<NAME>_ITEM` in the environment
  # overrides one.
  secretItems ? { },
}:
let
  knob = n: "${consumer.env_prefix}_${n}";
  # Env catalogue — the single list of every variable. need: required | optional | local.
  # secret = true → tooling reports presence only.
  envCatalogue = {
    ${consumer.data_env} = {
      need = "required";
      note = "Data folder (Google Drive), outside any git repo. The CLI refuses a path inside one.";
    };
    ${consumer.state_env} = {
      need = "optional";
      note = "Local machine state (browser profile, queues, approvals); default $XDG_STATE_HOME/${consumer.state_dirname}. Never a sync folder.";
    };
    ${knob "HOME_COUNTRY"} = {
      need = "optional";
      note = "Egress preflight: crawls start only if Cloudflare's trace reports this country (default CA).";
    };
    ${knob "EGRESS_TRACE_URL"} = {
      need = "optional";
      note = "Egress preflight endpoint (default https://www.cloudflare.com/cdn-cgi/trace; never the target site).";
    };
    ${knob "APPROVAL_SIGNERS"} = {
      need = "required";
      note = "allowed_signers file (outside any repo) of the approval key; approve/verify refuse without it.";
    };
    ${knob "APPROVAL_AGENT"} = {
      need = "optional";
      note = "SSH agent socket that signs approvals (default: Secretive's; Touch ID per signature).";
    };
    ${knob "SHIP_NO_SMOKE"} = {
      need = "optional";
      note = "1 = `nix run .#ship` skips the live Claude Code smoke run (only where claude is absent).";
    };
    ${knob "NO_NOTIFY"} = {
      need = "optional";
      note = "1 = no macOS notification with the plan summary before the Touch ID prompt.";
    };
    ${knob "NO_CLIPBOARD"} = {
      need = "optional";
      note = "1 = do not copy the run card's tail line to the clipboard (pbcopy).";
    };
    ${knob "CHROMIUM"} = {
      need = "optional";
      note = "Chromium executable override (default: the Nix-pinned Playwright Chromium).";
    };
    ${knob "VARIANT"} = {
      need = "optional";
      note = "Page variant: desktop (default) or mobile; `${consumer.cli} ab` compares them.";
    };
    ${knob "NETWORK_APPROVED"} = {
      need = "optional";
      note = "1 = the operator approved this networked run (same as --approve-network).";
    };
    ${knob "FORBIDDEN_LITERALS"} = {
      need = "local";
      note = "File (outside the repo) of literals that must never land here; leak-gate + hook. Twin: PUBLIC_LITERALS (public-gate) is a separate list; add a literal to both.";
    };
    ${knob "PUBLIC_LITERALS"} = {
      need = "local";
      note = "Files (a:b, outside the repo) of every literal a PUBLIC tree must not hold; public-gate. Twin: FORBIDDEN_LITERALS (leak-gate) is a separate list; add a literal to both.";
    };
    ${knob "PUBLIC_ALLOW"} = {
      need = "local";
      note = "File (outside the repo) of exact strings public-gate cuts out before matching (e.g. stored method names). Twin: leak-gate's allowance is git config persona.allow (an ERE).";
    };
  };
  envCatalogueAll = envCatalogue // extraCatalogue;
  envTsv = lib.concatMapStringsSep "\n" (
    n:
    let
      e = envCatalogueAll.${n};
    in
    "${n}\t${e.need}\t${if e.secret or false then "secret" else "plain"}\t${e.note}"
  ) (lib.attrNames envCatalogueAll);

  # `nix run .#<cli> -- ...` from ANY shell, with the files of the .envrc chain loaded: .env, .env.local, then
  # .envrc.local (the harness's and the template's .envrc; .env.development.local is in neither, so not
  # here). Precedence: a name .envrc.local SETS OR CHANGES > an ambient export > .env.local > .env.
  #   - The dotenv files follow nix-dev-toolkit's loader: a name is set only when UNSET, so they are read in
  #     reverse (first mention wins) and an ambient export wins. (direnv's own dotenv_if_exists overrides an
  #     ambient value, measured with direnv 2.38.2; in a direnv shell the two agree, the files being loaded.)
  #   - .envrc.local is the per-operator override (nix-dev-toolkit's envrc template: "highest precedence"),
  #     a SHELL file sourced in a child after the dotenv files (so `export X="$X-..."` sees them, as under
  #     direnv). The child prints its env before and after it; a name whose value it set or changed beats an
  #     ambient export, as under direnv. Any other name comes back only when unset.
  # Trust: the files are loaded only from a checkout whose .envrc direnv ALLOWS (`direnv status`, the same
  # allow list a direnv shell obeys: never allowed, edited since, denied or absent refuse), so a foreign
  # repo's .envrc.local never runs with the operator's environment. A checkout with none of the files needs
  # no allow. A loaded SCRAPE_HARNESS_PIPELINE (unset ambiently) must name a file inside the root. The root
  # is the git toplevel of the cwd, and it must be THIS consumer's checkout (pipeline.toml
  # [consumer].cli). Every refusal is exit 4, the CLI's own config refusal. The cwd and argv are unchanged,
  # PRJ_ROOT is the root (as the shellHook sets it). Nothing here prints a value.
  # ACCEPTED TWIN (operator, 2026-12-28, fleet d3b-28): its first 6 lines (refuse, the git toplevel and
  # the consumer-file check) match nix-apify nix/consumer.nix rootResolver, apart from the file
  # (pipeline.toml vs harness.toml) and the exit code (4 vs 2). Kept in both because a shared repo-kit lib
  # costs a kit release for 6 stable lines. A fix to one goes to the other in the same change.
  envLoader = ''
    refuse() { echo "${consumer.cli} (nix run): $*" >&2; exit 4; }
    root="$(git rev-parse --show-toplevel 2>/dev/null)" \
      || refuse "not inside a git checkout; run it from the ${consumer.cli} checkout"
    got="$(python3 -I -c 'import sys, tomllib; print(tomllib.load(open(sys.argv[1], "rb")).get("consumer", {}).get("cli", ""))' \
      "$root/pipeline.toml" 2>/dev/null || true)"
    [ "$got" = ${lib.escapeShellArg consumer.cli} ] \
      || refuse "not a ${consumer.cli} checkout (its pipeline.toml [consumer].cli differs or is absent)"
    if [ -f "$root/.env" ] || [ -f "$root/.env.local" ] || [ -f "$root/.envrc.local" ]; then
      # direnv's AllowStatus: 0 allowed, 1 not allowed (never, or edited since), 2 denied. foundRC is the
      # NEAREST .envrc upward, so it must be this root's own.
      allowed="$( (cd "$root" && direnv status --json 2>/dev/null) | python3 -I -c '
    import json, os, sys
    rc = (json.load(sys.stdin).get("state") or {}).get("foundRC") or {}
    same = os.path.realpath(rc.get("path") or "/nonexistent") == os.path.realpath(sys.argv[1])
    print(rc.get("allowed") if same else "")' "$root/.envrc" 2>/dev/null || true)"
      [ "$allowed" = 0 ] || refuse "$root/.envrc is not allowed by direnv (never allowed, edited since, denied or absent), so its .env* and .envrc.local are not loaded; review it, then \`direnv allow $root\`"
    fi
    export PRJ_ROOT="$root"
    _load_dotenv() {
      [ -f "$1" ] || return 0
      while IFS= read -r _line || [ -n "$_line" ]; do
        case "$_line" in "" | '#'*) continue ;; esac
        _line="''${_line#export }"
        _key="''${_line%%=*}"
        case "$_key" in "" | *[!A-Za-z0-9_]*) continue ;; esac
        _val="''${_line#*=}"
        case "$_val" in
          \"*\") _val="''${_val#\"}"; _val="''${_val%\"}" ;;
          \'*\') _val="''${_val#\'}"; _val="''${_val%\'}" ;;
        esac
        [ -n "''${!_key:-}" ] || export "$_key=$_val"
      done < "$1"
    }
    # The child prints its environment twice as NAME=VALUE\0 records (`env -0`; non-interactive bash has
    # no compgen), each followed by an EMPTY record: once before .envrc.local, once after. An .envrc.local
    # that `exit`s never prints the second mark. Its own stdout is discarded; never a value shown.
    _ambient_pipeline="''${SCRAPE_HARNESS_PIPELINE:-}"
    declare -A _before=()
    phase=0
    while IFS= read -r -d "" rec; do
      if [ -z "$rec" ]; then phase=$((phase + 1)); continue; fi
      k="''${rec%%=*}"
      case "$k" in "" | *[!A-Za-z0-9_]* | PWD | OLDPWD | SHLVL | _) continue ;; esac
      v="''${rec#*=}"
      if [ "$phase" = 0 ]; then _before[$k]="$v"; continue; fi
      if [ "''${_before[$k]+set}" != set ] || [ "''${_before[$k]}" != "$v" ]; then
        export "$k=$v" # .envrc.local set or changed it: the per-operator override wins
      else
        [ -n "''${!k:-}" ] || export "$k=$v"
      fi
    done < <(
      set +euo pipefail
      _load_dotenv "$root/.env.local"
      _load_dotenv "$root/.env"
      cd "$root" || exit 1
      env -0
      printf '\0'
      if [ -f "$root/.envrc.local" ]; then
        # shellcheck disable=SC1091
        . "$root/.envrc.local" >/dev/null </dev/null
      fi
      env -0
      printf '\0'
    )
    [ "$phase" = 2 ] || refuse "$root/.envrc.local did not finish (it exited); nothing was run"
    # The gate above read $root/pipeline.toml: a loaded file may not point the CLI at one outside $root.
    if [ -z "$_ambient_pipeline" ] && [ -n "''${SCRAPE_HARNESS_PIPELINE:-}" ]; then
      python3 -I -c 'import os, sys; p, r = (os.path.realpath(a) for a in sys.argv[1:]); sys.exit(os.path.commonpath([p, r]) != r)' \
        "$SCRAPE_HARNESS_PIPELINE" "$root" \
        || refuse "SCRAPE_HARNESS_PIPELINE from this checkout's env files names a pipeline.toml outside $root; refusing"
    fi
  '';
  cliApp =
    name: argv:
    pkgs.writeShellApplication {
      inherit name;
      runtimeInputs = [
        pkgs.git
        pkgs.python3
        pkgs.coreutils # env -0
        pkgs.direnv # `direnv status`: is this checkout allowed
      ];
      text = envLoader + ''
        exec ${lib.getExe' cliPackage consumer.cli} ${lib.escapeShellArgs argv} "$@"
      '';
    };
  # `nix run .#refresh [-- <refresh options>]`: the ONE path to an update of the data, so an agent never
  # assembles the sequence by hand. Running the app IS the request to the operator: the plugin's guard asks
  # before it starts (the app passes --approve-network itself, so no flag is visible to the guard).
  #   1. which secret env vars the refresh needs: `preflight refresh --json` (names only, from pipeline.toml and
  #      the site file; a resume needs only its unfinished steps'); each one not already set is read from its
  #      Keychain item by `secret exec NAME=<item>` (secretItems, or $<NAME>_ITEM);
  #   2. `preflight refresh` under the same `secret exec`: any MISSING stops it here (exit 2), before a plan;
  #   3. `refresh --approve-network "$@"`: with no live approval it saves the plan, prints the plan_hash and
  #      exits 10 (the operator signs it: `<cli> approve <plan_hash>`, Touch ID; `approve` stays theirs); with
  #      one it runs the chain. A paid step stops it (exit 3) with its count; the operator confirms by passing
  #      that `--<step>-count N` on the next run. The app never supplies a count itself.
  # Every exit code is the CLI's own; the app only adds one line naming the next step.
  refreshApp = pkgs.writeShellApplication {
    name = "${consumer.cli}-refresh";
    runtimeInputs = [
      pkgs.git
      pkgs.python3
      pkgs.coreutils
      pkgs.direnv
    ];
    text =
      envLoader
      + repoKitLib.secretExec {
        inherit secretItems;
        hint = "lib.consumerTools";
      }
      + ''
        cli=${lib.getExe' cliPackage consumer.cli}
        say() { echo "${consumer.cli} refresh (nix run .#refresh): $*" >&2; }
        # (1) the names; preflight exits 2 when one is unset, which is expected here (secret exec sets it)
        pf="$("$cli" preflight refresh --json)" || [ "$?" = 2 ] || { say "preflight refresh --json failed; nothing was planned"; exit 4; }
        mapfile -t names < <(printf '%s' "$pf" | python3 -I -c '
        import json, sys
        for r in json.load(sys.stdin)["checks"]:
            if r.get("kind") == "secret_env":
                print(r["name"])')
        # each needed name not already set -> its Keychain item via `secret exec` (repo-kit lib.secretExec)
        secret_exec_run "$cli" "''${names[@]}"
        # (2) presence, by name only; (3) the chain
        "''${run[@]}" preflight refresh || { rc=$?; say "preflight refused (exit $rc); nothing was planned"; exit "$rc"; }
        rc=0
        "''${run[@]}" refresh --approve-network "$@" || rc=$?
        case "$rc" in
          10) say "not approved: the OPERATOR signs the plan_hash above with \`${consumer.cli} approve <plan_hash>\` (Touch ID), then runs \`nix run .#refresh\` again" ;;
          3) say "stopped (exit 3). At a paid step: the operator confirms its printed count with \`nix run .#refresh -- --<step>-count N\`; otherwise see the summary above" ;;
        esac
        exit "$rc"
      '';
  };
  appPackages = lib.optionalAttrs (cliPackage != null) {
    refresh = refreshApp;
    ${consumer.cli} = cliApp consumer.cli [ ];
    preflight = cliApp "${consumer.cli}-preflight" [ "preflight" ];
    cli-spec = cliApp "${consumer.cli}-cli-spec" [
      "cli"
      "spec"
    ];
  };
in
rec {
  inherit knob envLoader appPackages;
  envCatalogue = envCatalogueAll;

  # Flake apps for the consumer to merge into its `apps` (empty without cliPackage).
  apps = lib.mapAttrs (n: p: {
    type = "app";
    program = lib.getExe p;
    meta.description =
      if n == "refresh" then
        "`${consumer.cli} refresh`, the one update of the data: preflight, plan (exit 10 until the operator approves), run; secrets by Keychain item name"
      else
        "the ${consumer.cli} CLI${
          lib.optionalString (n != consumer.cli) " (${n})"
        }, with the checkout's .env* and .envrc.local loaded";
  }) appPackages;

  # Flake checks for the consumer to merge into its `checks` (empty unless opted in).
  # cli-spec-drift GOES RED WHEN: the committed cliSpecDoc differs from the built CLI's `cli spec --format
  # md`, or a mutated copy of it passes (the check that proves the check can fail).
  checks =
    lib.optionalAttrs (cliPackage != null && cliSpecDoc != null) {
      cli-spec-drift = repoKitLib.cliSpecDrift {
        inherit pkgs;
        cli = lib.getExe' cliPackage consumer.cli;
        doc = cliSpecDoc;
        regenerate = "${consumer.cli} cli spec --format md > <the doc>";
        setup = ''
          ${lib.optionalString (pipeline != null) "export SCRAPE_HARNESS_PIPELINE=${pipeline}"}
          mkdir -p data state
          export ${consumer.data_env}="$TMPDIR/data" ${consumer.state_env}="$TMPDIR/state"
        '';
      };
    }
    # claude-md-drift GOES RED WHEN: the route block in claudeMd differs from the built CLI's render
    # (repo-only: no site file is read, and none exists here), or a copy with one line changed INSIDE the
    # block does not exit 1 (drift), or the check refuses (exit 4: markers, plugin) instead of comparing.
    // lib.optionalAttrs (cliPackage != null && claudeMd != null) {
      claude-md-drift = pkgs.runCommandLocal "claude-md-drift" { } ''
        ${lib.optionalString (pipeline != null) "export SCRAPE_HARNESS_PIPELINE=${pipeline}"}
        cd "$TMPDIR"; mkdir -p data state
        export HOME="$TMPDIR" ${consumer.data_env}="$TMPDIR/data" ${consumer.state_env}="$TMPDIR/state"
        cli=${lib.getExe' cliPackage consumer.cli}
        md() { "$cli" claude-md --check --plugin ${lib.escapeShellArg plugin} --file "$1"; }
        rc=0; md ${claudeMd} || rc=$?
        [ "$rc" = 0 ] || { echo "claude-md-drift: exit $rc; regenerate the block with \`${consumer.cli} claude-md --write\`" >&2; exit 1; }
        sed '/^<!-- scrape-harness:routes:start -->$/a drift' ${claudeMd} > mutated
        cmp -s ${claudeMd} mutated && { echo "claude-md-drift: the mutation changed nothing" >&2; exit 1; }
        rc=0; md mutated >/dev/null 2>&1 || rc=$?
        [ "$rc" = 1 ] || { echo "claude-md-drift: a drifted block gave exit $rc, not 1" >&2; exit 1; }
        touch "$out"
      '';
    };
  env-doctor = pkgs.writeShellApplication {
    name = "env-doctor";
    text = ''
      missing=0
      printf '%-26s %-9s %-7s %s\n' NAME NEED KIND STATE
      while IFS="$(printf '\t')" read -r name need kind note; do
        if [ -n "''${!name:-}" ]; then state="set"; else state="MISSING"; fi
        [ "$state" = MISSING ] && [ "$need" = required ] && missing=1
        printf '%-26s %-9s %-7s %-8s %s\n' "$name" "$need" "$kind" "$state" "$note"
      done <<'EOF'
      ${envTsv}
      EOF
      exit "$missing"
    '';
  };

  # The consumer's HOST-side checks (the shipLocalChecks argument): what the Nix sandbox cannot see,
  # e.g. a test that reads the DATA root. A Nix argument like extraCatalogue, not a pipeline.toml key, so
  # neither the pipeline schema nor the auto-updating plugin's guard changes. Run with the operator's environment, in order; the first
  # non-zero exit refuses the push (3, like ship's other refusals) and the rest do not run. Absent or
  # empty = a silent no-op, so a consumer that declares none is unchanged.
  ship-local-checks = pkgs.writeShellApplication {
    name = "ship-local-checks";
    runtimeInputs = [ pkgs.bash ];
    text =
      lib.concatMapStrings (c: ''
        echo "== local check: "${lib.escapeShellArg c}
        rc=0; bash -c ${lib.escapeShellArg c} || rc=$?
        if [ "$rc" -ne 0 ]; then
          echo "ship: refused, a local check failed (exit $rc): "${lib.escapeShellArg c} >&2
          exit 3
        fi
      '') shipLocalChecks
      + "true\n";
  };

  # The ONE push path (`nix run .#ship`). A global core.hooksPath
  # replaces repo hooks, so a pre-push hook cannot be relied on; this is run instead of `git push`.
  # Every gate must pass, in this order, or nothing is pushed (exit 3 = refused before any check).
  ship = pkgs.writeShellApplication {
    name = "ship";
    runtimeInputs = [
      pkgs.git
      pkgs.gnugrep
      pkgs.coreutils
      leak-gate
      ship-local-checks
      public-gate
    ];
    text = ''
      refuse() { echo "ship: $*" >&2; exit 3; }
      [ "$(git rev-parse --abbrev-ref HEAD)" = main ] || refuse "not on main"
      [ -z "$(git status --porcelain)" ] || refuse "uncommitted or untracked changes"
      # An EMPTY remote (a new repo) has no main yet: `ls-remote --exit-code` answers 2 for exactly that, and
      # anything else (a network or auth error) is a refusal, never mistaken for "empty".
      heads=0; git ls-remote -q --exit-code --heads origin main >/dev/null || heads=$?
      if [ "$heads" -eq 0 ]; then
        git fetch -q origin main
        git merge-base --is-ancestor origin/main HEAD || refuse "rebase onto origin/main first"
        range="origin/main..HEAD"
      elif [ "$heads" -eq 2 ]; then
        echo "== the remote has no main yet: a first push of every commit on HEAD"
        range="HEAD"
      else
        refuse "cannot read the remote (git ls-remote exit $heads)"
      fi
      [ -n "$(git rev-list "$range")" ] || refuse "nothing to push"
      unsigned="$(git log --format='%h %G?' "$range" | grep -v ' G$' || true)"
      [ -z "$unsigned" ] || refuse "unsigned or unverifiable commits: $unsigned"
      echo "== leak-gate"; leak-gate
      ${lib.optionalString public ''echo "== public-gate"; public-gate''}
      echo "== nix flake check"; nix flake check
      if [ "$(uname -s)" = Darwin ]; then
        # Each leg's result is a GC ROOT (nix's own --out-link, overwritten per ship; the nix-direnv
        # pattern): with --no-link, the daemon's automatic GC (every 1-2 h on a full disk) collected the
        # closures, and the paths no binary cache has (spacy, browsers, Rust builds) were rebuilt, >20 min.
        roots="''${XDG_STATE_HOME:-$HOME/.local/state}/${consumer.state_dirname}/gcroots"
        mkdir -p "$roots"
        # flake check just built it, so --rebuild re-runs pytest instead of serving a cached pass
        echo "== aarch64-darwin tests, rebuilt"; nix build --out-link "$roots/darwin-check" --rebuild .#checks.aarch64-darwin.default
        echo "== aarch64-linux package (pytest in the sandbox)"; nix build --out-link "$roots/linux-package" .#packages.aarch64-linux.default
      fi
      ship-local-checks   # the consumer's host-side checks; exits 3 on the first failure
      [ -d "${plugin}" ] || refuse "no plugin at ${plugin} for the live smoke"
      if [ -d "${plugin}" ]; then
        if command -v claude >/dev/null; then
          echo "== live smoke: Claude Code loads the plugin and the settings with no warning"
          err="$(mktemp)"; trap 'rm -f "$err"' EXIT
          out="$(timeout 120 claude -p "Reply with the single word ok." --plugin-dir "${plugin}" --max-turns 1 2>"$err")" \
            || { cat "$err" >&2; refuse "the live smoke run failed"; }
          if grep -q -i "is not matched\|error" "$err"; then cat "$err" >&2; refuse "Claude Code warned at load"; fi
          [ -n "$out" ] || refuse "the live smoke run printed nothing"
        elif [ "''${${knob "SHIP_NO_SMOKE"}:-}" = 1 ]; then
          echo "== live smoke SKIPPED (${knob "SHIP_NO_SMOKE"}=1)"
        else
          refuse "claude is not on PATH for the live smoke (set ${knob "SHIP_NO_SMOKE"}=1 to skip it knowingly)"
        fi
      fi
      echo "== push"; git push origin HEAD:main
      echo "ship: pushed $(git rev-parse --short HEAD)"
    '';
  };

  # The PUBLIC tree check: what a push would publish (`git archive HEAD`, every tracked file, flake.lock
  # included) plus HEAD's message and author, against ${knob "PUBLIC_LITERALS"}, with NO persona allowance
  # (a public repo names no persona at all). Only the exact strings in ${knob "PUBLIC_ALLOW"} are cut out
  # first. A compressed file refuses (it cannot be inspected). Prints file:line, never the literal.
  # ACCEPTED TWIN (operator, 2026-12-28, fleet d3b-10): leak-gate below does the same job (no forbidden
  # literal reaches the remote) for the unpushed HISTORY plus the tree, from its own list
  # (FORBIDDEN_LITERALS) and allowance (git config persona.allow, an ERE). This gate covers HEAD's tree and
  # message, with an exact-string allowance (PUBLIC_ALLOW). `ship` runs both, and ci-land's leak gates are
  # a third layer. Kept apart because merging the lists breaks every consumer's env. A literal goes in
  # both lists, and a fix to one gate's matching goes to the other in the same change.
  public-gate = pkgs.writeShellApplication {
    name = "public-gate";
    runtimeInputs = [
      pkgs.git
      pkgs.gnutar
      pkgs.gitleaks
      pkgs.perl
      pkgs.coreutils
    ];
    text = ''
      lits="''${${knob "PUBLIC_LITERALS"}:-}"
      [ -n "$lits" ] || { echo "public-gate: ${knob "PUBLIC_LITERALS"} must name readable files (a:b), outside the repo" >&2; exit 2; }
      tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
      IFS=: read -r -a files <<<"$lits"
      for f in "''${files[@]}"; do
        [ -r "$f" ] || { echo "public-gate: a listed literals file is unreadable; failing closed" >&2; exit 2; }
        cat "$f" >> "$tmp/pat"; echo >> "$tmp/pat"
      done
      allow="''${${knob "PUBLIC_ALLOW"}:-}"
      if [ -n "$allow" ] && [ ! -r "$allow" ]; then echo "public-gate: ${knob "PUBLIC_ALLOW"} is unreadable" >&2; exit 2; fi
      mkdir "$tmp/tree"; git archive HEAD | tar -x -C "$tmp/tree"
      git log -1 --format='%an %ae%n%B' HEAD > "$tmp/msg"
      n="$(find "$tmp/tree" -type f | wc -l | tr -d ' ')"
      gitleaks dir --redact --no-banner "$tmp/tree"
      if ! out="$(perl ${./public-gate.pl} "$tmp/pat" "$allow" "$tmp/tree" "$tmp/msg")"; then
        echo "public-gate: FAILED, a forbidden literal (or an uninspectable file) at (file:line; the literal is not printed):" >&2
        printf '%s\n' "$out" >&2
        exit 1
      fi
      echo "public-gate: clean ($n files of HEAD's tree, and its message/author)"
    '';
  };

  leak-gate = pkgs.writeShellApplication {
    name = "leak-gate";
    runtimeInputs = [
      pkgs.git
      pkgs.gitleaks
      pkgs.gnugrep
      pkgs.coreutils
      pkgs.perl
    ];
    text = ''
      # Fails CLOSED: no literal list, no push. The list lives outside the repo on purpose —
      # a list of forbidden strings committed here would itself be the leak.
      # A colon-separated LIST of files (identity strings, site words), each kept once outside the
      # repo. Fails CLOSED: unset, or ANY listed file unreadable, or no pattern at all -> no push.
      lits="''${${knob "FORBIDDEN_LITERALS"}:-}"
      if [ -z "$lits" ]; then
        echo "leak-gate: ${knob "FORBIDDEN_LITERALS"} must name one or more readable files (a:b), outside the repo" >&2
        exit 2
      fi
      if git rev-parse -q --verify origin/main >/dev/null; then range="origin/main..HEAD"; else range="HEAD"; fi
      tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
      pat="$tmp/pat"; : > "$pat"
      IFS=: read -r -a files <<<"$lits"
      for f in "''${files[@]}"; do
        [ -r "$f" ] || { echo "leak-gate: a listed literals file is unreadable; failing closed" >&2; exit 2; }
        grep -v '^[[:space:]]*$' "$f" >> "$pat" || true   # an empty pattern would match everything
      done
      [ -s "$pat" ] || { echo "leak-gate: literal list is empty" >&2; exit 2; }
      gitleaks git --log-opts="$range" --redact --no-banner .
      # The persona-check allowlist, from the SAME source (git config persona.allow, an ERE set in the
      # persona include): its matches are cut out of each line BEFORE the forbidden match, so an allowed
      # form passes while the name, the email or a line mixing both still fails. Unset: no allowance.
      allow="$(git config --get persona.allow || true)"
      strip() { if [ -n "$allow" ]; then ALLOW="$allow" perl -pe 's/$ENV{ALLOW}//gi'; else cat; fi; }
      hits=0
      # Both scans check EVERY stage's exit code (PIPESTATUS), never the pipeline's. Under pipefail a
      # pipeline returns its RIGHTMOST non-zero code, so a git that failed (128) ahead of a final grep that
      # then found nothing (1) read as "no hits": the gate failed OPEN. A stage that did not run now fails
      # CLOSED (exit 2). The final greps never take -q: -q stops at the first match and SIGPIPEs the writer.
      # Tree: git grep 0 = candidates, 1 = none; strip must be 0; the final grep 0 = hit, 1 = none. git grep
      # also exits 1 on a file it cannot read (measured: "error: failed to stat 'f': Permission denied", rc 1),
      # so any stderr from it fails closed too.
      set +e
      git grep -n -I -i -F -f "$pat" -- . ':!flake.lock' 2> "$tmp/grep.err" | strip | grep -i -F -f "$pat" > "$tmp/tree"
      st=("''${PIPESTATUS[@]}")
      set -e
      if [ "''${st[0]}" -gt 1 ] || [ "''${st[1]}" -ne 0 ] || [ "''${st[2]}" -gt 1 ] || [ -s "$tmp/grep.err" ]; then
        echo "leak-gate: the tree scan did not run (exits ''${st[*]}); failing closed" >&2
        cat "$tmp/grep.err" >&2
        exit 2
      fi
      if [ "''${st[2]}" -eq 0 ]; then
        echo "leak-gate: a forbidden literal is in the tree at (file:line; the literal is not printed):" >&2
        cut -d: -f1-2 "$tmp/tree" >&2
        hits=1
      fi
      # History: git log and strip must be 0; grep -c 0 = hit, 1 = none. Only the count is kept.
      set +e
      git log -p --format='%an %ae%n%B' "$range" | strip | grep -c -i -F -f "$pat" > /dev/null
      st=("''${PIPESTATUS[@]}")
      set -e
      if [ "''${st[0]}" -ne 0 ] || [ "''${st[1]}" -ne 0 ] || [ "''${st[2]}" -gt 1 ]; then
        echo "leak-gate: the history scan did not run (exits ''${st[*]}); failing closed" >&2
        exit 2
      fi
      if [ "''${st[2]}" -eq 0 ]; then
        echo "leak-gate: a forbidden literal is in the commits of $range (messages, authors or diffs)" >&2
        hits=1
      fi
      [ "$hits" -eq 0 ] || { echo "leak-gate: FAILED — do not push" >&2; exit 1; }
      echo "leak-gate: clean ($range)"
    '';
  };
}
