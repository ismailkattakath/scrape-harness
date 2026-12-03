"""Pacing between page GETs: jitter (0.5-1.5x the signed base gap; Scrapy RANDOMIZE_DOWNLOAD_DELAY, wget
--random-wait) and an adaptive delay that only ADDS (Heritrix's 5x the last fetch, at most 30 s; its 3 s
minimum is NOT adopted: it would cap every run at 20/min, under the 60/min ceiling).

Invariants: the long-run mean gap is the signed base (never faster than planned); no gap is ever under the
hard floor (the ceiling's gap, and robots.txt Crawl-delay); adaptive is monotone and bounded; crawlee's own
limiter stays a fail-safe at 2x the signed rate (the jitter's 0.5x bound). Fake clock and seeded RNG."""

import asyncio
import json
import random
import statistics
import time

import pytest
from conftest import FIXTURES
from example_site.source import ExampleSite

from scrape_harness import crawl
from scrape_harness.cli import main
from scrape_harness.drivers.fixture import FixtureHttpClient


class Clock:
    def __init__(self):
        self.t, self.slept = 100.0, []

    def now(self):
        return self.t

    async def sleep(self, s):
        self.slept.append(s)
        self.t += s


def pacer(
    per_minute=7, ceiling=crawl.MAX_RATE, crawl_delay=None, jitter=True, adaptive=True, seed=1, clock=None
):
    clock = clock or Clock()
    return crawl.Pacer(per_minute, ceiling, crawl_delay, jitter=jitter, adaptive=adaptive,
                       rng=random.Random(seed), clock=clock.now, sleep=clock.sleep)  # fmt: skip


def gaps(p, n=20000, duration=None):
    out = []
    for _ in range(n):
        if duration is not None:
            p.fetched(duration)
        out.append(p.next_gap())
    return out


def test_jitter_stays_in_half_to_one_and_a_half_with_the_base_as_its_mean():
    base = 60 / 7
    g = gaps(pacer(adaptive=False))
    assert min(g) >= 0.5 * base and max(g) <= 1.5 * base
    assert abs(statistics.mean(g) - base) < 0.01 * base  # the long-run rate is the signed rate
    assert statistics.pstdev(g) > 0.2 * base  # it really varies


def test_jitter_off_is_exactly_the_base_gap():
    assert set(gaps(pacer(jitter=False, adaptive=False), 100)) == {60 / 7}


def test_no_gap_is_ever_under_the_ceiling_and_the_mean_never_speeds_up():
    g = gaps(pacer(per_minute=60, adaptive=False))  # base 1 s = the ceiling's gap: 0.5x would be 0.5 s
    assert min(g) >= 1.0 and statistics.mean(g) >= 1.0


def test_robots_crawl_delay_is_a_floor_for_every_gap():
    g = gaps(
        pacer(per_minute=6, crawl_delay=10, adaptive=False)
    )  # base 10 s = Crawl-delay; 0.5x would be 5 s
    assert min(g) >= 10 and statistics.mean(g) >= 10


def test_adaptive_only_adds_is_monotone_in_the_fetch_time_and_bounded():
    durations = [0, 0.5, 1, 1.7, 2, 4, 6, 10, 60, 600]
    per = []
    for d in durations:
        with_ = gaps(pacer(seed=3), 500, duration=d)
        without = gaps(pacer(seed=3, adaptive=False), 500)
        assert all(a >= b for a, b in zip(with_, without, strict=True))  # it only ever adds
        assert max(with_) <= max(30.0, 1.5 * 60 / 7)  # bounded: 30 s, or the jitter's own top
        per.append(statistics.mean(with_))
    assert per == sorted(per)  # slower site, longer (or equal) mean gap
    assert gaps(pacer(jitter=False), 1, duration=4)[0] == 20.0  # 5 x 4 s
    assert gaps(pacer(jitter=False), 1, duration=60)[0] == 30.0  # capped


def test_wait_sleeps_from_the_last_start_and_never_before_the_first():
    c = Clock()
    p = pacer(jitter=False, adaptive=False, clock=c)
    asyncio.run(p.wait())
    p.started()
    assert c.slept == []  # the first GET does not wait
    c.t += 2  # the page took 2 s
    asyncio.run(p.wait())
    assert c.slept == [pytest.approx(60 / 7 - 2)]  # start to start


def test_a_stop_under_way_skips_the_wait():
    c = Clock()
    p = pacer(clock=c)
    p.started()
    asyncio.run(p.wait(stopping=lambda: True))
    assert c.slept == []


def test_crawlees_limiter_is_a_fail_safe_at_twice_the_rate():
    assert crawl.limiter_rate(7, crawl.MAX_RATE, None) == 14  # the jitter's 0.5x bound
    assert crawl.limiter_rate(40, crawl.MAX_RATE, None) == crawl.MAX_RATE  # never past the ceiling
    assert crawl.limiter_rate(7, crawl.MAX_RATE, 10) == 6  # never past robots Crawl-delay
    assert crawl.limiter_rate(6000, 6000, None) == 6000  # an operator override is its own ceiling


