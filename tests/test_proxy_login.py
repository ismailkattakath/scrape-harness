"""The proxy login is read through `secret exec` (Keychain items, by name). When that read fails (a locked
Keychain, a missing item) no connection is ever attempted, so it is NOT an egress fault (operator decision
2026-12-04): the stop says what failed, by item names only, sends 0 trace requests and never retries; and the
same read runs OFFLINE in `<cli> preflight` and before a `--plan` is saved, so no Touch ID is spent on a plan
whose run cannot start. Exit 8 as before."""

import dataclasses
import json
import sys

import pytest
from conftest import FIXTURES, LIST
from example_site.source import ExampleSite
from test_egress import FAST, networked_fixture  # noqa: F401 - fixture

from scrape_harness import crawl, egress, pipeline, preflight, proxy, runlog
from scrape_harness.cli import main

USER_ITEM, PASS_ITEM = "test:proxy:user", "test:proxy:password"
VALUE = "s3cr3t-value-never-shown"


def secret_cli(tmp_path, missing=()):
    """A fake `secret exec K=<item> ... -- cmd`: it serves every item but those in `missing`, and fails (exit 1,
    a value-looking string on stderr that must never reach a message) when asked for a missing one."""
    p = tmp_path / f"secret-{len(missing)}"
    p.write_text(
        f"#!{sys.executable}\nimport os, sys\nargs = sys.argv[2:]; i = args.index('--')\n"
        "pairs = [a.split('=', 1) for a in args[:i]]\n"
        f"if any(v in {list(missing)!r} for _, v in pairs):\n"
        f"    sys.stderr.write('no Keychain item ' + {VALUE!r}); sys.exit(1)\n"
        f"os.execvpe(args[i + 1], args[i + 1:], dict(os.environ, **{{k: {VALUE!r} for k, _ in pairs}}))\n"
    )
    p.chmod(0o755)
    return p


@pytest.fixture
def proxied(monkeypatch, tmp_path):
    """[crawl.proxy] with one URL (nothing listens: no test here may connect) and one shared login."""
    real = pipeline.current()
    cfg = {"url": "http://127.0.0.1:19", "user_secret": USER_ITEM, "password_secret": PASS_ITEM}
    monkeypatch.setattr(pipeline, "current", lambda: dataclasses.replace(real, proxy=cfg))
    monkeypatch.setenv("EX_EGRESS_TRACE_URL", "http://trace.invalid/cdn-cgi/trace")
    proxy._CACHE.clear()
    yield
    proxy._CACHE.clear()
    runlog._SECRETS.clear()


@pytest.fixture
def locked(proxied, monkeypatch, tmp_path):
    monkeypatch.setenv("EX_SECRET_CLI", str(secret_cli(tmp_path, missing=(USER_ITEM, PASS_ITEM))))


@pytest.fixture
def unlocked(proxied, monkeypatch, tmp_path):
    monkeypatch.setenv("EX_SECRET_CLI", str(secret_cli(tmp_path)))


