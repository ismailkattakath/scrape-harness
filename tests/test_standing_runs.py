"""`fetch-ads --standing PANEL_HASH`: a scheduled run spends a STANDING approval through the CLI's one gate.

The panel is one exact plan (panel_hash = the plan_hash `--plan` prints). The egress check runs before the
spend, so the measured country is what the bounds check. A run outside the bounds (pacing included) is
refused (exit 10) with nothing sent to the site and nothing spent. A standing approval signed before pacing
existed stays valid, its pacing unchecked. Synthetic fixtures; the fixture backend stands in for the network."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import FIXTURES
from test_approvals import networked, operator_key  # noqa: F401 - pytest fixtures by import

from scrape_harness import approvals, crawl, store
from scrape_harness.cli import main
from scrape_harness.drivers.fixture import FixtureBackend, FixtureHttpClient

FIX = ["--driver", "fixture", "--fixtures", str(FIXTURES), "--max-tasks-per-minute", "6000",
       "--approve-politeness-override"]  # fmt: skip
SITE = "example.invalid"
# the scheduled run itself: at most 60/min, the schema's cap on a standing approval's rate
RUN = ["--driver", "fixture", "--fixtures", str(FIXTURES), "--max-tasks-per-minute", "60"]


@pytest.fixture
def panel(networked, capsys, monkeypatch):  # noqa: F811
    """A named fetch-ads plan over two observed ads: (argv of the scheduled run, its plan doc, its hash)."""
    monkeypatch.setattr(FixtureBackend, "network", False)  # the list crawl is not what is under test
    assert main(["crawl-lists", "--subcategory", "widgets", "--stride", "2", "--start", "1", *FIX]) == 0
    monkeypatch.setattr(FixtureBackend, "network", True)
    ids = sorted({o["ad_id"] for o in store.read("observations")})[:2]
    f = networked / "panel-ads.txt"
    f.write_text("\n".join(ids) + "\n")
    argv = ["fetch-ads", "--ads-file", str(f), *RUN]
    capsys.readouterr()
    assert main([*argv, "--plan"]) == 0
    out = json.loads(capsys.readouterr().out)
    return argv, out["plan"], out["plan_hash"]


def standing(plan_doc, panel_hash, **kw):
    """Standing bounds that cover exactly this plan; `kw` overrides a bound."""
    return {
        "panel_hash": panel_hash,
        "site": SITE,
        "max_runs": 3,
        "max_ad_requests_per_run": 10,
        "max_list_pages_per_run": 0,
        "min_interval_s": 3600,
        "not_before": "2026-01-01T00:00:00Z",
        "expires_at": (datetime.now(UTC) + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "egress_country": "CA",
        "variants": plan_doc["variants"],
        "max_rate_per_minute": plan_doc["max_tasks_per_minute"],
        "pacing": plan_doc["pacing"],
    } | kw


def site_gets() -> list[str]:
    return [u for u in FixtureHttpClient.log if "robots" not in u]


def used() -> list[dict]:
    return [r for r in approvals.chain() if r["kind"] == "used"]


def test_a_scheduled_run_inside_its_standing_approval_runs_and_spends_one_use(panel):
    argv, plan_doc, h = panel
    a = approvals.approve_standing(standing(plan_doc, h))
    FixtureHttpClient.log.clear()
    assert main([*argv, "--approve-network", "--standing", h]) == 0
    assert len(site_gets()) == 2
    (u,) = used()
    assert u["approval_id"] == a["approval_id"]
    (rec,) = [r for r in (json.loads(p.read_text()) for p in store.runs_dir().glob("*.json"))
              if r["command"] == "fetch-ads"]  # fmt: skip
    assert rec["approval_ref"]["standing"] and rec["approval_ref"]["approval_id"] == a["approval_id"]


def test_the_same_scheduled_run_again_is_the_same_panel_and_waits_its_interval(panel, capsys):
    """Run 1's writes do not change the rebuilt plan: run 2 is the SAME panel, refused only as too soon."""
    argv, plan_doc, h = panel
    approvals.approve_standing(standing(plan_doc, h))
    assert main([*argv, "--approve-network", "--standing", h]) == 0
    FixtureHttpClient.log.clear()
    capsys.readouterr()
    assert main([*argv, "--approve-network", "--standing", h]) == approvals.EXIT_UNAPPROVED
    err = capsys.readouterr().err
    assert "too soon after the last run" in err and "is not the panel" not in err
    assert site_gets() == [] and len(used()) == 1


