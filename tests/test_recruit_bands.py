"""fetch-ads --sample (and --select recruit) --pages LO..HI: draw only from ads whose sighting's list page lies in
a band; exactly N, or the shortfall said and recorded; the band signed into the plan and shown on the card.
And --stratify depth refuses when no candidate has a list page count (a census walk records none), instead
of silently collapsing to one stratum. Synthetic observations only (test_sampling.candidates)."""

import json

import pytest
from test_sampling import candidates

from scrape_harness import store
from scrape_harness.cli import main
from scrape_harness.drivers.fixture import FixtureHttpClient

PAGE = {o["ad_id"]: o["list"]["page"] for _, o in candidates()}


@pytest.fixture
def observed(data_dir):
    store.append("observations", [c[1] for c in candidates()])
    FixtureHttpClient.log.clear()
    return data_dir


@pytest.fixture
def census(data_dir):
    """The same ads as a census walk records them: no list page count."""
    obs = [c[1] for c in candidates()]
    for o in obs:
        o["list"]["page_count"] = None
    store.append("observations", obs)
    return data_dir


def dry(capsys, *args):
    capsys.readouterr()
    assert main(["fetch-ads", *args, "--dry-run"]) == 0
    out, err = capsys.readouterr()
    rows = [json.loads(x) for x in out.splitlines()]
    return rows[:-1], rows[-1], err


RECRUIT = ["--select", "recruit", "--seed", "4", "--subcategories", "widgets"]


def test_a_band_limits_the_draw_to_its_list_pages(observed, capsys):
    picks, summary, _ = dry(capsys, *RECRUIT, "--sample", "10", "--pages", "61..120")
    assert len(picks) == 10 and summary["sampled"] == 10
    assert all(61 <= PAGE[p["ad_id"]] <= 120 for p in picks)
    again, _, _ = dry(capsys, *RECRUIT, "--sample", "10", "--pages", "61..120")
    assert [p["ad_id"] for p in again] == [p["ad_id"] for p in picks]  # seeded: the same draw


def test_bands_are_a_union_and_order_free(observed, capsys):
    a, _, _ = dry(capsys, *RECRUIT, "--sample", "30", "--pages", "61..120", "--pages", "300..330")
    b, _, _ = dry(capsys, *RECRUIT, "--sample", "30", "--pages", "300..330", "--pages", "61..120")
    assert [p["ad_id"] for p in a] == [p["ad_id"] for p in b]
    pages = [PAGE[p["ad_id"]] for p in a]
    assert all(61 <= x <= 120 or 300 <= x <= 330 for x in pages)
    assert any(x <= 120 for x in pages) and any(x >= 300 for x in pages)


def test_a_short_band_gives_what_it_has_and_says_the_shortfall(observed, capsys):
    in_band = sum(
        1 for _, o in candidates() if o["list"]["subcategory"] == "widgets" and 61 <= o["list"]["page"] <= 120
    )
    picks, summary, err = dry(capsys, *RECRUIT, "--sample", "500", "--pages", "61..120")
    assert len(picks) == in_band < 500
    assert f"shortfall: {500 - in_band}" in err and "61..120" in err


def test_the_band_is_signed_into_the_plan_and_shown_on_the_card(observed, capsys):
    capsys.readouterr()
    args = [*RECRUIT, "--sample", "10", "--pages", "61..120", "--plan", "--driver", "browser",
            "--max-tasks-per-minute", "7"]  # fmt: skip
    assert main(["fetch-ads", *args]) == 0
    out, err = capsys.readouterr()
    design = json.loads(out)["plan"]["sample"]
    assert design["pages"] == [[61, 120]] and design["population"] >= 10 and "shortfall" not in design
    assert "list pages 61..120" in err
    capsys.readouterr()
    assert main(["fetch-ads", *[a if a != "61..120" else "61..121" for a in args]]) == 0
    assert (
        json.loads(capsys.readouterr().out)["plan_hash"] != json.loads(out)["plan_hash"]
    )  # another band, another hash


def test_no_band_leaves_the_design_unchanged(observed, capsys):
    capsys.readouterr()
    assert main(["fetch-ads", *RECRUIT, "--sample", "10", "--plan", "--driver", "browser"]) == 0
    design = json.loads(capsys.readouterr().out)["plan"]["sample"]
    assert not {"pages", "population", "shortfall"} & set(design)


@pytest.mark.parametrize("bad", ["61-120", "120..61", "0..5", "a..b", "61.."])
def test_a_malformed_band_is_refused(observed, bad):
    with pytest.raises(SystemExit):
        main(["fetch-ads", *RECRUIT, "--sample", "10", "--pages", bad, "--dry-run"])


def test_a_band_needs_a_sample(observed):
    with pytest.raises(SystemExit, match="--pages needs --sample"):
        main(["fetch-ads", "--pages", "61..120", "--dry-run"])


def test_depth_strata_refuse_when_no_candidate_has_a_page_count(census, capsys):
    with pytest.raises(SystemExit, match="--stratify none"):
        main(["fetch-ads", *RECRUIT, "--sample", "10", "--pages", "61..120", "--dry-run"])
    picks, summary, _ = dry(capsys, *RECRUIT, "--sample", "10", "--pages", "61..120", "--stratify", "none")
    assert len(picks) == 10 and {p["decile"] for p in picks} == {None}
    assert [s["subcategory"] for s in summary["strata"]] == ["widgets"]  # one stratum per subcategory


def test_stratify_none_on_a_counted_pool_is_one_stratum_per_subcategory(observed, capsys):
    picks, summary, _ = dry(capsys, *RECRUIT, "--sample", "10", "--stratify", "none")
    assert len(picks) == 10 and {p["decile"] for p in picks} == {None} and len(summary["strata"]) == 1
