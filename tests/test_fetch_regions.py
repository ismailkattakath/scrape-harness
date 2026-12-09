"""One fetch budget across several regions (fetch-ads --region repeated): the new lane is split in proportion to
each region's ELIGIBLE new candidates (largest remainder, ties by region name), then by subcategory inside each
region as before; the revisit lane is pooled under the one rho cap. One region plans exactly as before.
Signed as `regions` (sorted) for several, `region` for one; the card shows the per-region split."""

import json
from datetime import UTC, datetime

import pytest
from test_fetch_region import B_IDS, two_regions  # noqa: F401 - fixture
from test_fresh_gate import card_obs

from scrape_harness import cli, plan, policy
from scrape_harness.cli import main

POL = policy.DEFAULT
SEEN = "2026-12-03T10:00:00Z"


def cands(spec: dict, reason="new"):
    """{region: n} -> n candidates per region, distinct ads, one subcategory."""
    out, i = [], 0
    for r, n in spec.items():
        for _ in range(n):
            out.append({"reason": reason, "obs": card_obs(i, SEEN), "fetched_at": None, "region": r})
            i += 1
    return out


def split(picks, pool):
    return cli.region_alloc(picks, pool)


@pytest.mark.parametrize(
    "spec, budget, want",
    [
        ({"a": 30, "b": 10}, 20, {"a": 15, "b": 5}),  # in proportion: 20 x 30/40, 20 x 10/40
        ({"a": 5, "b": 5}, 3, {"a": 2, "b": 1}),  # 1.5 / 1.5: the tie goes to the first name
        ({"b": 5, "a": 5}, 3, {"a": 2, "b": 1}),  # ... whatever the pool's order
        ({"a": 3, "b": 40}, 100, {"a": 3, "b": 40}),  # more budget than ads: all of both
        ({"a": 12}, 5, {"a": 5}),  # one region takes the whole budget
    ],
    ids=["proportional", "tie-by-name", "tie-any-order", "under-budget", "one-region"],
)
def test_the_new_lane_splits_by_largest_remainder(spec, budget, want):
    pool = cands(spec)
    picks, lanes = plan.select_ads(pool, budget, POL)
    assert split(picks, pool) == want and lanes == {"new": sum(want.values()), "revisit": 0}


def test_a_region_with_no_eligible_ads_gets_none_and_the_others_share_the_budget():
    pool = cands({"a": 8, "b": 0, "c": 30})
    picks, _ = plan.select_ads(pool, 19, POL)
    assert split(picks, pool) == {"a": 4, "c": 15}  # 19 x 8/38 = 4.0, 19 x 30/38 = 15.0; b is absent


def test_the_revisit_lane_is_pooled_under_one_cap():
    pool = cands({"a": 10, "b": 10})
    rev = [{"reason": "card_changed", "obs": card_obs(100 + i, SEEN), "fetched_at": "2026-12-01T00:00:00Z",
            "region": "b"} for i in range(9)]  # fmt: skip
    picks, lanes = plan.select_ads(pool + rev, 10, POL)
    assert lanes == {"new": 8, "revisit": 2}  # ceil(0.2 x 10) for both regions together, not per region
    assert split(picks, pool + rev) == {"a": 4, "b": 4}


def test_untagged_candidates_plan_exactly_as_before():
    """A pool with no region tags (one region, or a caller that passes none) is one group: the old split."""
    pool = [{k: v for k, v in c.items() if k != "region"} for c in cands({"a": 7})]
    assert plan.select_ads(pool, 4, POL)[1] == {"new": 4, "revisit": 0}


# ── the CLI: signed, shown, recorded ──────────────────────────────────────────────────────────────────


def dry(capsys, *args):
    capsys.readouterr()
    assert main(["fetch-ads", *args, "--dry-run"]) == 0
    out, err = capsys.readouterr()
    return [json.loads(x) for x in out.splitlines()], err


def test_two_regions_share_one_budget_and_the_card_shows_the_split(two_regions, capsys):  # noqa: F811
    both = ["--region", "sample-region", "--region", "other-region"]
    rows, err = dry(capsys, "--max-fetches", "4", *both)
    got = {r["ad_id"] for r in rows if "ad_id" in r}
    assert len(got) == 4 and got & B_IDS and got - B_IDS  # both regions drew from the one budget
    assert (
        "region other-region, sample-region" in err
        and "new lane by region: other-region 2, sample-region 2" in err
    )


def test_the_plan_signs_the_sorted_region_set(two_regions, capsys, monkeypatch):  # noqa: F811
    # the plan signs as_of to the second: one plan time, or a second boundary moves the hash
    t0 = datetime.now(UTC)
    monkeypatch.setattr(cli, "_now", lambda: t0)
    capsys.readouterr()
    assert main(["fetch-ads", "--driver", "browser", "--plan", "--region", "sample-region",
                 "--region", "other-region"]) == 0  # fmt: skip
    p = json.loads(capsys.readouterr().out)
    assert p["plan"]["regions"] == ["other-region", "sample-region"] and "region" not in p["plan"]
    assert main(["fetch-ads", "--driver", "browser", "--plan", "--region", "other-region",
                 "--region", "sample-region", "--region", "other-region"]) == 0  # fmt: skip
    assert json.loads(capsys.readouterr().out)["plan_hash"] == p["plan_hash"]  # order and repeats: one set
    assert main(["fetch-ads", "--driver", "browser", "--plan"]) == 0
    one = json.loads(capsys.readouterr().out)["plan"]
    assert one["region"] == "sample-region" and "regions" not in one  # the default: one region, as before


def test_a_named_ad_in_any_selected_region_is_accepted(two_regions, data_dir):  # noqa: F811
    f = data_dir / "ads.txt"
    f.write_text("9000000\n9000010\n")  # one region-B ad, one legacy (default region) ad
    assert main(["fetch-ads", "--ads-file", str(f), "--dry-run", "--region", "sample-region",
                 "--region", "other-region"]) == 0  # fmt: skip


def test_a_step_with_several_regions_signs_regions_and_one_signs_region():
    ns = cli.parser().parse_args(["fetch-ads", "--region", "z", "--region", "a"])
    assert cli.region_doc(cli.fetch_regions(ns)) == {"regions": ["a", "z"]}
    one = cli.parser().parse_args(["fetch-ads"])
    assert cli.region_doc(cli.fetch_regions(one)) == {"region": "sample-region"}
