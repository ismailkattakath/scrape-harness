"""Pure planning functions: which list pages to read, which ad pages to (re)fetch. No I/O here,
so every rule is unit-tested offline."""

from __future__ import annotations

import random
from collections.abc import Callable
from datetime import datetime, timedelta

STALE_AFTER = timedelta(days=7)


def systematic_pages(
    page_count: int, stride: int, start: int | None = None, seed: int | None = None
) -> tuple[int, list[int]]:
    """Every `stride`-th page from a random start in [1, stride]: a systematic sample that spreads
    evenly over list DEPTH (Cochran 1977, ch. 8). stride=1 is a census. Returns (start, pages)."""
    if stride < 1 or page_count < 1:
        raise ValueError("stride and page_count must be >= 1")
    if start is None:
        start = random.Random(seed).randint(1, min(stride, page_count))
    if not 1 <= start <= min(stride, page_count):
        raise ValueError(f"start must be in [1, {min(stride, page_count)}]")
    return start, list(range(start, page_count + 1, stride))


def sample_weight(page_count: int, pages: list[int]) -> float:
    """Inverse sampling fraction of the stratum, e.g. 530 pages / 36 sampled."""
    return round(page_count / len(pages), 6)


# ── the frontier walk: its reference crawl and its confirmed anchor (ADR-0017 §A.2, §A.3) ──────────────

# The list outcomes a reference may have: read contiguously from page 1 to a positive END, a confirmed anchor
# or the signed ceiling. A subset of the good crawls (liveness.Rules.good_list_status): `ok` is a sample or
# named pages, never contiguous, so never a reference.
REFERENCE_STATUS = ("anchored", "ceiling_hit", "end")
WALK_MODES = ("walk", "frontier")  # stride 1, read from page 1 (the stride-k depth walk is never a reference)


def reference_of(doc: dict, observations) -> dict:
    """The reference a frontier walk compares against: {crawl_id, rank, page, last_page, gap}. rank = each id's
    place in the crawl's PARSED order (page, then position; a skipped slot leaves no hole), the first place when
    an id was kept twice; page = the reference page that place is on; last_page = the last page it read
    (pages_read: contiguous from 1)."""
    rid, lst = doc["run_id"], doc.get("list") or {}
    rows = sorted(
        (o["list"]["page"], o["list"]["position"], o["ad_id"])
        for o in observations
        if o.get("crawl_id") == rid
    )
    rank: dict[str, int] = {}
    page: dict[str, int] = {}
    for p, _, ad in rows:
        if ad not in rank:
            rank[ad], page[ad] = len(rank), p
    last = lst.get("pages_read") or max((p for p, _, _ in rows), default=0)
    return {"crawl_id": rid, "rank": rank, "page": page, "last_page": last, "gap": lst.get("gap")}


def frontier_reference(
    runs, events, observations, *, site: str, subcategory: str, region: str
) -> dict | None:
    """The reference crawl of a frontier walk, or None (a bootstrap: the walk reads to its END or ceiling).
    The LATEST crawl-lists run of the same site, subcategory and region that was read contiguously from page 1
    (mode walk or frontier, stride 1), whose corrected status is completed (liveness.good_crawl, without the
    legacy pass) and whose list.status is in REFERENCE_STATUS: a terminal stop is never one. Latest by
    (created_at, run_id). Pure: the caller passes the records in."""
    from . import liveness

    runs = list(runs)
    good = liveness.good_crawl(runs, events, legacy=False)
    valid = [
        d
        for d in runs
        if d.get("command") == "crawl-lists"
        and d.get("source") == site
        and (lst := d.get("list") or {}).get("mode") in WALK_MODES
        and lst.get("stride", 1) == 1
        and lst.get("subcategory") == subcategory
        and lst.get("region") == region
        and lst.get("status") in REFERENCE_STATUS
        and good(d["run_id"])
    ]
    if not valid:
        return None
    return reference_of(max(valid, key=lambda d: (d.get("created_at") or "", d["run_id"])), observations)


