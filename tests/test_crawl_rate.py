"""[crawl] max_tasks_per_minute: a consumer's DEFAULT rate (its pipeline.toml, or its site overlay). It is the
default of --max-tasks-per-minute for every networked command and the refresh bounds; an explicit flag wins;
it is signed into plans like any rate; absent = crawl.DEFAULT_RATE (7). Refused at load: <= 0 or > MAX_RATE."""

import json

import pytest
from conftest import ROOT

from scrape_harness import crawl, pipeline
from scrape_harness.cli import main

PIPELINE = ROOT / "pipeline.toml"


def project(tmp_path, monkeypatch, crawl_key: str = "", overlay: str | None = None):
    """The example pipeline with absolute plugin paths, an optional [crawl] line, an optional site overlay."""
    text = PIPELINE.read_text()
    text = text.replace('python_path = ["examples"]', f'python_path = ["{ROOT / "examples"}"]')
    text = text.replace('schema_dirs = ["examples/', f'schema_dirs = ["{ROOT}/examples/')
    if crawl_key:
        text = text.replace("[crawl.refresh]\n", f"[crawl]\n{crawl_key}\n\n[crawl.refresh]\n", 1)
    if overlay is not None:
        text = text.replace("[consumer]\n", "[consumer]\nsite_overlay = true\n", 1)
        site = tmp_path / "site.toml"
        site.write_text(overlay)
        monkeypatch.setenv("EX_SITE_CONFIG", str(site))
    p = (
        tmp_path / f"proj{len(list(tmp_path.glob('proj*')))}" / "pipeline.toml"
    )  # one per call: loads cache by path
    p.parent.mkdir()
    p.write_text(text)
    monkeypatch.setenv("SCRAPE_HARNESS_PIPELINE", str(p))
    return p


def planned(capsys, *extra):
    capsys.readouterr()
    assert main(["crawl-lists", "--subcategory", "widgets", "--driver", "browser", "--plan", *extra]) == 0
    out = json.loads(capsys.readouterr().out)
    return out["plan"]["max_tasks_per_minute"], out["plan_hash"]


def test_absent_the_default_is_seven(data_dir, tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch)
    assert planned(capsys)[0] == crawl.DEFAULT_RATE == 7


def test_the_repo_key_is_the_default_and_a_flag_still_wins(data_dir, tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, "max_tasks_per_minute = 12")
    rate, h12 = planned(capsys)
    assert rate == 12
    assert planned(capsys, "--max-tasks-per-minute", "9")[0] == 9


def test_an_approval_at_seven_never_covers_twelve(data_dir, tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch)
    _, h7 = planned(capsys)
    project(tmp_path, monkeypatch, "max_tasks_per_minute = 12")
    _, h12 = planned(capsys)
    assert h7 != h12  # the rate is in the signed plan


def test_a_site_overlay_may_set_it(data_dir, tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, overlay="[pipeline.crawl]\nmax_tasks_per_minute = 12\n")
    assert planned(capsys)[0] == 12


def test_the_refresh_bounds_take_it(data_dir, tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, "max_tasks_per_minute = 12")
    capsys.readouterr()
    assert main(["refresh", "--dry-run"]) == 0
    bounds = json.loads(capsys.readouterr().out)["bounds"]
    assert bounds["max_rate_per_minute"] == 12


@pytest.mark.parametrize("bad", ["0", "-1", "61", "1000"])
def test_out_of_range_is_refused_at_load(data_dir, tmp_path, monkeypatch, bad):
    project(tmp_path, monkeypatch, f"max_tasks_per_minute = {bad}")
    with pytest.raises((SystemExit, Exception)):
        pipeline.current()


def test_the_schemas_ceiling_is_crawls():
    schema = json.loads((ROOT / "schemas" / "pipeline.v1.schema.json").read_text())
    rate = schema["properties"]["crawl"]["properties"]["max_tasks_per_minute"]
    assert rate["maximum"] == crawl.MAX_RATE and rate["exclusiveMinimum"] == 0
