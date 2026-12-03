# What the harness gives a consumer

The harness holds no site. A **consumer** project supplies the site-specific parts (a source
plug-in, its record schemas and a `pipeline.toml`) and gets these pieces from this flake.

| Piece | What it does |
|---|---|
| **Pipeline contract** | `pipeline.toml` (`pipeline.v1`) declares the stages, their inputs and outputs, their network class and the consumer's world-visible names. The CLI, the run card, the store and the hooks are all derived from it. |
| **Signed approvals** | A networked command refuses (exit 10) until the operator signs that exact plan (`<cli> approve <plan_hash>`). Approvals are single use, expire, and sit in a hash-chained ledger that `<cli> approvals verify` audits. |
| **Careful crawling** | One request at a time, robots.txt obeyed, a politeness ceiling, an egress preflight before any request, tracker blocking over pinned filter lists, and a dedicated Nix-pinned Chromium profile. Requests are paced by convention: each gap is jittered 0.5-1.5x the signed rate's gap, so the mean is the signed rate (Scrapy `RANDOMIZE_DOWNLOAD_DELAY`, wget `--random-wait`). A slow site adds delay: a gap is at least 5x the last fetch, at most 30 s (Heritrix). No gap is ever under the ceiling's gap or robots.txt `Crawl-delay`. Both are on by default and signed in every plan; `--no-jitter` and `--no-adaptive-delay` turn them off. |
| **Stop on challenge** | A challenge page stops the run (exit 5). A second one inside an hour writes a site cooldown (exit 6). Nothing retries around it. |
| **Gone-storm breaker** | Ad pages that look gone by absence or a redirect (or fail to parse) far more often than chance trip a one-sided binomial rule: the run stops (exit 14), its doubtful gones are quarantined, and the site stays latched until `<cli> breaker clear --approve-operator`. A queue is never re-sent unfiltered: `--supersede` and `crawl resume` admit it through the same gate. |
| **Run cards** | Every run prints a card: stage N/M, inputs, outputs, scale and ETA, and where its live log is. |
| **Append-only store** | Typed JSONL under a data root **outside any git repository**; the CLI refuses a data path inside one. |
| **Gates** | `leak-gate` and `public-gate` (forbidden literals and gitleaks), and `ship`, the one push path. |
| **Preflight** | `<cli> preflight refresh` (or any command) checks, before the Touch ID, that each secret env var a step declares in `secrets_env` is set (by name only), and that the signers file, cooldown and breaker latch are clear. `refresh` does the secret check itself first. See [preflight.md](../preflight.md). |
| **Claude Code plugin** | Hooks that keep an agent inside the same rules, pinned in `flake.lock`. |
| **CLI spec** | `<cli> cli spec` prints every command and flag (the consumer's own plug-in commands too) as `cli.v1` JSONL, with each command's network class from `pipeline.toml`. `--format md` renders a reference ([cli.md](../cli.md) is the example's); `--check FILE` fails on drift. A site-overlay consumer renders from its repo `pipeline.toml`, never the site file. A plug-in command takes the network flags from `cli.network_args(sp)`, or only `--approve-network` from `cli.approve_network_arg(sp)`. |
| **CLAUDE.md routes** | `<cli> claude-md --write` fills the block between `<!-- scrape-harness:routes:start -->` and `<!-- scrape-harness:routes:end -->` in CLAUDE.md: when to use each plugin skill, agent and declared command, and the plan, approve, `--approve-network` rule. `--check` fails on drift. It renders from the repo `pipeline.toml` only. [examples/example_site/CLAUDE.md](../../examples/example_site/CLAUDE.md) is the example's. |
| **Agent answers** | The run-steward answers in `run_report.v1` and the pipeline-engineer in `diagnosis.v1`; `<cli> validate <name> FILE` checks one. |