def _candidate(walk: dict, page: int, ref: dict, k: int) -> int | None:
    """The reference rank of the LAST card of the first (topmost) window of k consecutive parsed cards on
    `page` whose ids hold consecutive places in the reference's parsed order, none seen on an earlier page of
    this walk, and whose last card sat on a REFERENCE page before the reference's last page read (so the
    reference read on past it: a confirmation page has reference content to match). None when there is none.
    The window's place is judged in the reference, never by the walk's page number: new bumps push the
    boundary deeper every day, often past the reference's own last page."""
    rank, ref_page = ref["rank"], ref["page"]
    earlier = {a for p, ids in walk["pages"].items() if p < page for a in ids}
    run: list[int] = []
    for a in walk["pages"].get(page, ()):
        r = rank.get(a) if a not in earlier else None
        run = run + [r] if r is not None and run and r == run[-1] + 1 else [r] if r is not None else []
        if len(run) >= k and ref_page[a] < ref["last_page"]:
            return run[-1]
    return None


def _confirms(ids: list[str], last: int, ref: dict, policy) -> bool:
    """ONE confirmation page: at least confirm_share of its parsed cards are reference ids BELOW the
    candidate's last card, and they keep the reference order with at most confirm_inversions adjacent
    inversions. Exact arithmetic (Fraction), so 9 of 10 is 90%."""
    from fractions import Fraction

    if not ids:
        return False
    below = [r for a in ids if (r := ref["rank"].get(a)) is not None and r > last]
    if Fraction(len(below), len(ids)) < Fraction(str(policy.confirm_share)):
        return False
    inv = sum(1 for x, y in zip(below, below[1:], strict=False) if y < x)
    return len(below) < 2 or Fraction(inv, len(below) - 1) <= Fraction(str(policy.confirm_inversions))


def frontier_stop(walk: dict, ref: dict | None, policy) -> dict | None:
    """Whether the frontier walk may stop after the page it just handled: {page, confirm_page, ref_crawl_id}
    (the anchor) or None (keep walking). Pure, and a function of the whole walk so far, so a resume between
    the candidate page and its confirmation page needs no saved candidate.

    walk = {order, page, pages: {page: parsed ids in order}} (this crawl's kept rows); ref = reference_of(...)
    or None. Two steps (ADR-0017 §A.2): a CANDIDATE on page n-1 (`_candidate`, K = policy.frontier_k), and its
    CONFIRMATION on page n (`_confirms`). A failed confirmation drops the candidate; page n is then searched for
    the next one, which page n+1 confirms or not. Early stop only when the source declared order "bump_desc"
    (exactly): any other order walks to a positive END or the signed ceiling."""
    if ref is None or walk.get("order") != "bump_desc":
        return None
    n = walk["page"]
    last = _candidate(walk, n - 1, ref, policy.frontier_k)
    if last is None or not _confirms(walk["pages"].get(n, []), last, ref, policy):
        return None
    return {"page": n - 1, "confirm_page": n, "ref_crawl_id": ref["crawl_id"]}


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


ts = _t  # public: parse a record's ISO-8601 UTC time


def fetch_reason(
    latest_listing: dict | None, sightings: list[dict], now: datetime, stale_after: timedelta = STALE_AFTER
) -> str | None:
    """Why this ad page should be GET now, or None. Each GET adds a view to a real person's ad
    counter, so the default is NOT to fetch:
      new          never fetched;
      card_changed the card hash seen after the last fetch differs from the one seen before it;
      stale_7d     the stored version is >7 days old and the ad is still being listed."""
    if not sightings:
        return None
    if latest_listing is None:
        return "new"
    fetched = _t(latest_listing["fetched_at"])
    seen = sorted(sightings, key=lambda o: o["seen_at"])
    before = [o for o in seen if _t(o["seen_at"]) <= fetched]
    after = [o for o in seen if _t(o["seen_at"]) > fetched]
    if before and after and after[-1]["card_hash"] != before[-1]["card_hash"]:
        return "card_changed"
    if after and now - fetched > stale_after:
        return "stale_7d"
    return None


# ── the fresh-sighting gate and the ad selector (ADR-0017 §B) ─────────────────────────────────────

