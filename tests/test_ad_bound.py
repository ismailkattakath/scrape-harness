"""The signed ad bound caps the ad GETs a run SENDS, retries included: an ad page is never retried.

2026-12-03, a refresh's fetch-ads step (bound 300 ad requests, 300 planned ads): three page loads failed in
transit (ERR_TIMED_OUT, ERR_NETWORK_CHANGED x2) and crawlee retried each, so 303 ads GETs were sent: three
real views past what the operator signed. A planned N must mean at most N ad GETs."""

import json
import shutil

from conftest import FIXTURES, LIST

from scrape_harness.cli import main
from scrape_harness.drivers.fixture import FixtureHttpClient

AD = f"{LIST}/red-widget-1000002"


def _flaky_fixtures(tmp_path):
    """The fixture site, with one ad page that is sent and never answered (a transit error, every time)."""
    root = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, root)
    urls = json.loads((root / "urls.json").read_text())
    urls[AD] = {"file": urls[AD], "error": "timeout"}
    (root / "urls.json").write_text(json.dumps(urls))
    return root


def test_a_failed_ad_get_is_not_retried_past_the_planned_count(data_dir, tmp_path):
    fx = _flaky_fixtures(tmp_path)
    fix = ["--driver", "fixture", "--fixtures", str(fx), "--max-tasks-per-minute", "6000",
           "--approve-politeness-override"]  # fmt: skip
    assert main(["crawl-lists", "--subcategory", "widgets", "--stride", "2", "--start", "1", *fix]) == 0
    FixtureHttpClient.log.clear()
    main(["fetch-ads", *fix])
    run = json.loads(sorted((data_dir / "runs").glob("*fetch-ads*.json"))[-1].read_text())
    planned = run["ads"]["lanes"]["new"] + run["ads"]["lanes"]["revisit"]
    assert planned == 3
    sent = [u for u in FixtureHttpClient.log if "/listings/widgets/sample-region/" in u]
    assert sent.count(AD) == 1, f"the failed ad was GET {sent.count(AD)} times"
    assert len(sent) <= planned
    assert run["requests"]["ad_pages"] == len(sent) == run["ads"]["ad_gets"]