def test_a_scheduled_run_whose_pacing_differs_is_refused_before_anything_is_sent(panel, capsys):
    argv, plan_doc, h = panel
    flipped = {k: not v for k, v in plan_doc["pacing"].items()}
    approvals.approve_standing(standing(plan_doc, h, pacing=flipped))
    FixtureHttpClient.log.clear()
    capsys.readouterr()
    assert main([*argv, "--approve-network", "--standing", h]) == approvals.EXIT_UNAPPROVED
    err = capsys.readouterr().err
    assert "pacing {" in err and "is not the signed" in err  # refused on the pacing, not on the panel
    assert site_gets() == [] and used() == []


def test_a_run_whose_plan_is_not_the_panel_is_refused(panel, capsys):
    argv, plan_doc, h = panel
    approvals.approve_standing(standing(plan_doc, h))
    FixtureHttpClient.log.clear()
    other = [a if a != "60" else "59" for a in argv]  # another rate: another plan, another hash
    capsys.readouterr()
    assert main([*other, "--approve-network", "--standing", h]) == approvals.EXIT_UNAPPROVED
    assert "is not the panel" in capsys.readouterr().err
    assert site_gets() == [] and used() == []


def test_a_standing_approval_signed_before_pacing_still_allows_the_run(panel):
    argv, plan_doc, h = panel
    legacy = {k: v for k, v in standing(plan_doc, h).items() if k != "pacing"}
    a = approvals._approve_bounds(legacy, "standing", "legacy", approvals.MAX_STANDING, "too long")
    FixtureHttpClient.log.clear()
    assert main([*argv, "--approve-network", "--standing", h]) == 0
    assert len(site_gets()) == 2 and [u["approval_id"] for u in used()] == [a["approval_id"]]


def test_a_refused_egress_spends_nothing(panel, monkeypatch):
    argv, plan_doc, h = panel
    approvals.approve_standing(standing(plan_doc, h))
    us = store.state_dir() / "trace-us.txt"  # the egress answers another country: the preflight refuses
    us.write_text((FIXTURES / "trace-ca.txt").read_text().replace("loc=CA", "loc=US"))
    monkeypatch.setenv("EX_EGRESS_TRACE_URL", us.as_uri())
    FixtureHttpClient.log.clear()
    assert main([*argv, "--approve-network", "--standing", h]) == 8
    assert site_gets() == [] and used() == []


def test_a_bound_refused_offline_sends_not_even_the_egress_trace(panel, monkeypatch, capsys):
    """Every bound is checked offline first: an unreachable trace would refuse with exit 8, so exit 10 here
    proves the trace was never asked."""
    argv, plan_doc, h = panel
    flipped = {k: not v for k, v in plan_doc["pacing"].items()}
    approvals.approve_standing(standing(plan_doc, h, pacing=flipped))
    monkeypatch.setenv("EX_EGRESS_TRACE_URL", (store.state_dir() / "no-such-trace.txt").as_uri())
    capsys.readouterr()
    assert main([*argv, "--approve-network", "--standing", h]) == approvals.EXIT_UNAPPROVED
    assert "pacing {" in capsys.readouterr().err and used() == []


def test_a_site_in_cooldown_refuses_before_the_standing_use_is_spent(panel, monkeypatch):
    """A standing use is never refunded, so the run start's cooldown stop comes before the spend."""
    argv, plan_doc, h = panel
    approvals.approve_standing(standing(plan_doc, h))
    monkeypatch.setattr(crawl, "cooldown_until", lambda site, now=None: "2099-01-01T00:00:00Z")
    FixtureHttpClient.log.clear()
    assert main([*argv, "--approve-network", "--standing", h]) == crawl.EXIT_COOLDOWN
    assert site_gets() == [] and used() == []


def test_crawl_lists_takes_a_standing_approval_too(networked, capsys):  # noqa: F811
    argv = ["crawl-lists", "--subcategory", "widgets", "--pages", "1,3", *RUN]  # the fixture's two list pages
    capsys.readouterr()
    assert main([*argv, "--plan"]) == 0
    out = json.loads(capsys.readouterr().out)
    plan_doc, h = out["plan"], out["plan_hash"]
    a = approvals.approve_standing(standing(plan_doc, h, max_ad_requests_per_run=0, max_list_pages_per_run=2))
    FixtureHttpClient.log.clear()
    assert main([*argv, "--approve-network", "--standing", h]) == 0
    assert len(site_gets()) == 2 and [u["approval_id"] for u in used()] == [a["approval_id"]]


def test_standing_never_takes_plan(panel):
    argv, _, h = panel
    with pytest.raises(SystemExit, match="never takes --plan"):
        main([*argv, "--plan", "--standing", h])