EXCLUDED = ("tombstoned", "dormant", "quarantined", "held")
REVISIT = ("card_changed", "stale_7d")


def eligible(
    sightings: dict[tuple, list[dict]],
    latest: dict[tuple, dict],
    status: Callable[[tuple], str | None],
    fresh: Callable[[dict], bool],
    as_of: datetime,
    policy,
) -> tuple[list[dict], dict[str, int]]:
    """(candidates, excluded): the ads a fetch may plan, and why the others the refetch rule names may not.

    sightings: (site, ad_id) -> its GOOD, non-sponsored list sightings; latest: -> its latest listing;
    status: -> its liveness state; fresh: whether a sighting is fresh (the caller's clock rule).
    An ad is a candidate when the refetch rule names it at `as_of` (never the wall clock), its state is
    alive, and it has a fresh sighting; the candidate carries its LATEST fresh sighting. An ad the rule
    names that fails is counted once, by the first that applies: its liveness state, else `dormant` (only
    old sightings: 0 GETs, nothing deleted). An ad the rule does not name is neither."""
    out, excluded = [], dict.fromkeys(EXCLUDED, 0)
    for key in sorted(sightings):
        seen = sightings[key]
        reason = fetch_reason(latest.get(key), seen, as_of, policy.stale_after)
        if reason is None:
            continue
        state = status(key) or "alive"
        if state != "alive":
            excluded[state] += 1
            continue
        now_seen = [o for o in seen if fresh(o)]
        if not now_seen:
            excluded["dormant"] += 1
            continue
        lst = latest.get(key)
        out.append(
            {
                "reason": reason,
                "obs": max(now_seen, key=lambda o: (o["seen_at"], o.get("crawl_id") or "")),
                "fetched_at": lst["fetched_at"] if lst else None,
            }
        )
    return out, excluded


def _ad_key(o: dict) -> tuple:
    return (o["site"], o["ad_id"])


def select_ads(cands: list[dict], budget: int, policy) -> tuple[list[tuple[str, dict]], dict[str, int]]:
    """([(reason, observation)], lanes): at most `budget` ads, in request order. Pure and deterministic.

    revisit lane (card_changed, stale_7d): q = min(n_revisit, ceil(rho * B)), a HARD cap; card_changed first,
      then the oldest fetch first, then (site, ad_id).
    new lane: B - q. Across regions first (a candidate's "region", fetch-ads --region repeated): in proportion
      to each region's new candidates, by largest remainder, ties by region name. Then, inside a region, split
      equally across subcategories (`_equal`: a subcategory short of its share gives the
      rest to the others); inside one, the latest crawl first (by its latest sighting), then page, position,
      (site, ad_id). Unused revisit quota flows to new by construction; unused new quota never goes back.
    B is a ceiling: an empty pool plans nothing. New picks come first in the request order (today's bumps),
    then the revisits."""
    budget = max(budget, 0)
    rev = [c for c in cands if c["reason"] in REVISIT]
    new = [c for c in cands if c["reason"] not in REVISIT]
    rev.sort(key=lambda c: (c["reason"] != "card_changed", c["fetched_at"] or "", _ad_key(c["obs"])))
    rev = rev[: min(len(rev), policy.revisit_cap(budget))]
    crawl_at: dict = {}
    for c in new:
        o = c["obs"]
        k = o.get("crawl_id") or ("", o["seen_at"])
        crawl_at[k] = max(crawl_at.get(k, ""), o["seen_at"])

    def new_key(c: dict) -> tuple:
        o = c["obs"]
        latest = crawl_at[o.get("crawl_id") or ("", o["seen_at"])]
        lst = o.get("list") or {}
        return (-_t(latest).timestamp(), lst.get("page") or 0, lst.get("position") or 0, _ad_key(o))

    by_region: dict[str, list[dict]] = {}
    for c in new:
        by_region.setdefault(c.get("region") or "", []).append(c)
    # one budget across regions: B - q split in proportion to each region's eligible new ads (largest
    # remainder, ties by region name; a region short of its share gives the rest away); one region takes it all
    per_region = _largest_remainder(budget - len(rev), {r: len(v) for r, v in by_region.items()})
    picked: list[dict] = []
    for r, cs in by_region.items():
        by_sub: dict[str, list[dict]] = {}
        for c in sorted(cs, key=new_key):
            by_sub.setdefault((c["obs"].get("list") or {}).get("subcategory") or "unknown", []).append(c)
        alloc = _equal(per_region[r], {s: len(v) for s, v in by_sub.items()})
        picked += [c for s, v in by_sub.items() for c in v[: alloc[s]]]
    new = sorted(picked, key=new_key)
    picks = [(c["reason"], c["obs"]) for c in new + rev]
    return picks, {"new": len(new), "revisit": len(rev)}