# ── wiring: through crawl.run on the fixture backend, real clock ─────────────────────────────────


@pytest.fixture
def timed(monkeypatch):
    stamps = []
    orig = FixtureHttpClient._get

    async def _get(self, url):
        if "robots" in url:
            stamps.append(None)  # each run starts with its robots.txt GET: a run boundary
        else:
            stamps.append(time.monotonic())
        return await orig(self, url)

    monkeypatch.setattr(FixtureHttpClient, "_get", _get)
    return stamps


FIX = ["--driver", "fixture", "--fixtures", str(FIXTURES), "--approve-politeness-override",
       "--max-tasks-per-minute", "300"]  # base 0.2 s: fast, and far above scheduling noise  # fmt: skip


def _gaps(stamps):
    """Start-to-start gaps WITHIN each run (a run's robots.txt GET, recorded as None, separates runs)."""
    return [b - a for a, b in zip(stamps, stamps[1:], strict=False) if a is not None and b is not None]


class High:
    """A jitter source that always draws the top of the range: every gap is 1.5x the base."""

    def uniform(self, lo, hi):
        return hi


def test_a_real_run_is_paced_by_the_pacer(data_dir, timed, monkeypatch):
    """Goes RED with the pacer detached. At 60/min (the ceiling, no override) the base gap is 1 s; with every
    draw at 1.5x the pacer spaces GETs 1.5 s apart, while crawlee alone (its limiter at the ceiling) spaces
    them 1 s apart."""
    monkeypatch.setattr(crawl, "RNG", High)
    fix = ["--driver", "fixture", "--fixtures", str(FIXTURES), "--max-tasks-per-minute", "60"]
    assert main(["crawl-lists", "--subcategory", "widgets", "--stride", "2", "--start", "1", *fix]) == 0
    assert main(["fetch-ads", *fix]) == 0
    g = [x for x in _gaps(timed) if x < 5]  # within a run
    assert len(g) >= 3
    assert min(g) >= 1.0 - 0.02  # never under the ceiling's gap
    assert statistics.median(g) > 1.4, g  # the pacer's 1.5x gaps, not crawlee's 1 s


def test_jitter_off_spaces_evenly(data_dir, timed):
    assert main(["crawl-lists", "--subcategory", "widgets", "--stride", "2", "--start", "1", *FIX,
                 "--no-jitter", "--no-adaptive-delay"]) == 0  # fmt: skip
    assert main(["fetch-ads", *FIX, "--no-jitter", "--no-adaptive-delay"]) == 0
    g = [x for x in _gaps(timed) if x < 1]  # within one run (the two runs are separate processes' worth)
    # never under the base; typically the base (a gap may be longer: crawlee polls an empty queue every 0.5 s
    # while a list page's handler adds the next page, and slower is always allowed)
    assert min(g) >= 0.2 - 0.01 and abs(statistics.median(g) - 0.2) < 0.02, g


# ── signed: in the plan, the hash and the card ──────────────────────────────────────────────────


def plan(capsys, *extra):
    capsys.readouterr()
    args = ["fetch-ads", "--sample", "12", "--seed", "4", "--driver", "browser", "--plan", *extra]
    assert main(args) == 0
    out, err = capsys.readouterr()
    return json.loads(out), err


@pytest.fixture
def observed(data_dir):
    from test_sampling import candidates

    from scrape_harness import store

    store.append("observations", [c[1] for c in candidates()])
    return data_dir


def test_pacing_is_signed_into_the_plan_and_said_on_the_card(observed, capsys):
    on, err = plan(capsys)
    assert on["plan"]["pacing"] == {"jitter": True, "adaptive": True}
    assert "would take about" in err
    off, err_off = plan(capsys, "--no-jitter")
    assert off["plan"]["pacing"] == {"jitter": False, "adaptive": True}
    assert off["plan_hash"] != on["plan_hash"]
    assert "would take ~" in err_off  # no jitter: the same estimate as before
    both_off, _ = plan(capsys, "--no-jitter", "--no-adaptive-delay")
    assert both_off["plan"]["pacing"] == {"jitter": False, "adaptive": False}


def test_a_run_doc_never_records_per_gap_random_values(data_dir):
    assert main(["crawl-lists", "--subcategory", "widgets", "--stride", "2", "--start", "1", *FIX]) == 0
    doc = json.loads(next((data_dir / "runs").glob("*crawl-lists*.json")).read_text())
    text = json.dumps(doc)
    assert "jitter" not in text.replace('"jitter": true', "").replace('"jitter": false', "")


def test_crawl_run_takes_the_pacing_from_politeness():
    pol = crawl.Politeness(per_minute=7, jitter=False, adaptive=False)
    assert (pol.jitter, pol.adaptive) == (False, False)
    assert crawl.Politeness().jitter and crawl.Politeness().adaptive  # defaults ON
    assert ExampleSite  # the fixture source imports
