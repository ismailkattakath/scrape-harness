# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
The version is the one in `pyproject.toml`.

## [Unreleased]

Incremental sync, slice 1. The design is in [docs/sync.md](docs/sync.md).

### Changed

- The repo moved from `ismailkattakath` to the `kattakath` org (lego-flakes G1c), and the 11 live
  links follow it: README badges and `nix flake init -t`, the issue templates, CONTRIBUTING,
  SECURITY, the start-a-consumer tutorial and `templates/default/flake.nix`'s input. The two compare links
  below are history and stay. The Code of Conduct links in README and CONTRIBUTING point to
  `kattakath/.github`, the repo this one takes its community-health defaults from. `ci.yml`'s header now describes the repo `main` ruleset's merge queue
  (`QUEUE_ENABLED` true), not a personal account without one.
- `ci.yml` gains `promote-stable` and `lego-dispatch` (`kattakath/.github` v1.6.0, pinned by SHA
  babb91de) after `gate`, on a push to main only (lego-flakes Phase 2 T10 Step 2). `promote-stable`
  moves `stable` to the last green main, creating it on the first run. `lego-dispatch` then sends
  nix-config's lego-bump receiver the input name `scrape-harness`. The `gate`, `gitleaks` and
  `nix-flake-check` pins move from v1.4.1 to v1.6.0; those three files are unchanged between the two tags.
  The settings generator now renders the marketplace at ref `stable`, so a consumer never loads the
  plugin from a red push (`test_consumers_load_the_plugin_from_the_stable_channel`).
- The Claude Code plugin moves in from `kattakath/skills` (lego-flakes Phase 2 T10 Step 1, D8):
  `plugins/scrape-harness` at skills' freeze SHA c03b9ad (1.4.12 there, 1.4.13 here), with its vendored
  `hooks/shellseg.py`. Against the freeze copy, only the version, homepage/repository, the README
  install line, guard.py's update hint (`scrape-harness@scrape-harness`) and its comment naming the
  parity check changed.
  - `.claude-plugin/marketplace.json` (marketplace `scrape-harness`) and `packages.marketplace`.
    `packages.plugin` now reads the plugin from this rev, not from a `kattakath-skills` input, so the
    harness and its guard cannot skew. The `kattakath-skills` input is gone.
  - `checks.scrape-harness-cases` runs the plugin's own suite (3 entry cases, 33 guard cases above a floor of
    30). `checks.plugin-lib-parity` (D12) holds `shellseg.py` byte-identical to the `plugin-lib` input
    (follows repo-kit, locked at aaaf75a), and a copy with one byte appended goes red.
  - The settings generator (`claude_settings.py`) renders marketplace `scrape-harness` (github
    `kattakath/scrape-harness`) and enables `scrape-harness@scrape-harness`. A consumer picks this up
    the next time it runs `claude-settings --write` after bumping the harness. This repo's own
    `.claude/settings.json` is re-rendered.
  - treefmt and ruff skip `plugins/`: the tree moves as-is, and the parser copy must stay byte-equal.
- repo-kit v1.1.0. `nix run .#refresh` reads its Keychain items through repo-kit's `lib.secretExec`, and
  `checks.cli-spec-drift` is repo-kit's `lib.cliSpecDrift`. The local copies are gone, and the messages
  and exit codes are unchanged. `checks.ship-local-checks` no longer pipes into `grep -q`, which
  repo-kit's pipefail lint flags.

### Removed

- `lib.namesGate` and `lib.adultVocab`: their one home is now repo-kit's `lib` (byte-identical
  `adultVocab`). `checks.no-consumer-names` is repo-kit's `repoKit.namesGate.enable`. A consumer reads
  `repo-kit.lib.*` instead. nix-apify, the only fleet consumer, switched in e91abc3.
- `privateNames` in `flake.nix`, `nix run .#message-gate`, `checks.message-gate-refuses` and
  `.ci-land/check`. A private-names pattern in a public tree publishes the names it guards, even as
  split strings. The names now live in the operator's ci-land literals file, outside every repo. ci-land's
  leak gates already refuse a landing whose added lines or commit messages match one, so this is one list,
  not two. `checks.no-consumer-names` keeps its adult-vocabulary half.

- Every reference to a private consumer: README, the tutorial, the flake-outputs reference, Nix
  comments, `pyproject.toml` and two test docstrings. The docs point at the harness's own synthetic
  consumer instead (`examples/example_site` plus the root `pipeline.toml`). `checks.no-consumer-names`
  fails when one of those names reappears anywhere in the tree; a planted violation turns it red.

### Fixed

