"""fetch-ads --ads-file PATH: an explicit list of ad ids, for a targeted fetch.

Only ads already known from observations (never an arbitrary URL), deduped; any id it cannot resolve
refuses the run with the count. The file lives under DATA or STATE. The plan signs the list's count and the
sha256 of its sorted keys, and the card shows both; --max-fetches is the cap. It is fetched like any run:
robots, pacing, the breaker and the challenge stop all apply; each listing's fetch_reason is "manual".
Synthetic fixtures only; offline."""

import hashlib
import json

import pytest
from conftest import FIXTURES
from test_approvals import networked, operator_key  # noqa: F401 - fixtures

from scrape_harness import approvals, store
from scrape_harness.cli import main
from scrape_harness.drivers.fixture import FixtureBackend, FixtureHttpClient

FIX = ["--driver", "fixture", "--fixtures", str(FIXTURES), "--max-tasks-per-minute", "6000",
       "--approve-politeness-override"]  # fmt: skip
SITE = "example.invalid"


@pytest.fixture
def observed(data_dir):
    assert main(["crawl-lists", "--subcategory", "widgets", "--stride", "2", "--start", "1", *FIX]) == 0
    ids = sorted({o["ad_id"] for o in store.read("observations")})
    assert len(ids) >= 3
    return data_dir, ids


def ads_file(root, lines, name="ads.txt"):
    p = root / name
    p.write_text("\n".join(lines) + "\n")
    return str(p)


def dry(capsys, *args):
    capsys.readouterr()
    assert main(["fetch-ads", *args, "--dry-run"]) == 0
    return [json.loads(x) for x in capsys.readouterr().out.splitlines()]


def digest(ids):
    return "sha256:" + hashlib.sha256("\n".join(f"{SITE}\t{i}" for i in sorted(ids)).encode()).hexdigest()


def test_the_named_ads_are_exactly_the_list_deduped(observed, capsys):
    data, ids = observed
    f = ads_file(data, [ids[1], "# a comment", ids[0], "", ids[1]])
    rows = dry(capsys, "--ads-file", f)
    assert sorted(r["ad_id"] for r in rows) == sorted([ids[0], ids[1]])
    assert {r["reason"] for r in rows} == {"manual"}


def test_an_unknown_id_refuses_the_run_with_the_count(observed):
    data, ids = observed
    f = ads_file(data, [ids[0], "9999991", "9999992"])
    with pytest.raises(SystemExit, match="2 of 3"):
        main(["fetch-ads", "--ads-file", f, "--dry-run"])


def test_a_url_is_not_an_id(observed):
    data, ids = observed
    f = ads_file(data, [f"https://www.{SITE}/listings/widgets/sample-region/x-{ids[0]}"])
    with pytest.raises(SystemExit, match="1 of 1"):
        main(["fetch-ads", "--ads-file", f, "--dry-run"])


def test_the_file_must_live_under_data_or_state(observed, tmp_path):
    _, ids = observed
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    with pytest.raises(SystemExit, match="under DATA or STATE"):
        main(["fetch-ads", "--ads-file", ads_file(outside, ids[:1]), "--dry-run"])


@pytest.mark.parametrize("extra", [["--sample", "2", "--seed", "1"], ["--select", "recruit", "--sample", "2",
                                   "--seed", "1"]])  # fmt: skip
def test_it_never_combines_with_a_sample(observed, extra):
    data, ids = observed
    with pytest.raises(SystemExit, match="--ads-file"):
        main(["fetch-ads", "--ads-file", ads_file(data, ids[:1]), *extra, "--dry-run"])


def test_the_cap_is_max_fetches(observed):
    data, ids = observed
    with pytest.raises(SystemExit, match="--max-fetches"):
        main(["fetch-ads", "--ads-file", ads_file(data, ids[:3]), "--max-fetches", "2", "--dry-run"])


def test_the_plan_signs_the_count_and_digest_and_the_card_shows_them(observed, capsys):
    data, ids = observed
    capsys.readouterr()
    assert main(["fetch-ads", "--ads-file", ads_file(data, ids[:2]), "--plan", "--driver", "browser"]) == 0
    out, err = capsys.readouterr()
    p = json.loads(out)
    assert p["plan"]["named"] == {"count": 2, "digest": digest(ids[:2])}
    assert {r for r, _ in p["plan"]["ads"]} == {"manual"} and len(p["plan"]["ads"]) == 2
    assert "named list: 2 ads" in err and digest(ids[:2])[:19] in err
    capsys.readouterr()
    assert (
        main(["fetch-ads", "--ads-file", ads_file(data, ids[:3], "b.txt"), "--plan", "--driver", "browser"])
        == 0
    )
    assert json.loads(capsys.readouterr().out)["plan_hash"] != p["plan_hash"]  # another list, another hash
    capsys.readouterr()
    assert main(["fetch-ads", "--ads-file", ads_file(data, list(reversed(ids[:2])), "c.txt"), "--plan",
                 "--driver", "browser"]) == 0  # fmt: skip
    assert json.loads(capsys.readouterr().out)["plan_hash"] == p["plan_hash"]  # order-free: the same list


def test_a_named_run_fetches_them_even_when_already_fetched(observed):
    data, ids = observed
    f = ads_file(data, ids[:2])
    for _ in range(2):  # a targeted revisit is the point: no 'already fetched' refusal
        assert main(["fetch-ads", "--ads-file", f, *FIX]) == 0
    runs = [json.loads(p.read_text()) for p in sorted((data / "runs").glob("*fetch-ads*.json"))]
    assert [r["requests"]["ad_pages"] for r in runs] == [2, 2]
    assert runs[-1]["ads"]["named"] == {"count": 2, "digest": digest(ids[:2])}
    manual = [x for x in store.read("listings") if x["fetch_reason"] == "manual"]
    assert len(manual) == 4 and {x["ad_id"] for x in manual} == set(ids[:2])


def test_an_approved_named_list_runs_and_another_list_is_refused(networked, capsys, monkeypatch):  # noqa: F811
    """The gate: a networked named run consumes the approval of exactly its list; a changed list is refused."""
    monkeypatch.setattr(FixtureBackend, "network", False)  # the list crawl is not what is under test
    assert main(["crawl-lists", "--subcategory", "widgets", "--stride", "2", "--start", "1", *FIX]) == 0
    monkeypatch.setattr(FixtureBackend, "network", True)
    ids = sorted({o["ad_id"] for o in store.read("observations")})
    f = ads_file(networked, ids[:2])
    capsys.readouterr()
    assert main(["fetch-ads", "--ads-file", f, *FIX, "--plan"]) == 0
    assert main(["approve", json.loads(capsys.readouterr().out)["plan_hash"]]) == 0
    FixtureHttpClient.log.clear()
    other = ads_file(networked, ids[:3], "other.txt")
    assert main(["fetch-ads", "--ads-file", other, *FIX, "--approve-network"]) == approvals.EXIT_UNAPPROVED
    assert [u for u in FixtureHttpClient.log if "robots" not in u] == []  # the unsigned list sent nothing
    assert main(["fetch-ads", "--ads-file", f, *FIX, "--approve-network"]) == 0
    assert len([u for u in FixtureHttpClient.log if "robots" not in u]) == 2