# ── queued requests and the postcondition (ADR-0017 §B.5, §B.6) ──────────────────────────────────────


def admit(reqs: list[dict], cands: list[dict], since: str) -> tuple[list[dict], dict[str, int]]:
    """(kept, dropped): the queued ad requests (a stopped run's queue) that the gate admits NOW.

    cands is `eligible`'s output at the new plan's as_of (alive, freshly sighted, due), so a queue never gets a
    rule of its own. A request joins its ad by meta ad_id and site, else (a queue written before meta carried
    them) by its url, which must name exactly one candidate. Dropped, counted once by the first that applies:
    ineligible (tombstoned, quarantined, held, dormant, not due, unknown), fetched_since (a listing fetched at or
    after `since`, the old run's created_at: that run or a later one already got it), duplicate. A kept request
    carries its ad_id and site, and the candidate's CURRENT fetch reason, except that an ad still never fetched
    keeps the queue's own reason (e.g. `recruit`): a listing's fetch_reason is append-only, so it says why the
    view was planned."""
    by_key = {_ad_key(c["obs"]): c for c in cands}
    by_url: dict[str, list[dict]] = {}
    for c in cands:
        by_url.setdefault(c["obs"]["ad_url"], []).append(c)
    kept, seen = [], set()
    dropped = dict.fromkeys(("ineligible", "fetched_since", "duplicate"), 0)
    for r in reqs:
        m = r.get("meta") or {}
        if m.get("ad_id") and m.get("site"):
            c = by_key.get((m["site"], m["ad_id"]))
        else:
            hits = by_url.get(r["url"], [])
            c = hits[0] if len(hits) == 1 else None
        if c is None:
            dropped["ineligible"] += 1
            continue
        key = _ad_key(c["obs"])
        if c["fetched_at"] and c["fetched_at"] >= since:
            dropped["fetched_since"] += 1
            continue
        if key in seen:
            dropped["duplicate"] += 1
            continue
        seen.add(key)
        reason = m["reason"] if c["reason"] == "new" and m.get("reason") else c["reason"]
        meta = {**m, "reason": reason, "ad_id": key[1], "site": key[0]}
        kept.append({**r, "meta": meta})
    return kept, dropped