- `arm-dependabot.yml` and `update-flake-lock.yml` guard their job with repo-kit's fork guard
  (`!github.event.repository.fork`, repo-kit c8cb401) instead of `vars.CI_BOT_CLIENT_ID != ''`. An unset
  variable skipped the job and reported GREEN; it now fails red (canon-review kattakath/.github#8, F51).
- The answered-lazy-images test no longer races. The fixture's IntersectionObserver watched 200 px past
  the viewport, so when the native-lazy placeholders landed first they pushed its 20 images ~4000 px down
  and those never loaded (CI on x86_64-linux, f3c01d0: 20 of 40 answered). Its margin now covers the page.
  Forcing that order locally fails with 200 px and passes with the new margin.
- `nix run .#leak-gate` could miss a literal in the history. `grep -q` stopped at the first match, `git
  log` then died of SIGPIPE, and pipefail read the hit as clean. The scan now counts to EOF and fails
  closed on any other error. `checks.leak-gate-allow` plants a history-only literal ahead of a large log.
- `nix run .#bench` had two bugs:
  - **Round 2 could miss its revisit.** `card_changed` needs a sighting strictly after the last fetch, at
    whole-second resolution, and on a fast machine round 2's crawl could share round 1's fetch second.
    This turned CI red on f64824d with revisit 0. The bench now waits for the next whole second between
    the rounds.
  - **It undercounted bytes.** The run log's `path` drops the query, so list pages (`?page=N`) were
    sized 0. The bench now adds `?page=N` from the event's `page`.
  - **Corrected figure:** 983.25 bytes per page, not 563.75. `checks.bench` now asserts every round's
    page bytes.
- A refresh run keeps the store paths it runs from alive for its whole run.
  - **What happened:** `nix run` roots nothing. On 2026-12-03 a host GC (`nh clean all --keep-since 3d`,
    under launchd) deleted a running refresh's pipeline source, and its 4th step died with "no such
    pipeline file".
  - **The fix:** before its first step, `refresh` registers an indirect GC root for each store path it runs
    from: the pipeline file, the CLI package (whose closure holds the source), the harness and the
    interpreter. It uses `nix-store --add-root <STATE>/refresh/<run_id>.gcroots/<n> --realise <path>`, the
    Nix manual's indirect root.
  - **Lifetime:** the roots are removed when the process ends, whether the run completed, failed, was spent
    or crashed. A resume roots again.
  - **Outside Nix:** a non-Nix install roots nothing.
  - **Verified with the real nix-store:** `nix-store --gc --print-roots` lists the link while the run
    holds it, and not after.
  - **Tests:** `tests/test_gcroots.py` uses a stub nix-store. It checks that every step runs under the root,
    and that the root is released on complete, failed, paid-stop and crash, with a resume re-rooting.
- An ad page is never retried, so a run's ad GETs can never exceed the ads it planned, which is
  what the operator signed. On 2026-12-03 a refresh's fetch-ads step was bounded at 300 ad requests
  and planned 300 ads. Three page loads failed in transit (ERR_TIMED_OUT, ERR_NETWORK_CHANGED ×2),
  crawlee retried each, and 303 GETs were sent. Each GET is a view of a person's ad. A failed ad keeps
  no listing, so the next fetch-ads plans it again under its own bound. `tests/test_ad_bound.py` makes
  one ad time out every time and asserts it is sent once, with `ad_pages` no more than planned.
- A stage started as a child process (`<cli> run`, every `<cli> refresh` step) now imports the harness
  from the PACKAGED CLI. The Nix wrapper adds its site paths inside the console script and unsets
  `PYTHONPATH`, so `sys.executable -m scrape_harness.cli` could not import it. On 2026-12-03 every step
  of an approved refresh died at import, after sending 0 requests. `tasks.cli_argv` hands the child
  this process's `sys.path` as `PYTHONPATH`. `checks.child-step` runs a real offline stage through the
  built CLI with a hostile `PYTHONPATH`; it fails without the fix.

### Added

- `checks.attribution-drift`: `claude_settings.ATTRIBUTION` must equal repo-kit's own value (its
  `scripts/repo-shape.py`), read from both files with `ast`, and a planted mismatch must fail. The copy had
  no check (canon-review, kattakath/.github#8, one source). The cachix-push comment in `ci.yml` no longer
  claims its pins equal nix-config's, which nothing checked.
- The proxy login is checked before anything is approved, and a failure to read it is reported as what it
  is. `<cli> preflight <command>` reads `[crawl.proxy]`'s `user_secret` and `password_secret` offline
  through `secret exec`, one `proxy_login` row per item (ok or missing, with the reason, never a value). A
  missing item exits 2, names that item, and `--plan` and `refresh` refuse the same way before any plan is
  saved. Both items are read together first (one Keychain prompt); only if that fails is each read alone,
  to name the missing one. At run time, an unreadable login is `proxy.ProxyCredentialsError`. It stops with
  exit 8 and its own message ("proxy credentials unreadable: Keychain item '…' could not be read …"), the
  live-log reason `proxy_credentials`, and the card "REFUSED (proxy credentials unreadable)". No trace
  request is sent, none is counted, and it is never retried as a network fault.
- The egress preflight retries ONCE on a cold tunnel. When the first trace request fails to CONNECT
  (refused, reset, timed out, the proxy's CONNECT failed, or the connection dropped mid TLS handshake), it
  waits `egress.RETRY_WAIT_S` (20 s, longer than WireGuard's 15 s handshake give-up) and asks the same proxy
  once more. Any answer refuses at once, as before: another country, an HTTP status, a body it cannot parse,
  or a certificate it cannot verify. The run record carries `egress.retries: 1` and `egress.first_error`,
  `requests.egress_trace` counts both requests, the live log has an `egress_retry` line, and the card's
  Egress row says "ok after 1 retry (cold tunnel)". A second failure is still exit 8.
- One fetch budget across several regions: `fetch-ads --region a --region b` (repeatable). One run, one
  `--max-fetches`: the new lane is split across the regions in proportion to each one's eligible new
  candidates (never opened, fresh, alive at selection time) by largest remainder, ties by region name, and
  then by subcategory inside each region as before. A region with none gets 0. The revisit lane is pooled
  under the one rho cap. The plan, a refresh's bounds and the run doc sign `regions` (sorted) for several and
  `region` for one, so single-region plans are unchanged in shape. A refresh step's region set must equal
  the signed set. The card and `ads.region_alloc` show the new lane's picks per region. `--ads-file` accepts
  an id seen in any selected region. `SyncPolicy.lanes` is `select_ads.v7`: plan and approve again.
- `fetch-ads --region R` (default: the consumer's `default_region`): every selection lane (new, revisit,
  `--select recruit`, `--sample`, a refresh's fetch-ads step) takes only ads whose candidate sighting came
  from a crawl whose run doc records `list.region == R`. A sighting whose crawl has no run doc or no
  `list.region` (older crawls) counts as the default region. Every crawl-lists run now records
  `list.subcategory` and `list.region`. The region is signed into the plan (and a refresh's bounds, checked per
  step), shown on the card, and recorded as `ads.region` with `ads.excluded.other_region`. `--ads-file` refuses
  an id only ever sighted in another region. `--supersede` admits in the old run's region (a run before
  regions: the default) and signs it. `SyncPolicy.lanes` is `select_ads.v6`: approvals signed before
  refuse (exit 10); plan again.
- `fetch-ads --ads-file PATH`: a targeted fetch of exactly the listed ads.
  - **Input:** one ad id per line, with `#` comments, in a file under DATA or STATE. Ids are deduped.
  - **Resolved:** each id goes to its latest sighting in observations. Any id that is not there refuses
    the run with the count, so an arbitrary URL can never be named.
  - **Cap:** `--max-fetches`. Never combined with `--sample`, `--select recruit` or `--refresh-run`.
  - **Signed:** the plan signs `named: {count, digest}`, where the digest is the sha256 of the sorted
    `site<TAB>ad_id` keys. The run doc carries the same values, and the plan and run cards show the count
    and the digest prefix. `as_of` is the latest sighting among the named ads, so a re-plan reproduces the
    signed plan.
  - **Fetched like any run:** robots, pacing, the breaker, the challenge stop and no ad retries all apply.
    The refetch rule's gate, lanes and admissibility postcondition do not: a targeted revisit is the point.
  - **Listings:** each carries `fetch_reason: "manual"`, already in the consumers' `listing.v1` enum.
- `[crawl] max_tasks_per_minute = N` in a consumer's `pipeline.toml`, or its site overlay's
  `[pipeline.crawl]`, sets the consumer's DEFAULT rate.
  - **Scope:** it is the default of `--max-tasks-per-minute` for every networked command (crawl-lists,
    fetch-ads, ab, crawl resume, probe, each refresh step, and so the run-card ETA) and the refresh bounds'
    fallback. An explicit flag still wins.
  - **Signed:** plans sign the rate it resolves to, so an approval made at 7 never covers 12.
  - **Limits:** absent, the default stays 7. The schema refuses N <= 0 or N > 60 (`MAX_RATE`, asserted
    equal), and faster still needs the per-run politeness override.
  - **Plugin:** the plugin's guard allows the key in a site overlay from scrape-harness plugin 1.4.3
    (`kattakath-skills` 8328e97, pinned here).
- Pacing by convention, on by default and signed: `crawl.Pacer` spaces page GETs start to start, for every
  networked command.
  - **Jitter:** each gap is 0.5-1.5x the signed base gap 60/rate, uniform with mean 1, so the long-run rate
    is the signed rate (Scrapy `RANDOMIZE_DOWNLOAD_DELAY`, wget `--random-wait`). `--no-jitter` turns it off.
  - **Adaptive delay:** a gap is at least 5x the last fetch's duration (failed and timed-out fetches
    included), at most 30 s. It only adds (Heritrix `delayFactor` / `maxDelayMs`). Heritrix's 3 s
    `minDelayMs` is NOT adopted: it would cap every run at 20/min, under the 60/min ceiling.
    `--no-adaptive-delay` turns it off.
  - **Floor:** no gap is ever under the ceiling's gap (`MAX_RATE` 60/min, or an override's own rate) or
    robots.txt `Crawl-delay`. A clamp only slows.
  - **Where it waits:** before a request is taken from the queue, outside crawlee's navigation and handler
    timeouts. A stop under way skips the wait. crawlee's own `max_tasks_per_minute` stays underneath as a
    fail-safe at 2x the signed rate (`limiter_rate`).
  - **Signed:** every plan and refresh bounds sign `pacing: {jitter, adaptive}`, and a refresh refuses steps
    that pace differently. The card says "about" for a jittered ETA. `DEFAULT_RATE` 7 and `MAX_RATE` 60,
    concurrency 1 and the challenge stop are unchanged.
  - **Look first:** crawlee 1.11.1 and 1.11.5 have no jitter, no same-domain delay and no AutoThrottle;
    `max_tasks_per_minute` is a fixed sleep. `ThrottlingRequestManager` is rejected: in our spike it did not
    enforce `Crawl-delay` and it swallowed a 429 instead of stopping.
  - **Measured:** on a real 7/min fetch-ads run log, 5x the fetch time exceeded the 8.57 s base for 29 of 303
    GETs, adding 6.9% to the run time.
  - **Re-recorded:** every plan hash moves (the list-walk and refresh frozen hashes are re-recorded), so any
    earlier approval needs a re-plan. The e2e golden moved too: only its run docs and logs (the card's
    `scale.pacing`); every data file is unchanged.
  - **Standing approvals too** (issue #9): `approvals standing` refuses bounds without `pacing`, says it
    before Touch ID, and a scheduled run whose pacing differs is refused (exit 10). A standing approval
    signed before this carries no pacing and stays valid, its pacing unchecked, as a refresh's bounds do.
  - **Spent through the gate:** `crawl-lists` and `fetch-ads` take `--standing PANEL_HASH`, so a scheduled
    run spends one standing use in `gate()` instead of a plan approval. The panel is one exact plan:
    `panel_hash` is the plan_hash `--plan` prints, and a run whose rebuilt plan differs is refused (exit 10).
    A standing use is never refunded, so everything that can refuse comes first: the site's cooldown
    (exit 6), every bound checked offline (exit 10, not even the egress trace sent), then the egress check
    (the trace endpoint only, never the site; exit 8). Only then is the use spent, against the measured
    country. One variant per standing run. A panel suits a plan that rebuilds the same: `--ads-file`, or
    fixed `--pages`; a rule-selected fetch-ads re-selects and so is refused as another plan.
    Rejected: a hash of the panel file (the ads list) as `panel_hash` (noted 2026-12-29, from the code in
    `cli._consume_standing`). It would leave out every other field that shapes the requests (site,
    variant, pages, rate, pacing), so a run could change those and still match. The plan_hash covers them
    all, and it is the hash the operator already sees from `--plan` and signs. Weakest assumption: that a
    plan rebuilt for a later scheduled run hashes the same, with no clock or random field in the plan doc.
    A plan that does not rebuild the same is refused (exit 10), so the failure is closed, never a wrong
    spend.
- `fetch-ads --sample N [--select recruit] --pages LO..HI` (repeatable) draws only ads whose sighting's list
  page lies in the band(s).
  - **Deterministic:** the draw is seeded, and gives exactly N or says and records the `shortfall`.
  - **Signed and shown:** the bands are signed into the plan (`sample.pages`) and named on the run card.
  - **`--stratify none`:** subcategory strata only. `--stratify depth` now REFUSES when no candidate has a
    list page count. A census walk records none, so before this its recruit picks silently fell into one
    `decile: null` stratum.
  - **Policy version:** `SyncPolicy.lanes` is bumped to `select_ads.v5`, because the selection code changed.
    The policy digest moves, so a fetch-ads or refresh approval signed earlier refuses (exit 10): plan
    again. The frozen refresh-plan hashes in `tests/test_refresh_proxy.py` are re-recorded for v5.
- `docs/decisions/SH-0001-dual-use-posture.md`, the first entry in this repository's own decision series.
  It records what could be misused, the safeguards on by default, the no-adult-domain-examples rule, the
  Store Actor that was assessed and killed, and the choice not to rewrite history.
  `checks.no-consumer-names` also fails on a small word-bounded denylist of adult-domain vocabulary; a
  planted word turns it red.
- `nix run .#bench`: one offline benchmark (`scrape_harness/bench.py`, stdlib) of the built example
  CLI on its synthetic fixture site. It runs two crawl-lists + fetch-ads rounds, with one card changed
  between them. The output is a `bench.v1` (new schema): peak RSS, bytes per page, results per request
  and change rate, all read from what the CLI recorded and validated by `<cli> validate bench.v1`.
  `checks.bench` runs it in the sandbox and checks that its counts add up.
- `apps.refresh` from `lib.consumerTools`: `nix run .#refresh [-- <refresh options>]` is the one
  update of the data. It reads the needed secret env names from `<cli> preflight refresh --json`,
  reads each unset one by `secret exec NAME=<item>`, runs `preflight refresh` and then
  `refresh --approve-network`, and exits with the CLI's code. On 10 the operator signs the plan with
  `<cli> approve`. On 3 the operator confirms a paid count with `--<step>-count N`. The Keychain item
  names come from the new `secretItems` argument, or `$<NAME>_ITEM`. `checks.consumer-refresh-app`
  drives it against a stub CLI and a stub `secret`.
- The pinned plugin is scrape-harness 1.4.1 (`kattakath-skills` 34c2341):
  - the guard asks before the refresh app runs, judging each call on its own segment;
  - with `[crawl.refresh]` declared, a standalone `crawl-lists` / `fetch-ads` run is steered to
    `<cli> refresh`;
  - the `runbook-refresh` skill routes "sync" and "update the data";
  - routing evals.

  The example's `CLAUDE.md` route block gains the `runbook-refresh` row.
- The pinned plugin is scrape-harness 1.4.2 (`kattakath-skills` 004367c). `runbook-refresh` starts by
  running the offline `<cli> refresh --dry-run`, and routes "update, refresh or sync the data or the
  listings". Its row in the example's route block is re-rendered. The plugin-eval run measured 3/3 with
  the plugin against 0/3 without, for each routing case.

### Changed

- `[crawl.proxy]` credentials are optional: `user_secret` and `password_secret`, both or neither.
  With neither, the proxy is used auth-less: no `secret exec`, no Keychain prompt, no credentials in
  the proxy URL or the browser's proxy config, and no `proxy_login` preflight rows. Exactly one is a
  config error (the schema's `dependentRequired` on load, `ProxyConfigError` in `proxy.proxy_set`).
- `claude-settings` no longer writes `"env": {"CLAUDE_CODE_ENABLE_TODO_TOOLS": "1"}` into a
  consumer's `.claude/settings.json`. The operator's global Claude Code settings now set it for
  every session, so the per-repo key was a second copy of the same fact. A test asserts the `env`
  key stays absent. Consumers drop the key on their next `claude-settings --write`.
- The flake is on the fleet's shared repo shape, `github:ismailkattakath/repo-kit` (flake-parts).
  flake-parts and treefmt-nix come from the kit. `treefmt-nix` stays an input that follows the
  kit's, so a consumer's `inputs.treefmt-nix.follows` still resolves. nixpkgs stays at this
  repo's pin (d176bec) and the kit follows it, because the kit's pin moves python3 to 3.14, where
  `impit` fails to build. The kit owns the dev shell (one package list, also read by
  `toolchain-complete`), treefmt (`checks.formatting` is an alias of `checks.treefmt`), and the
  generated `LICENSE` (the same text, re-wrapped), `.editorconfig` and
  `.devcontainer/devcontainer.json`. Each generated file has a `files:<path>` drift check, and
  `nix run .#write-files` rewrites them. The hand-written `.envrc` stays, because the consumer
  apps mirror its `.env`, `.env.local`, `.envrc.local`-last chain. `lib`, `templates` and every
  other output are unchanged. CI runs `flake-check` on both `ubuntu-24.04-arm` and
  `ubuntu-24.04`. `CODE_OF_CONDUCT.md` is removed in favour of the owner default
  (`ismailkattakath/.github`).
- The plugin pin moves to kattakath/skills caff9ac (plugin 1.3.0). The run-steward and
  pipeline-engineer answers are now checked as run_report.v1 and diagnosis.v1, SessionStart adds a
  short status line, and the runbook triggers use the operator's words. The example's CLAUDE.md
  route block is regenerated for the new descriptions. If the validator cannot run, a contract
  gate blocks once and then lets the agent stop, so a missing CLI never traps an agent.

### Fixed

- A list walk (`--mode walk|frontier`) writes one observation per ad. A card a
  bump pushed down from an earlier page of the same walk, or one listed twice
  on a page, is counted in `list.repeats_skipped` (run.v1, additive) and not
  written again. Before this, a consumer keyed on `(site, ad_id, crawl_id)`
  failed on the repeat.

### Added

- An approved networked run keeps the Mac awake until it exits (`awake.hold()`: `caffeinate -i -w <pid>`, called by `need_network` and `refresh` once the approval is checked). A refresh on 2026-11-20 took 2 h 40 min for a 1 h plan because idle sleep froze it about 96 min. No-op off macOS; opt out with `<PREFIX>_NO_CAFFEINATE=1`.
- Hook tests for the plugin's agent-contract gates (plugin 1.3.0), against
  the real CLI: the run-steward's and pipeline-engineer's answers pass when
  valid and block when invalid. They skip while the pinned plugin is older.
  A test pins the skew signal the plugin reads: an unknown contract name
  exits 1 with `unknown contract '<name>'`; an invalid object exits 2. The
  steward and gate-list tests now pass against both plugin pins.
- Two tests pin the plugin to the core (each skips before plugin 1.3.0):
  - The plugin's SessionStart status line reads `status.json` at the same
    path as `status.read_path()`, from the state env, `XDG_STATE_HOME` or the
    home default, and names the status.v1 values it reads.
  - The plugin's route-clause test uses the same regex as `claude-md`.
- Two agent-answer contracts, strict (no unknown key):
  - `run_report.v1` is the run-steward's final answer: the run ids, a state
    (running, finished, stopped or refused), the exit code and stop reason,
    counts read from the run record, open incident ids, one `next_action`
    from a closed list, and evidence refs. A ref is `DATA:` or `STATE:` plus
    a relative path, never an absolute one.
  - `diagnosis.v1` is the pipeline-engineer's final answer: symptom, root
    cause, evidence (file, optional line, a quote of at most 200 characters),
    the proposed fix and its files, test names, a confidence, and
    `blocked_on` (null or a closed list). A fix may be null only when blocked.
    An optional `kind` is `diagnosis` (the default) or `change`. A change is
    a request with nothing broken: `symptom` is the request, and `root_cause`
    and `evidence` are optional, so the agent never has to invent them.
  - `<cli> validate run_report.v1 FILE` and `diagnosis.v1` check an answer.
- `<cli> claude-md`: a route table for a consumer's CLAUDE.md, offline.
  - Rows say "when the user says / asks ... use ...". They come from the
    pinned plugin's skills and agents (the "Use when / whenever / before"
    clause of each description) and from each command `pipeline.toml`
    declares (its help, stage and network class).
  - A rule line lists the networked commands that take `--plan`: plan, then
    `approve`, then `--approve-network`.
  - The render is repo-only, like `cli spec`: no site file value enters it.
    Rows are sorted and pipes escaped, so it is byte-identical everywhere.
  - `--write` rewrites only the lines between
    `<!-- scrape-harness:routes:start -->` and
    `<!-- scrape-harness:routes:end -->`. A second `--write` changes nothing.
  - `--check` exits 0 in sync and 1 on drift, with a unified diff.
  - Both refuse (exit 4) and write nothing when the file is absent, or a
    marker is missing, repeated, not on a line of its own, or out of order.
  - The plugin is `$SCRAPE_HARNESS_PLUGIN` (or `--plugin DIR`), with no
    fallback. A description with no "Use ..." clause refuses.
  - `examples/example_site/CLAUDE.md` is the example's block. Regenerate it
    when the plugin pin moves.
- `consumerTools` takes `claudeMd` (e.g. `./CLAUDE.md`), opt-in. With
  `cliPackage`, it adds `checks.claude-md-drift`. The check runs in the
  sandbox against `plugin`, with no site file. It fails on drift, and it
  also fails unless a copy with one line changed inside the block exits 1.
  The example consumer uses it; `checks.claude-md-drift-overlay` runs it
  with `site_overlay = true`.
- The CLI wrapper sets `SCRAPE_HARNESS_PLUGIN` by default to the pinned
  plugin (`packages.plugin`), so `nix run .#<cli> -- claude-md` finds it.
- The template ships a `CLAUDE.md` with the two markers, and a commented
  `claudeMd = ./CLAUDE.md;` in its flake. `checks.template-instantiated`
  fills the block and checks it.
- `<cli> cli spec`: the whole command tree as JSONL, one `cli.v1` row per
  command, positional and option. Consumer plug-in commands are included. A
  command row carries its `pipeline.toml` entry: stage or utility, network
  class, inputs and outputs. Rows are sorted, so two runs are byte-identical.
  `--json` prints one array; `--format md` prints a command reference.
  `--check FILE` exits 0 when FILE matches and 1 with a unified diff when it
  drifts. `<cli> validate cli.v1 FILE` checks the rows.
  A command row lists its argparse aliases (`aliases`, sorted). An alias has
  no row of its own. The schema refuses a command row with argument fields
  (`required`, `default`, `choices`) and an option whose name lacks a `-`.
  A site-overlay consumer's `cli spec` reads its repo `pipeline.toml` only,
  never the site file. It works with no site file (the Nix sandbox), and a
  committed render holds no site value. A flag built from an overlay-only
  value is then absent, such as `refresh --<step>-count` for a paid step
  that only the site file's `[crawl.refresh]` declares.
  `checks.cli-spec-drift-overlay` runs the drift check for the example with
  `site_overlay = true` and no site file.
- `docs/cli.md`: the example consumer's reference, generated by
  `cli spec --format md`. A test fails when it drifts.
- `scrape_harness.cli.network_args(sp)` and `approve_network_arg(sp)`: the
  network flags as a public helper, so a plug-in command reuses them instead
  of declaring its own. The core commands use the same helper; their flags,
  defaults, help and plan hashes are unchanged.
- `<cli> preflight <command ...>`: what a run needs, checked before the
  operator's Touch ID. It reports each secret env var a command needs as
  present or missing, by name only. No value or length is ever printed. It
  also checks the approval signers file, the DATA root, and the site's
  cooldown and breaker latch. `preflight refresh` checks every refresh step.
- `<cli> refresh --proxy-only TEXT` and `--proxy-exclude TEXT` (repeatable):
  which `[crawl.proxy]` url a new refresh plan picks, by the same substring
  test as `probe robots` and `crawl-lists`. Both flags apply together, and
  they are checked with one url configured too. The bounds sign the chosen url as
  before, never the flags, so a plan without them hashes as it did (pinned
  by a literal-hash test). `refresh` refuses, before any plan is saved, when
  the flags leave no url or `--proxy-only` does not match exactly one. A live
  approval of an excluded url is not used. A resume keeps its signed proxy.
  One function, `proxy.allowed`, makes this pick for `refresh`, `probe
  robots --proxy-only` and a crawl plan's `--proxy-exclude`. A crawl plan's
  "leaves no proxy" refusal now repeats the flag per text, as refresh's does.
  `--json` prints one `preflight.v1` object; the default is a short table.
  `--egress` adds the egress check, one request to the trace endpoint. It is
  off by default, so a preflight sends nothing. Exit 0 when all pass, 2 when
  any fails; `missing` names each one. See [docs/preflight.md](docs/preflight.md).
- `secrets_env = ["NAME", ...]` on a stage or utility (pipeline.v1,
  additive): the env var names that command needs. Absent means none.
- `refresh` checks its steps' `secrets_env` first. When one is unset or
  empty, it refuses with exit 2 and names it. Nothing is planned, claimed,
  spent or sent. `refresh --dry-run` prints the same warning and goes on.
  A refresh that declares no `secrets_env` behaves as before. A resume
  checks only the steps it still runs, and so does `preflight refresh`
  while a run is unfinished. A secret that only a finished step needed is
  not asked for again.
- `consumerTools` takes `cliPackage` (the consumer's CLI package). With it,
  the flake gets `apps.<cli>`, `apps.preflight` and `apps.cli-spec`.
  `nix run .#<cli> -- ...` works from any shell, with no `nix develop -c`.
  - The app loads the checkout's `.env`, `.env.local` and `.envrc.local`,
    the files the `.envrc` loads.
  - It loads them only when direnv allows the checkout's `.envrc`
    (`direnv status`). A checkout never allowed, edited since, or with no
    `.envrc` is refused with exit 4. So a foreign repo's `.envrc.local`
    never runs with the operator's environment. A loaded file may not point
    `SCRAPE_HARNESS_PIPELINE` outside the checkout (exit 4).
  - A name that `.envrc.local` sets or changes beats an exported one, as in
    a direnv shell. A dotenv file sets only names still unset.
  - `.envrc.local` is sourced as shell, after the dotenv files.
  - The app refuses with exit 4 outside a git checkout of this consumer
    (its `pipeline.toml` `[consumer].cli`), or when `.envrc.local` exits.
  - It never prints a value. The cwd and the arguments are unchanged.
    `PRJ_ROOT` is the checkout root.
- `consumerTools` takes `cliSpecDoc` (and `pipeline`, for a CLI that embeds
  none). With it, `checks.cli-spec-drift` fails when the committed doc
  differs from `cli spec --format md`. The harness checks its `docs/cli.md`
  this way.
- The template flake passes `cliPackage`, so a new consumer gets the apps.
  It ships an `.envrc` that loads the same files the apps load.
- `checks.template-wiring` fails when the template flake uses a lib
  function, a `consumerTools` argument or a `consumerTools` output that the
  harness lacks, for example a renamed `appPackages`.

- `crawl-lists --snapshot`: each answered list page is saved as gzip under
  `raw/lists/<site>/<crawl_id>/<page>.html.gz`, with a `list_snapshot.v1`
  sidecar (status, final_url, requested_url, fetched_at, parsed, skipped),
  before any parse or stop. A 404/410 list page is saved and recorded
  (`list.status: past_end`), not a challenge stop; a redirected page is saved,
  its cards not kept (`redirected`). A challenge still stops with exit 5. See
  "Evidence runs" in [docs/sync.md](docs/sync.md).
- `crawl-lists --pages 1,2,400`: exactly these pages, in order, no page-count
  discovery. Signed in the plan and in a refresh's list set (only when set, so
  older plans hash as before); bounded by `--max-pages`; refused with
  `--stride`, `--start`, `--seed` or `--page-count`.
- Positive END of a list (ADR-0017 A.1): optional `Source.end_selectors`,
  pure `challenge.end_reason`, and a seam in the crawl that hands a list page
  carrying the site's "no results" marker (on a clean page or a 404/410, never
  on a challenge sign) to the list handler. It is END only with 0 parsed cards
  at the URL asked for: `list.status: end`, `list.end_read_page`,
  `list.end_method`. A sign-in wall or consent gate is never nominated (it
  stays a stop), and optional `Source.end_statuses` (e.g. `(404, 410)`)
  limits END to the site's measured past-end statuses. In a walk, a 0-card
  page with no END stops with exit 14 at once: `zero_yield` on page 1,
  `end_unknown` after it. A sample or named pages read past such a page, as
  before. run.v1 `list.status` gains
  `end`, `end_unknown` and the reserved walk values `short_census`,
  `ceiling_hit`, `anchored`, `clamped`. See "Positive END" in
  [docs/sync.md](docs/sync.md).
- `crawl-lists --mode walk` (ADR-0017 §A, the census walk): pages 1, 2, 3, ...,
  each next page enqueued only after the current one is handled, with no
  page-count discovery. It stops at a positive END (`end_page` exact), a clamp
  (`end_method: clamped`, a repeat served at the URL asked for; a redirected
  page is `end_unknown`, exit 14), or its signed ceiling of `--max-pages` list GETs
  (`ceiling_hit`). `--min-pages N` (signed): an END before N pages is
  `short_census`, exit 14. `mode`, `min_pages` and (for a walk) the policy
  digest are signed only when set,
  and a walk step's bounds count `max_pages` list GETs (no `1 +`). A resume
  continues from the next unread page within what the ceiling leaves.
  run.v1 `list` gains `end_read_page`, `mode`, `stride`, `ceiling`,
  `min_pages`, `pages_read` and `settled`. Stride k is refused (deferred).
- `crawl-lists --mode frontier` (ADR-0017 §A.2, §A.3): the census walk's
  reading, plus an early stop at an anchor confirmed against the latest
  reference crawl (pure `plan.frontier_reference` and `plan.frontier_stop`),
  only when the source declares the optional `Source.order = "bump_desc"`
  (default `unordered`: to a positive END or the ceiling). A candidate is K
  consecutive cards holding consecutive places in the reference's parsed order;
  one more page confirms it (90% reference ids below it, at most 5% inversions).
  `list.status: anchored`, `list.anchor`, `list.ref_crawl_id`, `list.order`,
  `list.k`; a walk at its ceiling (a census too) records `list.gap`, whose
  oldest origin a later ceiling-bound frontier keeps; later anchored frontiers
  carry it on until a census that read to its END is the reference; it is
  shown as GAP. `SyncPolicy` gains
  `frontier_k`, `confirm_share` and `confirm_inversions`; the lanes version is
  `select_ads.v4`. `mode`, `k`, a frontier's `order` and the policy digest
  are signed only when set. A walk records its policy digest
  (`list.policy_digest`); `crawl resume` refuses it under another digest
  (exit 10, 0 GETs), and a refresh walk step whose digest or order differs
  from its signed set is `NotApproved` (exit 10, nothing appended).
  Walks record `list.subcategory` and `list.region`. See "The frontier walk" in
  [docs/sync.md](docs/sync.md).
- `ListPage.skipped` (optional): cards the parser could not read.
- Exit 14 (`crawl.EXIT_PARSE`): a parse or yield stop, terminal, with a
  `parse` incident (and `gone_storm` for a breaker trip).
- Additive, optional contract fields. run.v1 gains `stop{}`, `list{}`,
  `ads{}` and `breaker{}`. event.v1 gains `ad_id` and the kind `parse_failed`.
  approval.v2 bounds gain `policy_digest`, and their list sets gain `mode`,
  `min_pages`, `k`, `order` and `policy_digest`. Old records still validate.
- `liveness.py`: a pure per-ad ledger with four states (alive, tombstoned,
  quarantined, held). `corrections.py`: one reader of run corrections.
- `policy.SyncPolicy`: window, revisit share, stale age, re-admission delay,
  breaker values and the lanes version. Its digest is signed.
- The fresh-sighting gate (`plan.eligible`) and `plan.select_ads`. Revisits
  are hard-capped at ceil(rho * B), and unused new quota never flows to
  revisits. The backlog stays dormant: 0 GETs, nothing deleted.
- `plan.admit` and an independent postcondition, `plan.assert_admissible`.
- The gone-storm and ad-failure breaker (`breaker.py`), with a per-site latch.
  `<cli> breaker status` and `<cli> breaker clear --approve-operator` were
  added.
- Ad parse failures also count across a site's fetch-ads runs
  (`breaker.parse_streak`, signed as `SyncPolicy.parse_streak`). A run that
  parsed no ad and brings the streak since the last parsed ad to
  `breaker_floor` ends with exit 14. run.v1 `ads{}` gains `parse_streak`.
- Refresh postconditions. A crawl-lists step passes only on exit 0, a run doc
  with `list.status` ok, and at least one observation written. Anything else is
  recorded as exit 14 (terminal), and the strict chain never reaches fetch-ads.
- The refresh end summary shows each list step's `list{}` and each fetch-ads
  step's selection. A fetch-ads run that plans nothing prints its `ads{}`.
- Walk steps in a refresh (ADR-0017 §C.4). A `[crawl.refresh]` crawl-lists
  step may carry `--mode walk|frontier`, `--min-pages` and `--max-pages`; the
  bounds sign them. Its postcondition is per mode (`refresh.PASS_STATUS`): a
  census passes only on `end` (a clamp included); a frontier on `anchored`,
  `end` or `ceiling_hit` (with its GAP); a step with no mode as before. The
  run doc's `list.mode` must be the step's declared mode. Anything else is
  exit 14, and fetch-ads never runs. The refresh run card has a line per walk
  step (mode, ceiling, what it passes on, a frontier's reference and open
  GAP), and the end summary shows a walk's mode, pages read, `end_page`,
  anchor and GAP. See "Refresh postconditions" in [docs/sync.md](docs/sync.md).
- A walk step enters a refresh only when its source declares `end_selectors`
  (ADR-0017 Migration step 5), and a census step only with `--min-pages`:
  `refresh` refuses it at plan time, exit 2, before any plan is saved.

### Changed (breaking for consumers)

- A list handler error, a missing page count (before: exit 4) and a list read
  that yields no observation now end with exit 14.
- A good crawl (`liveness.good_crawl`, and a refresh's list postcondition) is
  now a completed run with `list.status` `ok`, `end`, `ceiling_hit` or
  `anchored`; a refresh walk step that positively ENDED on page 1 (an empty
  subcategory) passes with 0 observations (a step with no mode still needs
  rows). `SyncPolicy.lanes` is
  `select_ads.v3`, so the policy digest changes.
- A list page that fails after its retries, or that robots.txt blocks, now ends
  the crawl with exit 13, not `completed`.
- An ad page that fails to parse records one `parse_failed` event, and the ad
  is held. It is never retried.
- fetch-ads plans only from the gate. Its plan signs `as_of` (the plan time)
  and `policy_digest`, so plan hashes now depend on the plan time.
- `crawl resume` of a fetch-ads run now makes a new, filtered, superseding run.
  It is refused only when a successor took over the pending scope; a
  `--supersede --failed` successor no longer blocks it.
- A write the data folder refuses after an ad page answered (exit 4) leaves
  that ad done in the queue, so no resume GETs it again. A refused gone event
  is guarded the same way and still counts toward the breaker.
- A crawl's sightings count only when the crawl is `completed` with
  `list.status` ok. Rows kept before a stop (`parse_drift`, `failed`,
  `blocked`, any stopped run) no longer buy ad GETs.
- The postcondition joins a gone to its ad by the ledger's own rule
  (`adkey`). A legacy url-only gone whose url names two ads no longer
  refuses the whole plan.
- `cli.fetch_plan` was removed. Use `cli.fetch_pool` and the selection.
- Gone events carry `ad_id`. A consumer's golden digests need re-recording
  when it bumps its harness pin.
- `SyncPolicy`'s digest now also covers the selection rules' constants, and
  `lanes` is `select_ads.v2`, pinned by a test to a fingerprint of the rule
  code. Plans and refresh approvals signed under the old digest no longer
  match (exit 10): plan them again.
- A fetch-ads run that plans nothing prints `{"planned": 0, "ads": {...}}`,
  not `{"planned": 0}`. A consumer that matches the old line exactly must
  change.

## [0.1.0] - 2026-11-13

### Added

- Initial public release: the site-agnostic harness for careful,
  approval-gated scraping pipelines. The `pipeline.v1` contract, signed
  single-use approvals with a hash-chained ledger, the egress preflight,
  politeness ceiling and stop-on-challenge crawling, run cards, the
  append-only store, `leak-gate`, `public-gate` and `ship`, the Claude Code
  plugin pin, the synthetic example consumer (`examples/example_site`) and
  the consumer template (`templates/default`).
- Community files (licence, code of conduct, contributing guide, security
  policy, issue and pull request templates) and CI: `gitleaks` over the whole
  history and `nix flake check`, behind one required `gate` check.

[Unreleased]: https://github.com/ismailkattakath/scrape-harness/commits/main
[0.1.0]: https://github.com/ismailkattakath/scrape-harness/commit/1313de8
