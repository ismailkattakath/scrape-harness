# The networked stages: fetch-ads, crawl-lists and refresh

How the networked stages choose what to read, and when a run stops. The design and its
evidence: [sync.md](../sync.md).

## fetch-ads: which ad pages get a view


Every ad GET adds a view to a real person's ad, so `fetch-ads` plans only
ads that pass the **fresh-sighting gate**:

- **alive** in the liveness ledger: not tombstoned, quarantined or held;
- **freshly sighted** by a good, non-sponsored list card;
- **due**: `new`, `card_changed` or `stale_7d`.

Ads that were only sighted long ago stay **dormant**: they get 0 GETs and
nothing is deleted. `--max-fetches` (B) is a **ceiling**, filled by two lanes:

- **revisits** are hard-capped at ceil(rho * B);
- **new** ads get the rest.

Unused revisit quota flows to new ads, and never the other way. The tunables
sit in one signed `SyncPolicy`. A policy change after an approval refuses
(exit 10). `--supersede` and `crawl resume` admit a queued request through
the same gate. The run doc's `ads{}` records the selection, and the run card's
Selection row shows it. See [sync.md](../sync.md).


## crawl-lists: how a list is read


| Mode | Reads | Ends `completed` at |
|---|---|---|
| none (a sample) | page 1, then the pages it plans from the page count | the planned pages (`ok`) |
| `--pages 1,2,9` | exactly these pages | the named pages (`ok`) |
| `--mode walk` (the census) | 1, 2, 3, ..., one page ahead | a positive END (`end`), or its ceiling (`ceiling_hit`) |
| `--mode frontier` | 1, 2, 3, ..., one page ahead | a confirmed anchor (`anchored`), a positive END, or its ceiling (`ceiling_hit`, with a GAP) |

- A **positive END** is the site's own "no results" page: the source's
  `end_selectors` match, 0 cards are parsed, and the page was not redirected.
- `--max-pages` is **every list GET** of a walk, the END page included.
  `--min-pages` (census only) makes an END before that page exit 14.
- `mode`, `min_pages`, a frontier's `k` and the policy digest are signed in
  the plan, and in a refresh's list set.
- A frontier stops early only when the source declares
  `order = "bump_desc"`. See [sync.md](../sync.md).


## refresh: the whole chain under one approval


`<cli> refresh` runs `[crawl.refresh].steps` in order under ONE bounded
approval. It is a **strict chain**: a failed step stops every step after it.

- A crawl-lists step may carry `--mode walk|frontier`, `--min-pages` and
  `--max-pages` in its `args`. The bounds sign each step's set and count
  exactly `--max-pages` list GETs for a walk.
- A walk step needs a source that declares `end_selectors`, and a census
  step needs `--min-pages`. Without them `refresh` refuses it at plan time,
  with **exit 2**.
- A **crawl-lists step passes only** when all of these hold:
  - it exited 0;
  - its run doc is of the step's mode, with a passing `list.status`:

    | Step | Passes on |
    |---|---|
    | `--mode walk` | `end` (a clamp included) |
    | `--mode frontier` | `anchored`, `end` or `ceiling_hit` (shown as a GAP) |
    | no mode | `ok`, `end`, `ceiling_hit` or `anchored` |
  - it wrote at least one observation, or, for a walk step, page 1
    positively ENDED (an empty subcategory).
- Anything else is recorded as **exit 14**. That is terminal: the approval is
  spent, and fetch-ads never runs on a list read that cannot be trusted.
- Inside a refresh, "fresh" means sighted by a list step of **this** refresh
  that passed.
- **Which proxy.** With several `[crawl.proxy]` urls, a new plan picks one
  and signs it. `--proxy-only TEXT` makes it pick the one url containing
  TEXT. `--proxy-exclude TEXT` (repeatable) never picks a url containing
  TEXT. The matching is the same substring test as `probe robots`
  (`--proxy-only`) and `crawl-lists` (`--proxy-exclude`). refresh is
  stricter: it applies both flags together, and it checks them with one
  url configured too.
  - `refresh` refuses, before any plan is saved, when the flags leave no url
    or `--proxy-only` matches more or less than one.
  - The bounds sign the chosen url, not the flags. A plan without them
    hashes as before.
  - A live approval of an excluded url is not used.
  - A resume keeps the proxy its approval signed, whatever the flags say.
- The run card has a line per walk step: its mode, its ceiling and what it
  passes on (a frontier's reference and open GAP too).
- The end summary shows each list step's `list{}`, with a walk's mode, pages
  read, `end_page`, anchor and GAP, and each fetch-ads step's selection:
  eligible, its lanes and excluded.

| Ends | Exit codes |
|---|---|
| **Terminal** (approval spent) | 3 (a bound breach), 5 and 6 (a challenge or cooldown), 14 (a parse or yield stop, a breaker trip, a failed list postcondition), expiry, revocation, `--abandon` |
| **Resumable** (same run id, same approval) | 4, 7, 8, 10, 12, 13, a crash |
