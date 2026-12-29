# SH-0001: scrape-harness is dual-use; it stays public, with its safeguards on by default

- **Status:** accepted
- **Date:** 2026-12-03; amended 2026-12-10 (D5 superseded: history rewritten)
- **Deciders:** the operator (decision D5)
- **Format:** [MADR](https://adr.github.io/madr/). This repository's own series is `SH-NNNN`. The
  `ADR-00NN` numbers in code comments refer to the first consumer's records, not to this series.

## Context and problem

scrape-harness is a general crawling engine. Some of what makes it careful also makes it useful for
watching people's listings over time. A reader of this public repository can reuse any part of it.

**What can be misused:**

| Part | What it does | How it could be misused |
|---|---|---|
| Census and frontier walks (`crawl-lists --mode walk / frontier`) | Read a whole list to its positive END, or up to an anchor. | Enumerate every listing a site shows, repeatedly. |
| Gone detection (`challenge.gone_reason`, a source's `gone_selectors`) | Tells an expired listing from a broken read. | Learn when a person's listing disappears. |
| The liveness ledger (`liveness.py`) | Folds sightings, fetches and gone events into each item's state. | A history per listing: when it appeared, changed and went. |

## Decision

**Keep the code public, as it is.** Ship the safeguards ON by default, so a naive reuse inherits them.
Document the posture here.

### Safeguards that ship by default

| Safeguard | Where | What it does |
|---|---|---|
| Fail-closed challenge stop | `crawl.py`, `challenge.py` (`retry_on_blocked=False`) | Any challenge or block page STOPS the run. Nothing tries to get past it, and the page is handed back for a resume. |
| robots.txt | `crawl.py` (`respect_robots_txt_file=True`) | A disallowed page is never fetched. `Crawl-delay` can only lower the rate. |
| Politeness ceiling | `crawl.py` (`MAX_RATE = 60`/min, `CONCURRENCY = 1`) | Faster or wider only with an explicit, per-run operator override that the plugin's guard asks about. |
| Signed, bounded approvals | `approvals.py` | Every networked run needs a plan signed by the operator's hardware-held key (Touch ID). A refresh is capped at a signed number of list and ad pages. |
| No ad retries | `crawl.py` (`count_page`) | An ad GET is never retried, so a run's ad GETs never exceed the signed planned count. |
| GC-rooted runs | `refresh.py` (`gc_roots`) | A refresh's own code cannot be deleted under it mid-run, so it cannot die half-way and leave work to repeat. |
| Also on | egress preflight, circuit breaker, cooldown, the plugin's guard (no direct HTTP to a site, no secret on a command line, no data in the repo) | — |

### No adult-domain examples

- Examples, fixtures, templates and docs use only the synthetic `example.invalid` site and neutral
  vocabulary (widgets).
- `checks.no-consumer-names` also fails on a small denylist of adult-domain vocabulary, anywhere in the
  tracked tree.
- The names of private consumers are kept out by ci-land's leak gates, from a list outside the repo
  (see "History was rewritten" below).

### A commercial Store Actor: assessed and killed

On 2026-12-03 the operator had three products assessed on Apify. All three were killed:

- **The engine as a Store Actor or template.** Templates have no documented revenue mechanism. The
  engine's distinctive half (operator-signed approvals) cannot run unattended in the cloud. A merely
  "polite crawler" Actor competes with Crawlee, which is free.
- **A generic change-monitor Actor.** Store buyers pay for data from a named site, not for crawl
  governance.
- **A per-site data product built on this engine.** Its misuse risks are not acceptable for the operator.

Update 2026-12-11: generic Actors built in kattakath/nix-apify may reach the Store behind its publish gate (NA-0001); the per-site personal-data kill and adult-domain ban here stand.

### History was rewritten (2026-12-10; supersedes D5)

- On 2026-12-03 the operator chose not to scrub history (D5). On 2026-12-10 the operator reversed it.
- The full history was rewritten on 2026-12-10, every commit and every branch. Each private consumer
  name and operator session name in file content and commit messages became a neutral placeholder.
  Commit SHAs changed, and the SHAs cited in this tree were remapped.
- The names themselves are not in this tree, because a pattern here would publish them. Since
  2026-12-28 they live in the operator's ci-land literals file, outside every repo. ci-land's leak gates
  refuse a landing whose added lines or commit messages match one. `checks.no-consumer-names` keeps its
  adult-vocabulary half.
- The rewrite cannot reach GitHub's read-only pull-request refs, cached commit views, forks or other
  clones. A GitHub Support request covers the first two.
- A second, narrower rewrite on 2026-12-28 (operator's choice). The names had come back into history as
  split string fragments, in the gate pattern and its planted samples, from 2026-12-03 on. Commits from
  then to 2026-12-28 were rewritten line by line. Each fragment became a neutral word, the tip tree is
  unchanged, and the SHAs cited here were remapped. Whatever `refs/pull/*`, forks and other clones still
  hold is accepted residue (operator, 2026-12-28), with no Support request.

## Consequences

- **Good:** the safeguards travel with the code. Removing them is a visible, deliberate change, not a
  default. The posture is written down where reusers look.
- **Bad:** a determined reuser can still fork the code and remove any safeguard. This ADR documents the
  posture; it does not enforce it outside this repository.
- **Old commits:** since the 2026-12-10 rewrite, the branch history carries no consumer name. Copies made
  before then (clones, forks, GitHub's pull-request refs) still do.

## Alternatives considered

| Option | Why it lost |
|---|---|
| Make scrape-harness private too | It is a generic engine with no site specifics. Its safeguards are better as public prior art than hidden. |
| Strip the misusable parts (walks, gone detection, ledger) | They are the engine's purpose: they keep revisits few and avoid re-fetching dead pages. That serves politeness. |
| Keep history as it was (D5, 2026-12-03) | Superseded on 2026-12-10: the operator chose a full rewrite, so that no branch keeps the name. |