@pytest.fixture
def no_sleep(monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(egress, "SLEEP", waits.append)
    return waits


# ── ask 1: the stop names the cause ─────────────────────────────────────────────────────────────────────


def test_an_unreadable_login_is_refused_with_its_cause_and_no_retry(locked, no_sleep):
    with pytest.raises(egress.EgressRefused) as e:
        egress.preflight()
    msg = str(e.value)
    assert msg.startswith("proxy credentials unreadable:") and USER_ITEM in msg and PASS_ITEM in msg
    assert VALUE not in msg and "egress preflight failed" not in msg  # not dressed as a network fault
    assert e.value.attempts == 0 and e.value.cause == "proxy_credentials" and no_sleep == []


def test_one_missing_item_is_named_alone(proxied, monkeypatch, tmp_path, no_sleep):
    monkeypatch.setenv("EX_SECRET_CLI", str(secret_cli(tmp_path, missing=(PASS_ITEM,))))
    with pytest.raises(egress.EgressRefused) as e:
        egress.preflight()
    assert f"'{PASS_ITEM}'" in str(e.value) and f"'{USER_ITEM}'" not in str(e.value)
    assert proxy.login_items() == {USER_ITEM: None, PASS_ITEM: proxy.login_items()[PASS_ITEM]}
    assert proxy.login_items()[PASS_ITEM]


def test_a_run_with_an_unreadable_login_stops_exit_8_having_sent_nothing(
    locked,
    data_dir,
    networked_fixture,  # noqa: F811
    no_sleep,
):
    job = crawl.Run.new("crawl-lists", "http", "example.invalid")
    with pytest.raises(crawl.Stop) as e:
        crawl.run(job, ExampleSite(), lambda m, r: None, FAST,
                  [{"url": f"{LIST}?page=1", "kind": "list", "meta": {}}], networked_fixture)  # fmt: skip
    assert e.value.code == crawl.EXIT_EGRESS == 8 and "proxy credentials unreadable" in str(e.value)
    doc = crawl.Run.load(job.doc["run_id"]).doc
    assert doc["requests"]["egress_trace"] == 0 and doc["status"] == "stopped"
    log = (crawl.store.runs_dir() / f"{crawl.store.safe_name(job.doc['run_id'])}.log.jsonl").read_text()
    assert "REFUSED (proxy credentials unreadable)" in log and "not the home country" not in log
    assert '"reason": "proxy_credentials"' in log and VALUE not in log


# ── ask 2: checked offline, before a plan is approved ──────────────────────────────────────────────────


def login_rows(d: dict) -> dict:
    return {r["name"]: r["status"] for r in d["checks"] if r["kind"] == "proxy_login"}


def test_preflight_reads_each_item_offline_and_exits_2_naming_the_missing_one(
    proxied, monkeypatch, tmp_path, data_dir, capsys
):
    monkeypatch.setenv("EX_SECRET_CLI", str(secret_cli(tmp_path, missing=(USER_ITEM,))))
    d = preflight.check("crawl-lists", ["--subcategory", "widgets"])
    assert login_rows(d) == {USER_ITEM: "missing", PASS_ITEM: "ok"} and VALUE not in json.dumps(d)
    assert not d["ok"] and USER_ITEM in d["missing"] and PASS_ITEM not in d["missing"]
    capsys.readouterr()
    assert main(["preflight", "crawl-lists", "--subcategory", "widgets"]) == preflight.EXIT_MISSING == 2
    assert USER_ITEM in capsys.readouterr().out


def test_preflight_passes_a_readable_login(unlocked, data_dir):
    d = preflight.check("crawl-lists", ["--subcategory", "widgets"])
    assert login_rows(d) == {USER_ITEM: "ok", PASS_ITEM: "ok"}


def test_an_offline_command_does_not_read_the_login(locked, data_dir):
    assert not [r for r in preflight.check("reparse")["checks"] if r["kind"] == "proxy_login"]


PLAN = ["crawl-lists", "--subcategory", "widgets", "--page-count", "3", "--driver", "browser", "--plan"]


def test_a_plan_whose_run_could_not_read_its_login_is_not_saved(locked, data_dir, capsys):
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        main(PLAN)
    out, err = capsys.readouterr()
    assert e.value.code == 2 and out == "" and "approve" not in err and USER_ITEM in err


def test_a_plan_with_a_readable_login_is_saved(unlocked, data_dir, capsys):
    capsys.readouterr()
    assert main(PLAN) == 0
    assert json.loads(capsys.readouterr().out)["plan"]["proxy"] == "http://127.0.0.1:19"


def test_no_proxy_configured_reads_nothing(data_dir, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("EX_SECRET_CLI", str(secret_cli(tmp_path, missing=(USER_ITEM, PASS_ITEM))))
    assert proxy.login_items() == {}
    assert main(PLAN) == 0
    assert FIXTURES  # the fixture site's conftest is loaded
