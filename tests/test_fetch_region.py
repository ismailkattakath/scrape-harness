"""fetch-ads --region R (default: the consumer's default_region) on EVERY selection lane.

An ad is in region R when its candidate sighting's crawl run record says list.region == R; a sighting whose
crawl has no run record or no list.region (legacy) counts as the default region. Region A = the fixture
crawl (sample-region) and legacy rows; region B = a crawl recorded with list.region "other-region".
Proof: 0 region-B ads at the default region, in the new and revisit lanes, --select recruit and --sample."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from test_admit import fix, world  # noqa: F401 - fixtures
from test_fresh_gate import card_obs, crawled

from scrape_harness import cli, crawl, store
from scrape_harness.cli import main

NOW = datetime.now(UTC)
ISO = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
B_IDS = {f"{9000000 + i}" for i in range(5)}  # region B (other-region)
A_LEGACY = {f"{9000000 + i}" for i in range(10, 13)}  # no crawl_id: legacy = the default region


def region_b_crawl(data_dir) -> str:
    """A good crawl recorded in region B: a real fixture crawl (region A), copied with list.region other-region."""
    crawled()  # region A: a real fixture crawl, recorded with list.region = sample-region
    (doc_a,) = [d for d in crawl.run_docs() if d["command"] == "crawl-lists"]
    assert doc_a["list"]["region"] == "sample-region"
    doc_b = json.loads(json.dumps(doc_a))
    doc_b["run_id"] = doc_a["run_id"][:-6] + "bbbbbb"
    doc_b["list"]["region"] = "other-region"
    (data_dir / "runs" / f"{store.safe_name(doc_b['run_id'])}.json").write_text(json.dumps(doc_b))
    return doc_b["run_id"]


@pytest.fixture
def two_regions(data_dir):
    rb = region_b_crawl(data_dir)
    seen = ISO(NOW - timedelta(minutes=5))
    store.append("observations", [card_obs(i, seen, crawl_id=rb) for i in range(5)])
    store.append("observations", [card_obs(i, seen) for i in range(10, 13)])
    return rb


def ids(rows):
    return {r["ad_id"] for r in rows if "ad_id" in r}


def dry(capsys, *args):
    capsys.readouterr()
    assert main(["fetch-ads", *args, "--dry-run"]) == 0
    return [json.loads(x) for x in capsys.readouterr().out.splitlines()]


def test_the_default_region_selects_no_region_b_ad_in_the_new_lane(two_regions, capsys):
    got = ids(dry(capsys, "--max-fetches", "100"))
    assert got and not got & B_IDS
    assert got >= A_LEGACY  # legacy rows count as the default region


def test_another_region_selects_only_its_ads(two_regions, capsys):
    assert ids(dry(capsys, "--max-fetches", "100", "--region", "other-region")) == B_IDS


@pytest.mark.parametrize("lane", [["--select", "recruit", "--sample", "50", "--seed", "1"],
                                  ["--sample", "50", "--seed", "1"]])  # fmt: skip
def test_recruit_and_sample_draw_no_region_b_ad(two_regions, capsys, lane):
    got = ids(dry(capsys, *lane))
    assert got and not got & B_IDS


def test_the_revisit_lane_takes_no_region_b_ad(two_regions, capsys):
    """card_changed for one region-A (legacy) ad and one region-B ad: only A's revisit is selected."""
    old, mid = ISO(NOW - timedelta(hours=2)), ISO(NOW - timedelta(hours=1))
    a, b = "9000010", "9000000"
    for ad, crawl_id in ((a, None), (b, two_regions)):
        i = int(ad) - 9000000
        before = card_obs(i, old, crawl_id=crawl_id)
        store.append("observations", [before])
        store.append("listings", [{"schema": "listing.v1", "ad_id": ad, "fetched_at": mid, "fetch_reason": "new",
                                   "source": {"site": before["site"], "url": before["ad_url"]},
                                   "content": {"title": "t", "description": "d"}, "location": {}}])  # fmt: skip
        after = card_obs(i, ISO(NOW - timedelta(minutes=1)), crawl_id=crawl_id) | {
            "card_hash": "sha256:changed"
        }
        store.append("observations", [after])
    rows = dry(capsys, "--max-fetches", "100")
    revisit = {r["ad_id"] for r in rows if r.get("reason") == "card_changed"}
    assert revisit == {a}


def test_the_region_is_signed_into_the_plan_and_on_the_card(two_regions, capsys):
    capsys.readouterr()
    assert main(["fetch-ads", "--driver", "browser", "--plan"]) == 0
    out, err = capsys.readouterr()
    p = json.loads(out)
    assert p["plan"]["region"] == "sample-region" and "region sample-region" in err
    capsys.readouterr()
    assert main(["fetch-ads", "--driver", "browser", "--plan", "--region", "other-region"]) == 0
    q = json.loads(capsys.readouterr().out)
    assert q["plan"]["region"] == "other-region" and q["plan_hash"] != p["plan_hash"]


def test_the_refresh_bounds_sign_the_fetch_steps_region(data_dir, capsys):
    capsys.readouterr()
    assert main(["refresh", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["bounds"]["region"] == "sample-region"


def test_a_named_ad_only_ever_seen_in_another_region_is_refused(two_regions):
    f = store.data_dir() / "ads.txt"
    f.write_text("9000000\n9000010\n")
    with pytest.raises(SystemExit, match="1 of 2 .*other region"):
        main(["fetch-ads", "--ads-file", str(f), "--dry-run"])
    b_only = store.data_dir() / "b.txt"
    b_only.write_text("9000000\n")
    assert main(["fetch-ads", "--ads-file", str(b_only), "--dry-run", "--region", "other-region"]) == 0


def test_the_pool_reports_how_many_it_left_to_other_regions(two_regions):
    recs = cli._records()
    pol = cli.policy.from_args(cli.parser().parse_args(["fetch-ads"]))
    cands, excluded, _ = cli.fetch_pool(recs, pol, ISO(NOW), region="sample-region")
    assert not {c["obs"]["ad_id"] for c in cands} & B_IDS
    assert excluded["other_region"] == len(B_IDS)


def test_a_supersede_admits_no_ad_whose_latest_sighting_is_in_another_region(world, data_dir, capsys):  # noqa: F811
    """The old run (made before regions: the default region) queued c; c's latest sighting is now region B."""
    c = world["ads"][2]
    rb = region_b_crawl(data_dir)
    store.append("observations", [card_obs(2, ISO(datetime.now(UTC)), crawl_id=rb)])
    capsys.readouterr()
    assert main(["fetch-ads", "--supersede", world["old"], "--dry-run", *fix(world["fx"])]) == 0
    out = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert c["ad_url"] not in [x.get("url") for x in out]
    assert main(["fetch-ads", "--supersede", world["old"], "--plan", "--driver", "browser"]) == 0
    assert json.loads(capsys.readouterr().out)["planned"] == 0  # c was the one admissible ad: nothing to plan