def assert_admissible(
    planned: list[dict], observations, listings, events, as_of: str, policy, budget: int | None = None
) -> list[str]:
    """The violations (empty: admissible) of a plan of ads {site, ad_id, url}, read from the RAW records.

    Deliberately NOT built on `eligible`, `select_ads` or `liveness`: it is the independent check that a selector
    bug cannot pass. It shares with the ledger only `adkey`, the rule for which ad an event names. Every rule is a NECESSARY condition of the gate, so an ad the gate admits always passes:
      - no ad twice;
      - its latest sighting (any crawl) is inside the policy window of as_of;
      - no listing fetched at or after its latest sighting (the gate plans a fetched ad only on a newer card);
      - no gone event (joined to the ad by `adkey.event_key`, the ledger's own join rule, so a legacy url-only
        gone whose url names two ads joins neither) at or after its latest OK fetch, unless a sighting re-admits it:
        one at least readmit_h after the earliest such gone and after the latest one. An operator `void` of the
        gone's run (corrections.gone_effect) drops it;
      - with the plan's budget B: at most ceil(rho * B) revisits, an ad with ANY listing being a revisit (the
        gate's `new` is exactly "no listing"). Without B (a superseding queue: a subset of the plan that
        queued it, capped only if that plan was) the rule is not checked."""
    from . import adkey, corrections

    observations, listings, events = list(observations), list(listings), list(events)
    lo = _t(as_of) - policy.window
    readmit = timedelta(hours=policy.readmit_h)
    fixed = corrections.apply([], events)
    seen: dict[tuple, list[datetime]] = {}
    for o in observations:
        seen.setdefault((o["site"], o["ad_id"]), []).append(_t(o["seen_at"]))
    fetched: dict[tuple, list[datetime]] = {}
    ok: dict[tuple, list[datetime]] = {}
    for r in listings:
        k = adkey.listing_key(r)
        fetched.setdefault(k, []).append(_t(r["fetched_at"]))
        if r.get("fetch_reason") != "reparse":
            ok.setdefault(k, []).append(_t(r["fetched_at"]))
    idx = adkey.url_index(observations, listings)
    gone_at: dict[tuple, list[datetime]] = {}
    for e in events:
        if e.get("kind") != "gone":
            continue
        if corrections.gone_effect(fixed.get(e.get("run_id")), e.get("reason")) == "void":
            continue
        if (k := adkey.event_key(e, idx)) is not None:
            gone_at.setdefault(k, []).append(_t(e["at"]))
    out, done = [], set()
    for p in planned:
        k = (p["site"], p["ad_id"])
        name = f"{k[0]}/{k[1]}"
        if k in done:
            out.append(f"{name}: planned twice")
            continue
        done.add(k)
        last = max(seen.get(k, []), default=None)
        if last is None or last < lo:
            out.append(f"{name}: no sighting inside the {policy.window_h} h window of {as_of}")
            continue
        if any(f >= last for f in fetched.get(k, [])):
            out.append(f"{name}: fetched at or after its latest sighting")
            continue
        since = max(ok.get(k, []), default=None)
        dead = sorted(at for at in gone_at.get(k, []) if since is None or at >= since)
        if dead and not any(s >= dead[0] + readmit and s > dead[-1] for s in seen.get(k, [])):
            out.append(f"{name}: gone at {dead[-1]:%Y-%m-%dT%H:%M:%SZ} and never re-admitted")
    if budget is not None:
        revisits = len({(p["site"], p["ad_id"]) for p in planned} & fetched.keys())
        if revisits > (cap := policy.revisit_cap(budget)):
            out.append(f"{revisits} revisit(s) planned (ads with a listing), above the cap ceil(rho * B) = {cap} "
                       f"for B = {budget}")  # fmt: skip
    return out


# ── depth-stratified ad sampling (H4) ───────────────────────────────────────────────────────


def depth_decile(obs: dict) -> int | None:
    """0 = the first tenth of the list, 9 = the deepest tenth; None when the page count is unknown."""
    page, count = obs["list"].get("page"), obs["list"].get("page_count")
    if not page or not count:
        return None
    return min(9, int(10 * (page - 1) / count))


def _largest_remainder(total: int, sizes: dict) -> dict:
    """Split `total` across keys proportionally to `sizes` (the largest-remainder method), never above a size."""
    pop = sum(sizes.values())
    if pop == 0 or total <= 0:
        return {k: 0 for k in sizes}
    total = min(total, pop)
    quota = {k: total * v / pop for k, v in sizes.items()}
    alloc = {k: min(int(q), sizes[k]) for k, q in quota.items()}
    order = sorted(sizes, key=lambda k: (-(quota[k] - int(quota[k])), str(k)))
    while sum(alloc.values()) < total:
        for k in order:
            if sum(alloc.values()) >= total:
                break
            if alloc[k] < sizes[k]:
                alloc[k] += 1
    return alloc


def _equal(total: int, sizes: dict) -> dict:
    """Equal shares across keys; a key short of its share gives the rest back to the others."""
    alloc = {k: 0 for k in sizes}
    left, open_ = min(total, sum(sizes.values())), sorted(k for k in sizes if sizes[k] > 0)
    while left > 0 and open_:
        share, extra = divmod(left, len(open_))
        for i, k in enumerate(open_):
            take = min(share + (1 if i < extra else 0), sizes[k] - alloc[k])
            alloc[k] += take
            left -= take
        open_ = [k for k in open_ if alloc[k] < sizes[k]]
    return alloc


