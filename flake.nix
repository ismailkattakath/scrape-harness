# scrape-harness — the generic core of a polite, typed scraping pipeline.
#
#   nix develop          → python (+ deps, the editable CLI), Nix-pinned Chromium, ruff, check-jsonschema, gitleaks
#   nix run              → the consumer's CLI (packages.default; named by pipeline.toml [consumer].cli)
#   nix run .#env-doctor → which catalogued env vars are set (NAMES only, never values)
#   nix run .#leak-gate  → gitleaks + forbidden-literal grep over unpushed commits; run before push
#   nix fmt              → treefmt (nixfmt + ruff format)
#   nix flake check      → package build (runs pytest, incl. hook tests), ruff, schema gates,
#                          formatting, toolchain-complete, the generated-file drift checks (files:<path>),
#                          scrape-harness-cases and plugin-lib-parity (the plugin in plugins/)
#   packages.plugin      → plugins/scrape-harness at this rev, as a store path (consumers' tests, claude-md)
#   packages.marketplace → the Claude Code marketplace `scrape-harness` (.claude-plugin + plugins/)
#   nix run .#write-files → regenerate LICENSE, .editorconfig, .devcontainer/devcontainer.json
#
# On the fleet's shared repo shape (github:ismailkattakath/repo-kit, a flake-parts module): the kit owns the
# dev shell (one devPackages list, read by `toolchain-complete` too), treefmt and the generated files; this
# file keeps the harness's own outputs. Its .envrc stays hand-written (repoKit.envrc.enable = false): it
# loads .env, .env.local, then .envrc.local LAST, the chain nix/consumer.nix's apps mirror. The kit's
# generator can render that same chain (repo-kit modules/kit.nix: envrc.dotenvFiles = [ ".env" ".env.local" ],
# envrc.localEnvrc = "last"); the hand-written file is kept only for its commented per-operator examples
# (the data, state and literals exports named from pipeline.toml). The nix-dev-toolkit template's Postgres
# stack is dropped: this project stores append-only JSONL, so a database would be a second copy of the data.
{
  description = "scrape-harness: the generic core of a polite, typed scraping pipeline";

  inputs = {
    # The fleet's repo shape, and its ONE nixpkgs: this repo follows the kit's pin like the other fleet repos.
    repo-kit.url = "github:ismailkattakath/repo-kit";
    nixpkgs.follows = "repo-kit/nixpkgs";
    flake-parts.follows = "repo-kit/flake-parts";
    # Kept for consumers that pass `inputs.treefmt-nix.follows`; the formatter is the kit's.
    treefmt-nix.follows = "repo-kit/treefmt-nix";
    # The fleet's shared plugin code (hooks/shellseg.py), which plugins/scrape-harness carries as a
    # vendored copy: a plugin installs as its own subtree and cannot import a sibling. Unpinned, like
    # skills' and nix-apify's copies of this input: checks.plugin-lib-parity holds the copy
    # byte-identical to the locked rev.
    plugin-lib = {
      url = "github:kattakath/plugin-lib";
      inputs.repo-kit.follows = "repo-kit";
    };
  };

  outputs =
    inputs@{
      self,
      nixpkgs,
      flake-parts,
      repo-kit,
      ...
    }:
    let
      inherit (nixpkgs) lib;

      # The private names this PUBLIC repo must never carry (a private consumer's, an operator session's)
      # are NOT listed here: a list in the tree publishes what it guards. They live in the operator's
      # ci-land literals file, outside every repo; ci-land's leak gates refuse a landing whose added lines
      # or commit messages match one.

      # pyproject.toml is the ONE place the version, the CLI entry point and the plug-in entry points
      # are declared; the editable dev package reads them from it instead of restating them.
      pyproject = lib.importTOML ./pyproject.toml;
      # pipeline.toml [consumer] is the ONE place the CLI name, env names and state folder are
      # declared; the package, the env catalogue and the shell read them from it.
      inherit ((lib.importTOML ./pipeline.toml)) consumer;
      scripts = {
        ${consumer.cli} = pyproject.project.scripts.scrape-harness;
      };
      extraPy = pkgs: ps: import ./nix/python-packages.nix { inherit pkgs ps; };
      pyDepsFor =
        pkgs: ps:
        let
          x = extraPy pkgs ps;
        in
        [ x.crawlee ]
        ++ (with ps; [
          beautifulsoup4
          rich # the run card (Panel + Table) on stderr
          jsonschema
          rfc3339-validator
          rfc3986-validator
          extruct # site-agnostic schema.org microdata / JSON-LD (pins, datePublished)
          playwright # driven by crawlee's PlaywrightCrawler; also resolves the pinned Chromium path
          doit # `<cli> run`: the declared stages as tasks (order, up-to-date checks), from pipeline.toml
          adblock # Brave's adblock-rust: tracker blocking over the pinned EasyList + EasyPrivacy (trackers.py)
        ]);
      # The Nix-pinned Chromium (Chrome for Testing, hash-pinned per system). nixpkgs' own
      # `chromium` does not build on aarch64-darwin; this matches the pinned Playwright's revision.
      browsersFor = pkgs: pkgs.playwright-driver.browsers-chromium;

      # EasyList + EasyPrivacy for tracker blocking (trackers.py), pinned by a commit of easylist/easylist's
      # gh-pages branch plus sha256: the CDN URL (easylist.to) serves whatever is current, so it drifts.
      # Refresh = bump `rev` and both hashes (`nix store prefetch-file <url>`); the test that counts rules
      # the adblock 0.6.0 parser ignores then says whether the new lists still fit the pinned engine.
      filterListsRev = "023c73844f1d6e66a304ea2b6137b99edc3b251c"; # gh-pages, 2026-11-08T16:42:37Z
      filterListsFor =
        pkgs:
        let
          get =
            name: hash:
            pkgs.fetchurl {
              url = "https://raw.githubusercontent.com/easylist/easylist/${filterListsRev}/${name}";
              inherit hash;
            };
        in
        pkgs.linkFarm "easylist-${builtins.substring 0 8 filterListsRev}" [
          {
            name = "easylist.txt";
            path = get "easylist.txt" "sha256-mp40ambAw1sIv0bQ9Dq/4/dNTHkBjsT24Bs4vdrNIdA=";
          }
          {
            name = "easyprivacy.txt";
            path = get "easyprivacy.txt" "sha256-FWIvqK8QKo98016iFkb50HjLwcgaAAXCovn/jzcjQC0=";
          }
        ];

      src = lib.fileset.toSource {
        root = ./.;
        fileset = lib.fileset.unions [
          ./pyproject.toml
          ./pipeline.toml
          ./src
          ./examples
          ./schemas
          ./tests
          ./docs/cli.md # generated by `cli spec --format md`; a test checks it is in sync
          ./.claude
          ./nix/consumer.nix # the ship app's source: a test pins its build legs as GC roots
          # the marketplace and the plugin: a test holds the tree equal to packages.plugin and the settings
          ./.claude-plugin
          ./plugins
        ];
      };

      # The lego's Claude Code marketplace (.claude-plugin + plugins/), as ONE store path a consumer
      # registers as a directory marketplace. Only those two trees: a change elsewhere does not move it.
      # The plugin comes from this same rev (D8), so the harness and its guard cannot skew.
      marketplaceSrc = lib.fileset.toSource {
        root = ./.;
        fileset = lib.fileset.unions [
          ./.claude-plugin
          ./plugins
        ];
      };
      pluginSrc = "${marketplaceSrc}/plugins/scrape-harness";
      # The files plugins/scrape-harness carries from kattakath/plugin-lib, at the same relative path.
      pluginLibVendored = [ "hooks/shellseg.py" ];

      li =
        pkgs:
        pkgs.python3Packages.buildPythonApplication {
          pname = pyproject.project.name;
          inherit (pyproject.project) version;
          pyproject = true;
          inherit src;
          build-system = [ pkgs.python3Packages.hatchling ];
          dependencies = pyDepsFor pkgs pkgs.python3Packages;
          # pytest runs inside the build: the package cannot exist with a red test. Offline by
          # construction on Linux (sandbox). darwin builds run with the sandbox off, so there the autouse
          # `no_network` fixture (tests/conftest.py) fails any test that opens an internet socket.
          # the tests drive the plugin's hooks (plugins/scrape-harness at this rev)
          # tests/test_blocking.py launches the SAME pinned Chromium the wrapper uses, on 127.0.0.1 only
          preCheck = ''
            export SCRAPE_HARNESS_PLUGIN=${self.packages.${pkgs.stdenv.hostPlatform.system}.plugin}
            export PLAYWRIGHT_BROWSERS_PATH=${browsersFor pkgs}
            export SCRAPE_HARNESS_FILTER_LISTS=${filterListsFor pkgs} SCRAPE_HARNESS_FILTER_LISTS_PIN=${filterListsRev}
            # crawlee launches Chromium WITH its own sandbox (chromium_sandbox = not this), as crawls do;
            # the build user cannot initialise it (darwin _nixbld: "sandbox initialization failed", then
            # SEGV), so only the build's tests turn it off. The wrapper and the dev shell never set it.
            export CRAWLEE_DISABLE_BROWSER_SANDBOX=true
            # Chromium's crash reporter keeps its database under HOME; the build's HOME (/homeless-shelter)
            # does not exist, so chrome_crashpad_handler exits ("--database is required") and Chromium
            # aborts at launch (measured on a GitHub ubuntu-24.04-arm runner). A writable HOME fixes it.
            export HOME="$TMPDIR"
          '';
          nativeCheckInputs = [
            pkgs.python3Packages.pytestCheckHook
            pkgs.python3Packages.pytest-xdist # -n auto below: the suite was CI's critical path run serially
            pkgs.git # test_data_dir_inside_a_repo_is_refused runs `git init`
            pkgs.python3Packages.wcwidth # the run-card width test measures with it, not with rich
            pkgs.python3Packages.hypothesis # property tests of the ad selector (tests/test_select_ads.py)
            pkgs.python3Packages.trustme # tests/test_trackers.py's local HTTPS server: a cert made at run time
            pkgs.openssh # ssh-keygen -Y sign/verify: the approval signatures
            pkgs.nodejs # drives plugin/workflows/plan-pipeline.js with mocked agents (tests/test_workflow.py)
          ];
          # one worker per core (4 on the GitHub runners); every test already has its own tmp_path roots
          # (tests/conftest.py isolated_roots), so the suite holds no cross-test state to serialise.
          pytestFlags = [
            "-n"
            "auto"
          ];
          makeWrapperArgs = wrapperArgsFor {
            inherit pkgs consumer;
            rev = self.shortRev or self.dirtyShortRev or "unknown";
          };
          # the generic entry point, installed under the consumer's CLI name
          postInstall = lib.optionalString (consumer.cli != "scrape-harness") ''
            mv "$out/bin/scrape-harness" "$out/bin/${consumer.cli}"
          '';
          meta.mainProgram = consumer.cli;
        };

      devPackagesFor = pkgs: [
        (pkgs.python3.withPackages (
          ps:
          pyDepsFor pkgs ps
          ++ [
            ps.pytest
            ps.pytest-xdist # `pytest -n auto`, as the package build runs it
            ps.wcwidth
            ps.hypothesis
            ps.trustme
            (ps.mkPythonEditablePackage {
              pname = pyproject.project.name;
              inherit (pyproject.project) version;
              inherit scripts;
              entry-points = pyproject.project.entry-points;
              root = "$PRJ_ROOT/src"; # expanded at runtime; set by the shellHook
              dependencies = pyDepsFor pkgs ps;
            })
          ]
        ))
        pkgs.ruff
        pkgs.check-jsonschema
        pkgs.gitleaks
        pkgs.git
        (sshKeyToolsFor pkgs) # ssh-keygen -Y: approval signatures (never `ssh` itself)
        pkgs.nodejs # the plan-pipeline workflow's tests
        pkgs.jq
      ];
      requiredBins = [
        "python3"
        consumer.cli
        "pytest"
        "ruff"
        "check-jsonschema"
        "gitleaks"
      ];

      consumerTools =
        pkgs:
        import ./nix/consumer.nix {
          inherit lib pkgs consumer;
          repoKitLib = repo-kit.lib;
          plugin = "${self.packages.${pkgs.stdenv.hostPlatform.system}.plugin}";
          public = true; # a public repo: ship also runs public-gate
          # apps.examplesite / .preflight / .cli-spec, and checks.cli-spec-drift over docs/cli.md
          # `li pkgs`, not self.packages.default: packages merges appPackages, whose names depend on this
          # argument, so going through self.packages would be an infinite recursion
          cliPackage = li pkgs;
          cliSpecDoc = ./docs/cli.md;
          claudeMd = ./examples/example_site/CLAUDE.md; # checks.claude-md-drift: the example's route block
          pipeline = "${src}/pipeline.toml"; # the example's package embeds none; the TREE copy, so its [plugins] paths resolve
        };

      # ssh-keygen / ssh-agent / ssh-add ONLY (approval signatures and their tests), never `ssh`: Nix's
      # ssh rejects macOS's `UseKeychain` in ~/.ssh/config, so putting it on PATH breaks git over SSH.
      sshKeyToolsFor =
        pkgs:
        pkgs.runCommandLocal "ssh-key-tools" { } ''
          mkdir -p "$out/bin"
          for t in ssh-keygen ssh-agent ssh-add; do ln -s ${pkgs.openssh}/bin/$t "$out/bin/$t"; done
        '';

      # The CLI wrapper's environment, for the harness's own package and a consumer's alike.
      # GOES RED WHEN: the BUILT CLI cannot start against its own pipeline.toml: `<cli> --help` and each
      # `<cli> <command> --help` run from the package, with a hostile PYTHONPATH whose scrape_harness
      # raises on import (so a CLI that is shadowed by an ambient path fails here, not on the operator).
      cliSmokeFor =
        {
          pkgs,
          package,
          consumer,
          commands ? [ ],
          pipeline ? null, # a consumer's package embeds its own; the harness's example CLI does not
        }:
        pkgs.runCommandLocal "cli-smoke" { } ''
          ${lib.optionalString (pipeline != null) "export SCRAPE_HARNESS_PIPELINE=${pipeline}"}
          mkdir -p hostile/scrape_harness data state
          echo 'raise ImportError("an ambient PYTHONPATH shadowed the pinned scrape_harness")' > hostile/scrape_harness/__init__.py
          export HOME="$PWD" PYTHONPATH="$PWD/hostile" ${consumer.data_env}="$PWD/data" ${consumer.state_env}="$PWD/state"
          ${package}/bin/${consumer.cli} --help > /dev/null
          for c in ${lib.escapeShellArgs commands}; do ${package}/bin/${consumer.cli} $c --help > /dev/null; done
          touch "$out"
        '';

      wrapperArgsFor =
        {
          pkgs,
          consumer,
          rev,
          pipeline ? null, # a consumer's pipeline.toml in the store: the installed CLI's default
        }:
        # One makeWrapper argument per list element: nixpkgs' wrapPythonPrograms passes each element as
        # ONE argument (no word splitting), so "--unset PYTHONPATH" as one string dies in makeWrapper.
        [
          # The installed CLI runs ITS pinned harness, never one from an ambient PYTHONPATH: a dev shell
          # exports its own (measured 2026-11-08: a shell on an older lock made `li` load an older harness,
          # whose pipeline.v1 rejected the repo's own [crawl] section).
          "--unset"
          "PYTHONPATH"
          "--unset"
          "PYTHONHOME"
          "--set-default"
          "PLAYWRIGHT_BROWSERS_PATH"
          "${browsersFor pkgs}"
          "--set-default"
          "PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS"
          "true"
          # tracker blocking's pinned lists
          "--set-default"
          "SCRAPE_HARNESS_FILTER_LISTS"
          "${filterListsFor pkgs}"
          "--set-default"
          "SCRAPE_HARNESS_FILTER_LISTS_PIN"
          filterListsRev
          # ssh-keygen for approvals; a system one wins if present
          "--suffix"
          "PATH"
          ":"
          "${sshKeyToolsFor pkgs}/bin"
          # the CLI build's git revision for the run card; a dirty tree says so
          "--set-default"
          "${consumer.env_prefix}_BUILD_REV"
          rev
          # the plugin at this rev (packages.plugin): `<cli> claude-md` routes by it
          "--set-default"
          "SCRAPE_HARNESS_PLUGIN"
          "${self.packages.${pkgs.stdenv.hostPlatform.system}.plugin}"
        ]
        ++ lib.optionals (pipeline != null) [
          "--set-default"
          "SCRAPE_HARNESS_PIPELINE"
          "${pipeline}"
        ];

      # The harness as a Python LIBRARY, for a consumer's dependencies (its CLI is the consumer's).
      pythonFor =
        pkgs: ps:
        ps.buildPythonPackage {
          pname = pyproject.project.name;
          inherit (pyproject.project) version;
          pyproject = true;
          src = lib.fileset.toSource {
            root = ./.;
            fileset = lib.fileset.unions [
              ./pyproject.toml
              ./src
              ./schemas
            ];
          };
          build-system = [ ps.hatchling ];
          dependencies = pyDepsFor pkgs ps;
          doCheck = false; # the harness's own suite runs in packages.default; a consumer runs its own
          pythonImportsCheck = [ "scrape_harness" ];
        };

    in
    flake-parts.lib.mkFlake { inherit inputs; } {
      # systems: the kit's list (repo-kit lib/systems.nix): darwin is the target, aarch64-linux stays
      # eval-clean, x86_64-linux is what hosted CI runners usually are.
      imports = [ repo-kit.flakeModules.default ];

      repoKit = {
        name = "scrape-harness";
        license = {
          spdx = "MIT";
          year = "2026";
          holder = "Ismail Kattakath";
        };
        envrc.enable = false; # the hand-written .envrc chain (see the header)
        # .github/dependabot.yml from the kit's one generator (weekly, one group, 7-day cooldown);
        # the `ci` prefix is the hand-written file's, kept.
        dependabot.githubActions.settings.commit-message.prefix = "ci";
        # checks.no-consumer-names (docs/decisions/SH-0001): the kit's lib.namesGate over this public tree,
        # no adult-domain vocabulary in examples, fixtures or docs, with a planted word proving the grep can
        # fail. privateNames stays null: a pattern in this tree would publish the names. They live in the
        # operator's ci-land literals file, and ci-land's leak gates refuse a landing that adds one.
        namesGate.enable = true;
      };

      perSystem =
        { config, pkgs, ... }:
        {
          repoKit = {
            devPackages = devPackagesFor pkgs;
            inherit requiredBins;
            shellHook = ''
              export PLAYWRIGHT_BROWSERS_PATH=${browsersFor pkgs}
              export PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS=true
              export SCRAPE_HARNESS_FILTER_LISTS=${filterListsFor pkgs}
              export SCRAPE_HARNESS_FILTER_LISTS_PIN=${filterListsRev}
              # the plugin at this rev (packages.plugin): tests and `--plugin-dir` use it
              export SCRAPE_HARNESS_PLUGIN=${self.packages.${pkgs.stdenv.hostPlatform.system}.plugin}
              export PRJ_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
              [ -n "''${${consumer.data_env}:-}" ] || echo "${consumer.cli}: ${consumer.data_env} is unset (the CLI refuses to run)" >&2
            '';
          };
          # nixfmt + ruff format; `nix fmt` and checks.treefmt read the same file.
          treefmt = import ./treefmt.nix;
          # The harness's own outputs, per system (fleet audit NIX-16: no private forAll beside perSystem).
          packages = {
            default = li pkgs;

            inherit (consumerTools pkgs)
              env-doctor
              leak-gate
              public-gate
              ship
              ;
            # The plugin as a store path (plugins/scrape-harness at this rev; hooks run from it): a
            # consumer's tests run its guard against their pipeline.toml.
            plugin = pkgs.runCommandLocal "scrape-harness-plugin" { } ''
              cp -R ${pluginSrc} "$out"
            '';
            # The marketplace `scrape-harness` (.claude-plugin + plugins/scrape-harness). System-independent
            # data, so it exists on every system.
            marketplace = pkgs.runCommandLocal "scrape-harness-marketplace" { } ''
              cp -R ${marketplaceSrc} "$out"
            '';
            # `nix run .#bench`: one OFFLINE benchmark (scrape_harness/bench.py) of the BUILT example CLI on
            # its synthetic fixture site; prints one bench.v1 (peak RSS, bytes/page, results/request, change
            # rate), validated by the CLI. Stdlib orchestrator, so a bare python3 runs it.
            bench = pkgs.writeShellApplication {
              name = "scrape-harness-bench";
              runtimeInputs = [ pkgs.python3 ];
              text = ''
                exec python3 -I ${./src/scrape_harness/bench.py} \
                  --cli ${self.packages.${pkgs.stdenv.hostPlatform.system}.default}/bin/${consumer.cli} \
                  --pipeline ${self}/pipeline.toml --fixtures ${self}/tests/fixtures \
                  --rev ${self.shortRev or self.dirtyShortRev or "unknown"} "$@"
              '';
            };
          }
          # the env-loading app wrappers (<cli>, preflight, cli-spec): packages too, so checks build (and
          # shellcheck) them
          // (consumerTools pkgs).appPackages;

          apps =
            lib.genAttrs [ "env-doctor" "leak-gate" "public-gate" "ship" "bench" ] (n: {
              type = "app";
              program = lib.getExe self.packages.${pkgs.stdenv.hostPlatform.system}.${n};
              meta.description = "scrape-harness ${n}";
            })
            // {
              default = {
                type = "app";
                program = lib.getExe self.packages.${pkgs.stdenv.hostPlatform.system}.default;
                meta.description = "the ${consumer.cli} CLI";
              };
            }
            # `nix run .#examplesite -- ...`, .#preflight, .#cli-spec: the CLI with the checkout's env loaded
            // (consumerTools pkgs).apps;

          checks =
            let
              system = pkgs.stdenv.hostPlatform.system;
            in
            self.packages.${system}
            // (consumerTools pkgs).checks # cli-spec-drift
            // {
              # GOES RED WHEN: a case in the plugin's own suite fails (plugins/scrape-harness/tests/run.sh:
              # hooks/run's no-python3 entry cases, then the guard's unittest cases above its floor of 30).
              # A writable copy, because run.sh marks its stub executable and the Linux sandbox has no
              # /usr/bin/env for the stub's shebang.
              scrape-harness-cases =
                pkgs.runCommandLocal "scrape-harness-cases"
                  {
                    nativeBuildInputs = [
                      pkgs.python3
                      pkgs.bash
                      pkgs.coreutils
                      pkgs.gnugrep
                    ];
                  }
                  ''
                    export HOME="$TMPDIR"
                    cp -R ${pluginSrc} plugin
                    chmod -R u+w plugin
                    patchShebangs plugin/tests >/dev/null
                    PYTHON=python3 bash plugin/tests/run.sh | tee "$out"
                  '';

              # GOES RED WHEN: a file plugins/scrape-harness vendors from kattakath/plugin-lib differs from
              # plugin-lib's file at the locked rev (every drift is listed), or a copy with one byte
              # appended passes. To change one: land it in plugin-lib, `nix flake update plugin-lib`, copy
              # the file, and bump the plugin's patch version.
              plugin-lib-parity =
                let
                  pluginLib = inputs.plugin-lib.packages.${system}.default;
                in
                pkgs.runCommandLocal "plugin-lib-parity" { } ''
                  fail=0
                  ${lib.concatMapStrings (f: ''
                    if ! cmp -s ${pluginSrc}/${f} ${pluginLib}/${f}; then
                      echo "plugin-lib drift: plugins/scrape-harness/${f} differs from plugin-lib's" >&2
                      fail=1
                    fi
                    { cat ${pluginSrc}/${f}; echo '#'; } > mutated
                    if cmp -s mutated ${pluginLib}/${f}; then
                      echo "plugin-lib-parity: a mutated ${f} passed" >&2; exit 1
                    fi
                  '') pluginLibVendored}
                  [ "$fail" = 0 ] || exit 1
                  echo "plugin-lib-parity: ${toString (builtins.length pluginLibVendored)} vendored file(s) equal" | tee "$out"
                '';

              cli-smoke = cliSmokeFor {
                inherit pkgs consumer;
                package = self.packages.${system}.default;
                commands = [
                  "crawl-lists"
                  "fetch-ads"
                  "ab"
                ];
                pipeline = "${self}/pipeline.toml";
              };

              # GOES RED WHEN: a stage the PACKAGED CLI starts as a child process cannot import the harness.
              # `<cli> run` and `<cli> refresh` run each stage as `<python> -m scrape_harness.cli <stage>`; the
              # Nix wrapper adds its site paths inside the console script only, so a child of the bare
              # interpreter did not have them (2026-12-03: a refresh's every step died at import; a --dry-run
              # never starts a step, so nothing caught it). One REAL offline stage (reparse) through the built
              # CLI, with the cli-smoke's hostile PYTHONPATH, so the child must get the PINNED paths.
              child-step =
                let
                  cli = "${self.packages.${system}.default}/bin/${consumer.cli}";
                in
                pkgs.runCommandLocal "child-step" { } ''
                  export SCRAPE_HARNESS_PIPELINE=${self}/pipeline.toml
                  mkdir -p hostile/scrape_harness data state
                  echo 'raise ImportError("an ambient PYTHONPATH shadowed the pinned scrape_harness")' > hostile/scrape_harness/__init__.py
                  export HOME="$PWD" PYTHONPATH="$PWD/hostile" ${consumer.data_env}="$PWD/data" ${consumer.state_env}="$PWD/state"
                  rc=0; ${cli} run -s reparse > out 2>&1 || rc=$?
                  cat out
                  [ "$rc" = 0 ] || { echo "child-step: \`${consumer.cli} run -s reparse\` exited $rc" >&2; exit 1; }
                  grep -q '"reparsed"' out || { echo "child-step: the reparse child printed no result" >&2; exit 1; }
                  if grep -q 'No module named\|shadowed the pinned' out; then echo "child-step: the child imported the wrong harness" >&2; exit 1; fi
                  touch "$out"
                '';

              # GOES RED WHEN: `nix run .#bench` cannot produce a valid bench.v1 offline (it runs here, in the
              # sandbox, with no network), or its counts stop adding up: round 1 GETs 2 list + 3 ad pages, round
              # 2 revisits exactly the one card the bench changed. Its output is kept as the check's result.
              bench =
                pkgs.runCommandLocal "bench"
                  {
                    nativeBuildInputs = [
                      self.packages.${system}.bench
                      pkgs.python3
                    ];
                  }
                  ''
                    export HOME="$TMPDIR"
                    scrape-harness-bench > "$out"
                    python3 -I - "$out" <<'EOF'
                    import json, sys
                    d = json.load(open(sys.argv[1]))
                    r1, r2 = d["rounds"]
                    assert (r1["pages"], r1["requests"], r2["revisit"]) == (5, 7, 1), d["rounds"]
                    # every page GET is sized (a list page's ?page=N included): no round may count 0 bytes
                    assert all(r["bytes"] > 0 and r["bytes"] >= 300 * r["pages"] for r in d["rounds"]), d["rounds"]
                    assert d["change_rate"] == round(r2["revisit"] / r2["sighted"], 4) and d["peak_rss_bytes"] > 0, d
                    EOF
                  '';

              # GOES RED WHEN: the template's record schemas drift from the example consumer's (one source).
              template-schemas = pkgs.runCommandLocal "template-schemas" { } ''
                for s in observation listing; do
                  cmp ${./examples/example_site/schemas}/$s.v1.schema.json ${./templates/default/schemas}/$s.v1.schema.json
                done
                touch "$out"
              '';

              # GOES RED WHEN: the UNFILLED template loads: its FILL-ME values must refuse, naming each hole.
              template-unfilled-refuses =
                pkgs.runCommandLocal "template-unfilled-refuses"
                  { nativeBuildInputs = [ (pkgs.python3.withPackages (ps: [ (pythonFor pkgs ps) ])) ]; }
                  ''
                    export HOME="$TMPDIR" SCRAPE_HARNESS_PIPELINE=${./templates/default/pipeline.toml}
                    if python -m scrape_harness.cli plugins >out 2>err; then echo "the unfilled template loaded" >&2; exit 1; fi
                    # one test per line: `set -e` ignores every command of an && list but the last
                    for want in "still the starter template" "consumer.cli," "consumer.approval_key_fingerprint" "site_hosts[0]"; do
                      grep -qF "$want" err || { echo "the refusal does not name: $want" >&2; cat err >&2; exit 1; }
                    done
                    touch "$out"
                  '';

              # GOES RED WHEN: the template flake names a lib function, a consumerTools argument or a
              # consumerTools output that the harness does not have (e.g. a renamed appPackages). Read from the
              # template's text at eval time. It does not evaluate the outputs: those read the FILLED pipeline.toml
              # (data_env = state_env = "FILL-ME" otherwise), so that needs import-from-derivation (not attempted).
              # A typo inside a merge expression is still caught only by a real consumer's `nix flake check`.
              template-wiring =
                let
                  text = builtins.readFile ./templates/default/flake.nix;
                  foundIn = s: re: lib.unique (map lib.last (builtins.filter builtins.isList (builtins.split re s)));
                  found = foundIn text;
                  words = s: builtins.filter (w: w != "") (lib.splitString " " s);
                  outputs =
                    found "\\(tools pkgs\\)\\.([A-Za-z0-9_-]+)"
                    ++ lib.concatMap words (found "inherit \\(tools pkgs\\) ([^;]+);");
                  libFns = found "[^-A-Za-z]harness\\.([A-Za-z]+)";
                  # the consumerTools call's argument names, its commented-out suggestions (cliSpecDoc) included
                  call = lib.head (
                    lib.splitString "\n        };" (lib.last (lib.splitString "harness.consumerTools {" text))
                  );
                  args = lib.unique (
                    lib.concatMap words (foundIn call "inherit ([^;(]+);") ++ foundIn call "\n *(# )?([A-Za-z]+) = "
                  );
                  tools = consumerTools pkgs;
                  missing =
                    map (n: "consumerTools output ${n}") (builtins.filter (n: !(tools ? ${n})) outputs)
                    ++ map (n: "lib.${n}") (builtins.filter (n: !(self.lib ? ${n})) libFns)
                    ++ map (n: "consumerTools argument ${n}") (
                      builtins.filter (n: !(lib.functionArgs (import ./nix/consumer.nix) ? ${n})) args
                    );
                in
                assert outputs != [ ] && libFns != [ ];
                pkgs.runCommandLocal "template-wiring" { } ''
                  ${lib.concatMapStrings (
                    m:
                    "echo ${lib.escapeShellArg "template-wiring: the template uses ${m}, which the harness lacks"} >&2\n"
                  ) missing}
                  ${if missing == [ ] then "touch $out" else "exit 1"}
                '';

              # GOES RED WHEN: the template, filled with synthetic values, does not build and pass its own tests
              # (pipeline loads, source declared, generated settings current), the way a new consumer would.
              template-instantiated =
                let
                  ps = pkgs.python3Packages;
                  tplProject = (lib.importTOML ./templates/default/pyproject.toml).project;
                  harnessPy = pkgs.python3.withPackages (p: [ (pythonFor pkgs p) ]);
                  filled = pkgs.runCommandLocal "template-filled" { nativeBuildInputs = [ harnessPy ]; } ''
                    cp -r ${./templates/default} "$out"; chmod -R u+w "$out"; cd "$out"
                    sed -i \
                      -e 's/^cli = "FILL-ME"/cli = "tplsite"/' -e 's/^env_prefix = "FILL-ME"/env_prefix = "TPL"/' \
                      -e 's/^data_env = "FILL-ME"/data_env = "TPL_DATA"/' -e 's/^state_env = "FILL-ME"/state_env = "TPL_STATE"/' \
                      -e 's/^state_dirname = "FILL-ME"/state_dirname = "tplsite"/' \
                      -e 's/^default_site = "FILL-ME"/default_site = "template.invalid"/' \
                      -e 's/^default_region = "FILL-ME"/default_region = "region-one"/' \
                      -e 's/^approval_key_fingerprint = "FILL-ME"/approval_key_fingerprint = "SHA256:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"/' \
                      -e 's/^site_hosts = \["FILL-ME"\]/site_hosts = ["template.invalid"]/' \
                      -e 's/^FILL-ME = "site_source.source:Site"/"template.invalid" = "site_source.source:Site"/' pipeline.toml
                    sed -i 's/    site = "FILL-ME"/    site = "template.invalid"/' src/site_source/source.py
                    sed -i 's/^FILL-ME = "scrape_harness.cli:main"/tplsite = "scrape_harness.cli:main"/' pyproject.toml
                    if grep -rnE '"FILL-ME"|^FILL-ME ' pipeline.toml src pyproject.toml; then echo "FILL-ME left after filling" >&2; exit 1; fi
                    HOME="$TMPDIR" SCRAPE_HARNESS_PIPELINE="$out/pipeline.toml" python -m scrape_harness.cli claude-settings --write
                    # the template's CLAUDE.md ships the route markers: --write fills them, --check then agrees
                    for mode in --write --check; do
                      HOME="$TMPDIR" SCRAPE_HARNESS_PIPELINE="$out/pipeline.toml" python -m scrape_harness.cli claude-md "$mode" \
                        --file "$out/CLAUDE.md" --plugin ${self.packages.${system}.plugin}
                    done
                    grep -q 'skill `scrape-harness:' "$out/CLAUDE.md" || { echo "the template's route block is empty" >&2; exit 1; }
                  '';
                in
                ps.buildPythonPackage {
                  # pythonMetadataCheckPhase requires pname to be the project's own name
                  pname = tplProject.name;
                  inherit (tplProject) version;
                  pyproject = true;
                  src = filled;
                  build-system = [ ps.hatchling ];
                  dependencies = [ (pythonFor pkgs ps) ];
                  nativeCheckInputs = [ ps.pytestCheckHook ];
                  preCheck = "export HOME=$TMPDIR";
                };

              # GOES RED WHEN: a failing shipLocalChecks command does not refuse the push (exit 3),
              # a later command still runs after it, a passing list fails, the check is not printed, or an
              # empty list prints anything (other consumers must be unchanged).
              ship-local-checks =
                let
                  tools =
                    cs:
                    (self.lib.consumerTools {
                      inherit pkgs consumer;
                      shipLocalChecks = cs;
                    }).ship-local-checks;
                  pass = tools [
                    "true"
                    "echo marker-ok"
                  ];
                  fail = tools [
                    "true"
                    "exit 7"
                    "touch should-not-run"
                  ];
                  none = tools [ ];
                in
                pkgs.runCommandLocal "ship-local-checks" { } ''
                  cd "$TMPDIR"
                  got="$(${pass}/bin/ship-local-checks)" || { echo "a passing list failed" >&2; exit 1; }
                  grep -qx '== local check: echo marker-ok' <<<"$got" || { echo "not printed: $got" >&2; exit 1; }
                  grep -qx 'marker-ok' <<<"$got" || { echo "the command did not run" >&2; exit 1; }
                  rc=0; ${fail}/bin/ship-local-checks >log 2>err || rc=$?
                  [ "$rc" = 3 ] || { echo "a failing check exited $rc, not 3" >&2; exit 1; }
                  grep -q 'refused, a local check failed (exit 7): exit 7' err || { cat err >&2; exit 1; }
                  [ ! -e should-not-run ] || { echo "a check after the failure still ran" >&2; exit 1; }
                  [ -z "$(${none}/bin/ship-local-checks)" ] || { echo "an empty list printed output" >&2; exit 1; }
                  touch "$out"
                '';

              # GOES RED WHEN: `nix run .#<cli>` (and .#preflight, .#cli-spec) loads the env other than declared:
              # the files of the .envrc chain only (.env, .env.local, .envrc.local; never .env.development.local),
              # a name .envrc.local sets or changes beats an ambient export, a dotenv name is set only when unset,
              # .envrc.local is evaluated after the dotenv files, root = the git toplevel (PRJ_ROOT) with the cwd and
              # argv unchanged; or it loads a checkout whose .envrc direnv does not allow (unallowed, edited since,
              # or absent), runs outside a git checkout of THIS consumer, runs after an .envrc.local that exited,
              # or prints a value. A stub CLI records what it got; synthetic values only.
              consumer-apps =
                let
                  stub = pkgs.writeShellScriptBin consumer.cli ''
                    {
                      for n in SYN_A SYN_B SYN_C SYN_D SYN_E SYN_F SYN_AMB SYN_AMB2; do printf '%s=%s\n' "$n" "''${!n:-}"; done
                      printf 'PWD=%s\nPRJ_ROOT=%s\n' "$PWD" "''${PRJ_ROOT:-}"
                      for a in "$@"; do printf 'ARG=%s\n' "$a"; done
                    } > "$REPORT"
                  '';
                  tools = self.lib.consumerTools {
                    inherit pkgs consumer;
                    cliPackage = stub;
                  };
                  app = n: tools.apps.${n}.program;
                in
                pkgs.runCommandLocal "consumer-apps"
                  {
                    nativeBuildInputs = [
                      pkgs.git
                      pkgs.direnv
                    ];
                  }
                  ''
                    export HOME="$TMPDIR" XDG_DATA_HOME="$TMPDIR/xdg-data" XDG_CONFIG_HOME="$TMPDIR/xdg-config"; cd "$TMPDIR"
                    export REPORT="$TMPDIR/report" SYN_AMB=ambient SYN_AMB2=ambient
                    fail() { echo "consumer-apps: $*" >&2; [ -f "$REPORT" ] && cat "$REPORT" >&2; exit 1; }
                    want() { grep -qxF "$1" "$REPORT" || fail "the CLI did not get: $1"; }
                    git init -q repo; mkdir -p repo/sub/dir
                    printf '[consumer]\ncli = "${consumer.cli}"\n' > repo/pipeline.toml
                    printf 'dotenv_if_exists .env\ndotenv_if_exists .env.local\nsource_env_if_exists .envrc.local\n' > repo/.envrc
                    printf 'SYN_A=from-env\nSYN_B=from-env\nSYN_C=from-env\nSYN_D=from-env\nSYN_F=from-env\nSYN_AMB=from-env\nSYN_AMB2=from-env\n' > repo/.env
                    printf '# a comment\nexport SYN_B="from-env-local"\nSYN_C=from-env-local\nSYN_D=from-env-local\n' > repo/.env.local
                    printf "SYN_C='from-env-dev-local'\nSYN_D=from-env-dev-local\n" > repo/.env.development.local
                    cat > repo/.envrc.local <<'EOF'
                    export SYN_D=from-envrc-local
                    export SYN_AMB=from-envrc-local
                    export SYN_E="$SYN_A-derived"
                    export SYN_F="''${SYN_F:-from-envrc-default}"
                    echo "from-envrc-stdout $SYN_D"
                    false
                    EOF
                    cd repo/sub/dir
                    # trust: only a checkout whose .envrc direnv allows has its files loaded
                    rc=0; ${app consumer.cli} one > out 2> err || rc=$?
                    [ "$rc" = 4 ] && grep -qF "direnv allow" err || fail "an unallowed checkout was loaded (exit $rc): $(cat err)"
                    [ ! -f "$REPORT" ] || fail "the CLI ran in an unallowed checkout"
                    direnv allow "$TMPDIR/repo" 2>/dev/null
                    ${app consumer.cli} one "two words" > out 2> err || fail "the app failed: $(cat err)"
                    for kv in SYN_A=from-env SYN_B=from-env-local SYN_C=from-env-local SYN_D=from-envrc-local \
                      SYN_E=from-env-derived SYN_F=from-env SYN_AMB=from-envrc-local SYN_AMB2=ambient \
                      "PWD=$TMPDIR/repo/sub/dir" "PRJ_ROOT=$TMPDIR/repo" "ARG=one" "ARG=two words"; do want "$kv"; done
                    [ "$(grep -c '^ARG=' "$REPORT")" = 2 ] || fail "argv changed"
                    if grep -q 'from-' out err; then fail "the loader printed a value"; fi
                    rm "$REPORT"; ${app "preflight"} refresh --json >/dev/null 2>&1 || fail "preflight failed"
                    want "ARG=preflight"; want "ARG=refresh"; [ "$(head -n 1 <(grep '^ARG=' "$REPORT"))" = ARG=preflight ] || fail "preflight argv"
                    rm "$REPORT"; ${app "cli-spec"} --format md >/dev/null 2>&1 || fail "cli-spec failed"
                    [ "$(grep '^ARG=' "$REPORT" | tr '\n' ' ')" = "ARG=cli ARG=spec ARG=--format ARG=md " ] || fail "cli-spec argv"
                    # refusals: exit 4 (the CLI's config refusal), and the CLI never runs
                    refused() { # $1 = what the message must say; the rest = the command
                      local msg="$1"; shift; rm -f "$REPORT"; rc=0; "$@" > out 2> err || rc=$?
                      [ "$rc" = 4 ] || fail "expected exit 4, got $rc: $msg"
                      grep -qF "$msg" err || fail "the refusal does not say: $msg ($(cat err))"
                      [ ! -f "$REPORT" ] || fail "the CLI ran after a refusal: $msg"
                      if grep -q 'from-' out err; then fail "a refusal printed a value"; fi
                    }
                    cd "$TMPDIR"; mkdir nogit; cd nogit
                    refused "not inside a git checkout" ${app consumer.cli} --help
                    cd "$TMPDIR"; git init -q other; printf '[consumer]\ncli = "someother"\n' > other/pipeline.toml; cd other
                    refused "not a ${consumer.cli} checkout" ${app consumer.cli} --help
                    cd "$TMPDIR"; git init -q bare; cd bare
                    refused "not a ${consumer.cli} checkout" ${app consumer.cli} --help
                    cd "$TMPDIR/repo"; echo "# edited" >> .envrc
                    refused "direnv allow" ${app consumer.cli} --help
                    mv .envrc envrc.off; refused "direnv allow" ${app consumer.cli} --help; mv envrc.off .envrc
                    direnv allow "$TMPDIR/repo" 2>/dev/null
                    printf 'export SYN_X=from-x\nexit 3\n' > .envrc.local
                    refused ".envrc.local did not finish" ${app consumer.cli} --help
                    # a checkout with nothing to load needs no direnv allow
                    cd "$TMPDIR"; git init -q plain; printf '[consumer]\ncli = "${consumer.cli}"\n' > plain/pipeline.toml; cd plain
                    rm -f "$REPORT"; ${app consumer.cli} --help > out 2> err || fail "a checkout with no env files was refused: $(cat err)"
                    want "ARG=--help"
                    # a loaded file may not point the CLI at another checkout's pipeline.toml (the one the gate read)
                    cd "$TMPDIR/repo"; printf 'export SYN_X=from-x\n' > .envrc.local
                    mkdir -p "$TMPDIR/elsewhere"; printf '[consumer]\ncli = "${consumer.cli}"\n' > "$TMPDIR/elsewhere/pipeline.toml"
                    cp .env env.orig; echo "SCRAPE_HARNESS_PIPELINE=$TMPDIR/elsewhere/pipeline.toml" >> .env
                    refused "SCRAPE_HARNESS_PIPELINE" ${app consumer.cli} --help
                    cp env.orig .env; echo "SCRAPE_HARNESS_PIPELINE=$TMPDIR/repo/sub/../pipeline.toml" >> .env
                    rm -f "$REPORT"; ${app consumer.cli} --help > out 2> err || fail "a pipeline inside the root was refused: $(cat err)"
                    want "ARG=--help"
                    touch "$out"
                  '';

              # GOES RED WHEN: `nix run .#refresh` does anything but: read the needed secret NAMES from
              # `preflight refresh --json`, map each unset one to its Keychain item (secretItems, $<NAME>_ITEM wins)
              # under ONE `secret exec`, run `preflight refresh` then `refresh --approve-network <argv>` under it,
              # and exit with the CLI's own code (10: the operator approves; 3: a paid count to confirm). Or when
              # it supplies a count itself, runs refresh after a preflight refusal, or runs without an item for
              # a needed name. Stub CLI and stub `secret`; synthetic names, never a value.
              consumer-refresh-app =
                let
                  stub = pkgs.writeShellScriptBin consumer.cli ''
                    echo "CALL $* ''${SYN_KEY:+SYN_KEY=set}" >> "$REPORT"
                    case "$1 $2 ''${3:-}" in
                      "preflight refresh --json")
                        printf '{"checks": ['; sep=""
                        for n in $STUB_NEEDS; do printf '%s{"kind": "secret_env", "name": "%s"}' "$sep" "$n"; sep=", "; done
                        printf ', {"kind": "egress", "name": "egress"}]}\n'; exit 2 ;;
                      "preflight refresh ") exit "''${STUB_PREFLIGHT_RC:-0}" ;;
                      refresh*) exit "''${STUB_REFRESH_RC:-0}" ;;
                    esac
                  '';
                  secret = pkgs.writeShellScriptBin "secret" ''
                    [ "$1" = exec ] || exit 9; shift; pairs=()
                    while [ "$1" != -- ]; do pairs+=("$1"); export "''${1%%=*}=synthetic"; shift; done; shift
                    echo "SECRET ''${pairs[*]}" >> "$REPORT"; exec "$@"
                  '';
                  tools = self.lib.consumerTools {
                    inherit pkgs consumer;
                    cliPackage = stub;
                    secretItems.SYN_KEY = "ex:syn:key";
                  };
                in
                pkgs.runCommandLocal "consumer-refresh-app"
                  {
                    nativeBuildInputs = [
                      pkgs.git
                      secret
                    ];
                  }
                  ''
                    export HOME="$TMPDIR" REPORT="$TMPDIR/report"; cd "$TMPDIR"
                    app=${tools.apps.refresh.program}
                    fail() { echo "consumer-refresh-app: $*" >&2; cat "$REPORT" err >&2 2>/dev/null; exit 1; }
                    git init -q repo; printf '[consumer]\ncli = "${consumer.cli}"\n' > repo/pipeline.toml; cd repo
                    go() { rm -f "$REPORT"; rc=0; "$app" "$@" > out 2> err || rc=$?; }
                    # a needed name, mapped by secretItems; no approval yet: the plan, exit 10, the operator's next step
                    STUB_NEEDS="SYN_KEY" STUB_REFRESH_RC=10 go
                    [ "$rc" = 10 ] || fail "exit $rc, not 10"
                    grep -qxF "SECRET SYN_KEY=ex:syn:key" "$REPORT" || fail "no secret exec of the declared item"
                    grep -qxF "CALL preflight refresh SYN_KEY=set" "$REPORT" || fail "preflight did not run under secret exec"
                    grep -qxF "CALL refresh --approve-network SYN_KEY=set" "$REPORT" || fail "refresh did not run under secret exec"
                    grep -qF "approve <plan_hash>" err || fail "exit 10 does not name the operator's approve"
                    # \$<NAME>_ITEM wins; the argv passes through; a paid stop (3) names the confirm form; no count added
                    SYN_KEY_ITEM=ex:other STUB_NEEDS="SYN_KEY" STUB_REFRESH_RC=3 go --geocode-count 7
                    [ "$rc" = 3 ] || fail "exit $rc, not 3"
                    grep -qxF "SECRET SYN_KEY=ex:other" "$REPORT" || fail "SYN_KEY_ITEM did not win"
                    grep -qxF "CALL refresh --approve-network --geocode-count 7 SYN_KEY=set" "$REPORT" || fail "argv changed"
                    grep -qF -- "--<step>-count N" err || fail "exit 3 does not name the confirm form"
                    # already set: no secret exec at all
                    SYN_KEY=ambient STUB_NEEDS="SYN_KEY" go
                    [ "$rc" = 0 ] && ! grep -q '^SECRET' "$REPORT" || fail "a set name went through secret exec (exit $rc)"
                    # a needed name with no item: exit 2 before any preflight or refresh
                    STUB_NEEDS="SYN_OTHER" go
                    [ "$rc" = 2 ] && grep -qF "SYN_OTHER_ITEM" err || fail "an unmapped name was not refused (exit $rc)"
                    ! grep -q '^CALL refresh\|^CALL preflight refresh S\|^CALL preflight refresh $' "$REPORT" || fail "it ran past a missing item"
                    # a preflight refusal stops it before refresh
                    STUB_NEEDS="" STUB_PREFLIGHT_RC=2 go
                    [ "$rc" = 2 ] && ! grep -q '^CALL refresh' "$REPORT" || fail "refresh ran after a preflight refusal (exit $rc)"
                    if grep -q synthetic out err "$REPORT"; then fail "a value was printed"; fi
                    touch "$out"
                  '';

              # GOES RED WHEN: the leak gate's persona.allow handling is wrong: an allowed form must pass, while
              # the forbidden name alone, a line mixing it with an allowed form, and (unset) the allowed form
              # itself must all fail. Or when a scan that cannot run (git grep or git log failing) reads as
              # clean. Synthetic strings in a throwaway repo; the real lists stay outside.
              leak-gate-allow =
                pkgs.runCommandLocal "leak-gate-allow"
                  {
                    nativeBuildInputs = [
                      pkgs.git
                      (consumerTools pkgs).leak-gate
                    ];
                  }
                  ''
                    export HOME="$TMPDIR"; cd "$TMPDIR"
                    printf 'acmeperson\n' > lits; export ${consumer.env_prefix}_FORBIDDEN_LITERALS="$TMPDIR/lits"
                    gate() { # $1 = expected rc (0 pass, 1 refuse); $2 = file content; the repo is fresh each time
                      rm -rf r; git init -q r; cd r
                      git config user.name tester; git config user.email t@example.invalid
                      [ -n "''${ALLOW:-}" ] && git config persona.allow "$ALLOW"
                      printf '%s\n' "$2" > f; git add f; git commit -q -m "synthetic"
                      rc=0; leak-gate >/dev/null 2>&1 || rc=$?
                      cd ..
                      [ "$rc" = "$1" ] || { echo "expected rc $1, got $rc for: $2 (allow=''${ALLOW:-unset})" >&2; exit 1; }
                    }
                    ALLOW='acmeperson/skills|"acmeperson": \{'
                    gate 0 'see acmeperson/skills for the plugin'
                    gate 0 '"acmeperson": {'
                    gate 1 'by Acmeperson'
                    gate 1 'acmeperson/skills and acmeperson.example'
                    ALLOW=""
                    gate 1 'see acmeperson/skills for the plugin'
                    # History only, then a LARGE log behind it: a literal added and removed again (so the tree is
                    # clean) in the newest commits, after an older commit of 300,000 lines. The scan must still
                    # refuse. `grep -q` under pipefail did not: it exits at the first match, the writer dies of
                    # SIGPIPE (141), and the `if` read that as clean.
                    rm -rf r; git init -q r; cd r
                    git config user.name tester; git config user.email t@example.invalid
                    seq 1 300000 > big; git add big; git commit -q -m "synthetic bulk"
                    printf 'by acmeperson\n' > f; git add f; git commit -q -m "synthetic add"
                    git rm -q f; git commit -q -m "synthetic remove"
                    rc=0; leak-gate >/dev/null 2>&1 || rc=$?
                    cd ..
                    [ "$rc" = 1 ] || { echo "expected rc 1 for a history-only literal ahead of a large log, got $rc" >&2; exit 1; }
                    # A scan that cannot run must fail CLOSED (rc 2), never read as clean. Under pipefail a
                    # failed git ahead of a final grep that found nothing returned grep's 1: both cases below
                    # printed "clean" (rc 0) before the PIPESTATUS checks.
                    broken() { # $1 = what broke; the repo r is already broken
                      rc=0; (cd r; leak-gate >/dev/null 2>&1) || rc=$?
                      [ "$rc" = 2 ] || { echo "expected rc 2 when $1, got $rc" >&2; exit 1; }
                    }
                    fresh() { rm -rf r; git init -q r; (cd r; git config user.name tester; git config user.email t@example.invalid
                      printf 'clean\n' > f; git add f; git commit -q -m synthetic); }
                    fresh; chmod 000 r/f; broken "git grep cannot read a tracked file"; chmod 644 r/f
                    fresh; b="$(cd r; git rev-parse HEAD:f)"; rm -f "r/.git/objects/''${b:0:2}/''${b:2}"
                    broken "git log cannot read a blob"
                    touch "$out"
                  '';

              # GOES RED WHEN: public-gate lets a forbidden literal through anywhere a public push would carry it
              # (any file incl. flake.lock, the commit message or author), lets a compressed file through, cuts out
              # more than the exact allowed string, or runs without a literal list. Synthetic strings only.
              public-gate =
                pkgs.runCommandLocal "public-gate"
                  {
                    nativeBuildInputs = [
                      pkgs.git
                      (consumerTools pkgs).public-gate
                    ];
                  }
                  ''
                    export HOME="$TMPDIR"; cd "$TMPDIR"
                    printf 'acmeperson\nacme town\n' > lits; printf 'acme town-hints@6\n' > allow
                    export ${consumer.env_prefix}_PUBLIC_LITERALS="$TMPDIR/lits"
                    gate() { # $1 expected rc; $2 file name; $3 content; $4 commit message
                      rm -rf r; git init -q r; cd r
                      git config user.name tester; git config user.email t@example.invalid
                      printf '%s\n' "$3" > "$2"; git add -A; git commit -q -m "$4"
                      rc=0; public-gate >/dev/null 2>&1 || rc=$?
                      cd ..
                      [ "$rc" = "$1" ] || { echo "expected rc $1, got $rc for $2: $3 / $4" >&2; exit 1; }
                    }
                    gate 0 f 'nothing to see' 'clean'
                    gate 1 f 'by Acmeperson' 'clean'
                    gate 1 flake.lock '"owner": "acmeperson"' 'clean'
                    gate 1 f 'nothing to see' 'thanks acmeperson'
                    gate 1 f.gz 'nothing to see' 'clean'
                    gate 1 f 'method acme town-hints@6' 'clean'
                    export ${consumer.env_prefix}_PUBLIC_ALLOW="$TMPDIR/allow"
                    gate 0 f 'method acme town-hints@6' 'clean'
                    gate 1 f 'acme town-hints@6 near acme town' 'clean'
                    unset ${consumer.env_prefix}_PUBLIC_LITERALS
                    gate 2 f 'nothing to see' 'clean'
                    touch "$out"
                  '';

              # GOES RED WHEN: the consumer-facing lib cannot be called the way a consumer flake calls it
              # (every argument, incl. plugin and extraCatalogue). The harness's own tools pass fewer.
              # GOES RED WHEN: checks.cli-spec-drift cannot pass for a SITE-OVERLAY consumer: the example's tree with
              # `site_overlay = true` and no site file anywhere (the sandbox) must render docs/cli.md unchanged.
              cli-spec-drift-overlay =
                let
                  overlaySrc = pkgs.runCommandLocal "overlay-consumer-src" { } ''
                    cp -r ${src} "$out"; chmod -R u+w "$out"
                    sed -i 's/^\[consumer\]$/[consumer]\nsite_overlay = true/' "$out/pipeline.toml"
                    grep -qx 'site_overlay = true' "$out/pipeline.toml" || { echo "site_overlay was not set" >&2; exit 1; }
                  '';
                in
                (self.lib.consumerTools {
                  inherit pkgs consumer;
                  cliPackage = self.packages.${system}.default;
                  cliSpecDoc = ./docs/cli.md;
                  pipeline = "${overlaySrc}/pipeline.toml";
                }).checks.cli-spec-drift;
              # GOES RED WHEN: a site-overlay consumer's route block needs a site file (none exists in the
              # sandbox) or differs from the plain example's: `claude-md` renders repo-only, like `cli spec`.
              claude-md-drift-overlay =
                let
                  overlaySrc = pkgs.runCommandLocal "overlay-consumer-src-md" { } ''
                    cp -r ${src} "$out"; chmod -R u+w "$out"
                    sed -i 's/^\[consumer\]$/[consumer]\nsite_overlay = true/' "$out/pipeline.toml"
                    grep -qx 'site_overlay = true' "$out/pipeline.toml" || { echo "site_overlay was not set" >&2; exit 1; }
                  '';
                in
                (self.lib.consumerTools {
                  inherit pkgs consumer;
                  plugin = "${self.packages.${system}.plugin}";
                  cliPackage = self.packages.${system}.default;
                  claudeMd = ./examples/example_site/CLAUDE.md;
                  pipeline = "${overlaySrc}/pipeline.toml";
                }).checks.claude-md-drift;
              consumer-lib =
                (self.lib.consumerTools {
                  inherit pkgs consumer;
                  plugin = "${self.packages.${system}.plugin}";
                  shipLocalChecks = [ "true" ];
                  public = true;
                  cliPackage = self.packages.${system}.default;
                  cliSpecDoc = ./docs/cli.md;
                  pipeline = "${src}/pipeline.toml";
                  extraCatalogue.SYNTHETIC_KEY = {
                    need = "optional";
                    secret = true;
                    note = "synthetic";
                  };
                }).ship;

              # GOES RED WHEN: claude_settings.ATTRIBUTION differs from repo-kit's (scripts/repo-shape.py),
              # or a planted mismatch passes (the gate that proves the gate can fail).
              attribution-drift =
                pkgs.runCommandLocal "attribution-drift" { nativeBuildInputs = [ pkgs.python3 ]; }
                  ''
                    py=${./nix/attribution-drift.py}
                    ours=${./src/scrape_harness/claude_settings.py}
                    python3 -I "$py" "$ours" ${repo-kit}/scripts/repo-shape.py
                    sed 's/"pr": ""/"pr": "x"/' "$ours" > planted.py
                    if python3 -I "$py" planted.py ${repo-kit}/scripts/repo-shape.py 2>/dev/null; then
                      echo "attribution-drift: a planted mismatch passed" >&2; exit 1
                    fi
                    touch "$out"
                  '';

              # GOES RED WHEN: ruff finds a lint error anywhere in the Python sources or hooks.
              ruff = pkgs.runCommandLocal "ruff" { nativeBuildInputs = [ pkgs.ruff ]; } ''
                cd ${src} && ruff check --no-cache . && touch "$out"
              '';

              # GOES RED WHEN: a schema is not valid 2020-12, an example stops validating, or an
              # INVALID example starts validating (the gate that proves the gate can fail).
              schemas =
                pkgs.runCommandLocal "schemas"
                  {
                    nativeBuildInputs = [ pkgs.check-jsonschema ];
                  }
                  ''
                    cd ${./schemas}
                    check-jsonschema --check-metaschema ./*.schema.json
                    # every example against its schema, whatever its version (<name>.v<N>.schema.json)
                    schema_of() { n="''${1##*/}"; n="''${n%%.*}"; set -- "$n".v*.schema.json; [ -f "$1" ] || { echo "no schema for $n" >&2; exit 1; }; echo "$1"; }
                    for ex in examples/*.example.json; do
                      check-jsonschema --schemafile "$(schema_of "$ex")" "$ex"
                    done
                    for bad in examples/invalid/*.json; do
                      if check-jsonschema --schemafile "$(schema_of "$bad")" "$bad" >/dev/null 2>&1; then
                        echo "INVALID example passed: $bad" >&2; exit 1
                      fi
                    done
                    # The example consumer's record schemas: same three gates.
                    cd ${./examples/example_site/schemas}
                    check-jsonschema --check-metaschema ./*.schema.json
                    for s in observation listing; do
                      check-jsonschema --schemafile "$s.v1.schema.json" "examples/$s.example.json"
                    done
                    for bad in examples/invalid/*.json; do
                      s="''${bad##*/}"; s="''${s%%.*}"
                      if check-jsonschema --schemafile "$s.v1.schema.json" "$bad" >/dev/null 2>&1; then
                        echo "INVALID example passed: $bad" >&2; exit 1
                      fi
                    done
                    touch "$out"
                  '';
              # toolchain-complete (a binary the dev shell promises does not resolve from devPackages) comes
              # from repo-kit, built from repoKit.devPackages + requiredBins.
            }
            # the name CONTRIBUTING.md and docs/reference/flake-outputs.md use for the formatting gate
            // {
              formatting = config.checks.treefmt;
            };
        };

      flake = {
        # For a CONSUMER flake (e.g. templates/default): the harness as a Python library, its dependency
        # set, the pinned browser, the CLI wrapper's environment, and the consumer tools (env-doctor,
        # leak-gate, ship) built from the consumer's own pipeline.toml [consumer] table.
        lib = {
          cliSmoke = cliSmokeFor;
          pyDeps = pyDepsFor;
          python = pythonFor;
          browsers = browsersFor;
          filterLists = filterListsFor; # the pinned EasyList + EasyPrivacy (a consumer's tests set the env from it)
          wrapperArgs = wrapperArgsFor;
          sshKeyTools = sshKeyToolsFor;
          # args: { pkgs, consumer, extraCatalogue ? { }, plugin ? "./plugin", shipLocalChecks ? [ ], public ? false,
          #   cliPackage ? null, cliSpecDoc ? null, pipeline ? null } (see nix/consumer.nix). Returns packages
          #   (env-doctor, leak-gate, public-gate, ship), `apps` and `checks` attrsets to merge.
          consumerTools =
            args:
            import ./nix/consumer.nix (
              {
                inherit lib;
                repoKitLib = repo-kit.lib;
              }
              // args
            );
        };

        # `nix flake init -t <scrape-harness>#default`: a consumer skeleton (flake via lib, a pipeline.toml whose
        # FILL-ME values refuse to load, a Source stub, its schemas, tests, the shared CI include).
        templates.default = {
          path = ./templates/default;
          description = "a scrape-harness consumer: fill every FILL-ME in pipeline.toml, then `<cli> claude-settings --write`";
        };

      };
    };
}