def stratified_sample(
    cands: list[tuple[str, dict]],
    n: int,
    seed: int,
    allocation: str = "equal",
    subcategories: list[str] | None = None,
    depth: bool = True,
) -> tuple[list[dict], list[dict]]:
    """Pick `n` of the refetch-rule candidates, stratified by (subcategory, depth decile); depth=False
    (--stratify none): by subcategory only, every pick's decile None.

    Across subcategories: `equal` (the comparison design: Cochran 1977 ch. 5) or `proportional`.
    Within a subcategory: proportional across deciles (largest remainder). Inside a stratum: a seeded
    simple random sample. Returns (picks, strata); each pick carries its stratum and design weight
    N_h / n_h (candidates in the stratum / sampled from it). Deterministic for a given seed and input."""
    if allocation not in ("equal", "proportional"):
        raise ValueError("allocation must be equal or proportional")
    rng = random.Random(seed)
    strata: dict[tuple, list] = {}
    for reason, o in sorted(cands, key=lambda t: (t[1]["ad_url"], t[0])):
        sub = o["list"].get("subcategory") or "unknown"
        if subcategories and sub not in subcategories:
            continue
        strata.setdefault((sub, depth_decile(o) if depth else None), []).append((reason, o))
    by_sub: dict[str, dict] = {}
    for (sub, dec), members in strata.items():
        by_sub.setdefault(sub, {})[dec] = len(members)
    sub_sizes = {s: sum(d.values()) for s, d in by_sub.items()}
    sub_alloc = (_equal if allocation == "equal" else _largest_remainder)(n, sub_sizes)
    picks, table = [], []
    for sub in sorted(by_sub):
        dec_alloc = _largest_remainder(sub_alloc[sub], by_sub[sub])
        for dec in sorted(by_sub[sub], key=lambda d: (d is None, d)):
            members, k = strata[(sub, dec)], dec_alloc[dec]
            chosen = rng.sample(members, k) if k else []
            weight = round(len(members) / k, 6) if k else None
            table.append(
                {
                    "subcategory": sub,
                    "decile": dec,
                    "population": len(members),
                    "sampled": k,
                    "weight": weight,
                }
            )
            for reason, o in sorted(chosen, key=lambda t: t[1]["ad_url"]):
                picks.append(
                    {"reason": reason, "obs": o, "subcategory": sub, "decile": dec, "weight": weight}
                )
    return picks, table


def sample_lanes(
    cands: list[tuple[str, dict]],
    n: int,
    seed: int,
    allocation: str,
    subcategories: list[str] | None,
    policy,
    depth: bool = True,
) -> tuple[list[dict], list[dict], dict[str, int]]:
    """(picks, strata, lanes): `stratified_sample` under select_ads' lane rule, so --sample N keeps the HARD
    revisit cap. The revisit lane (card_changed, stale_7d) is sampled first with n = ceil(rho * N), then the
    new lane with what it left: unused revisit quota flows to new, unused new quota never to revisits. The lane
    is one more stratification variable, so each pick's weight N_h / n_h stays exact within its lane (no
    trim-and-refill, which would falsify it); strata rows then carry `lane`. A pool with no revisit is
    `stratified_sample` unchanged, byte for byte."""
    rev = [c for c in cands if c[0] in REVISIT]
    if not rev:
        picks, strata = stratified_sample(cands, n, seed, allocation, subcategories, depth)
        return picks, strata, {"new": len(picks), "revisit": 0}
    new = [c for c in cands if c[0] not in REVISIT]
    r_picks, r_strata = stratified_sample(rev, policy.revisit_cap(n), seed, allocation, subcategories, depth)
    n_picks, n_strata = stratified_sample(new, n - len(r_picks), seed, allocation, subcategories, depth)
    strata = [s | {"lane": "new"} for s in n_strata] + [s | {"lane": "revisit"} for s in r_strata]
    return n_picks + r_picks, strata, {"new": len(n_picks), "revisit": len(r_picks)}
