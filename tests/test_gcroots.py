"""A refresh run's own store paths are GC roots while it runs, and only then (2026-12-03: a host GC deleted a
running refresh's pipeline source, and its 4th step died with "no such pipeline file").

A stub nix-store records `--add-root <link> --realise <path>` and makes <link> the symlink the real one makes;
the chain is the real five-step refresh of tests/test_refresh.py."""

import json
import os
from pathlib import Path

import pytest
from test_approvals import operator_key  # noqa: F401 - fixture
from test_refresh import approved, chain, state  # noqa: F401 - fixtures

from scrape_harness import refresh
from scrape_harness.cli import main

STORE = "/nix/store/0000000000000000000000000000000a-source"
STUB = """#!/bin/sh
echo "$*" >> "$GCROOT_LOG"
[ "$1" = --add-root ] && [ "$3" = --realise ] && ln -sfn "$4" "$2"
exit "${GCROOT_RC:-0}"
"""


@pytest.fixture
def rooted(tmp_path, monkeypatch):
    """A stub nix-store on PATH; the run's store path is STORE; the stub's calls go to GCROOT_LOG."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "nix-store").write_text(STUB)
    (bin_ / "nix-store").chmod(0o755)
    log = tmp_path / "gcroot.log"
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GCROOT_LOG", str(log))
    monkeypatch.setattr(refresh, "store_paths", lambda: [STORE])
    return log


def roots():
    return sorted(p for p in refresh._dir().glob("*.gcroots/*"))


def watching(monkeypatch, seen):
    """Wrap EXEC: record, at each step, the root links that exist and where they point."""
    real = refresh.EXEC

    def step(argv):
        seen.append([os.readlink(p) for p in roots()])
        return real(argv)

    monkeypatch.setattr(refresh, "EXEC", step)


def test_the_run_is_rooted_while_its_steps_run_and_released_when_it_completes(
    chain,  # noqa: F811
    rooted,
    data_dir,
    capsys,
    monkeypatch,
):
    approved(capsys)
    seen = []
    watching(monkeypatch, seen)
    assert main(["refresh", "--approve-network"]) == 0
    assert seen and all(s == [STORE] for s in seen)  # every step ran under the root
    assert roots() == [] and not list(refresh._dir().glob("*.gcroots"))  # released, dir gone
    run_id = state()["run_id"]
    (call,) = rooted.read_text().splitlines()
    assert call.split()[0] == "--add-root" and call.split()[1].endswith(f"{run_id}.gcroots/0")
    assert call.split()[2:] == ["--realise", STORE]


def test_a_failed_run_releases_and_its_resume_roots_again(chain, rooted, data_dir, capsys, monkeypatch):  # noqa: F811
    approved(capsys)
    monkeypatch.setenv("TEST_EXPORT_FAIL", "1")
    assert main(["refresh", "--approve-network"]) == 1
    assert state()["status"] == "failed" and roots() == []
    monkeypatch.delenv("TEST_EXPORT_FAIL")
    seen = []
    watching(monkeypatch, seen)
    assert main(["refresh", "--approve-network"]) == 0  # the resume: a new process, rooted again
    assert seen == [[STORE]] and roots() == []
    assert len(rooted.read_text().splitlines()) == 2


def test_a_paid_stop_and_a_crash_release_the_root(chain, rooted, data_dir, capsys, monkeypatch):  # noqa: F811
    approved(capsys)
    monkeypatch.setenv("TEST_GEOCODE_PENDING", "5")
    assert main(["refresh", "--approve-network"]) == 3
    assert roots() == []

    from scrape_harness import tasks

    held = []

    def boom(
        *_a, **_k
    ):  # the runner itself crashes mid-chain (doit turns a step's own exception into a failure)
        held.append([os.readlink(p) for p in roots()])
        raise RuntimeError("the runner crashed")

    monkeypatch.setattr(tasks, "run", boom)
    with pytest.raises(RuntimeError):
        main(["refresh", "--approve-network", "--geocode-count", "5"])
    assert held == [[STORE]] and roots() == []  # rooted while it ran; an exception still releases it


def test_a_root_that_cannot_be_added_is_said_and_the_run_goes_on(
    chain,  # noqa: F811
    rooted,
    data_dir,
    capsys,
    monkeypatch,
):
    approved(capsys)
    monkeypatch.setenv("GCROOT_RC", "1")
    assert main(["refresh", "--approve-network"]) == 0
    assert "could not GC-root " + STORE in capsys.readouterr().err


def test_the_plan_alone_roots_nothing(chain, rooted, data_dir, capsys):  # noqa: F811
    capsys.readouterr()
    assert main(["refresh"]) == 10  # no approval: a plan, no step
    assert not rooted.exists()


def test_store_paths_are_the_top_level_store_entries_of_what_the_run_executes(monkeypatch):
    """Undo the suite-wide stub: the real function, on a fake store dir."""
    import importlib

    real = importlib.reload(refresh).store_paths
    store = "/tmp/fake-store"
    monkeypatch.setattr(refresh, "NIX_STORE", store)
    monkeypatch.setattr(refresh.sys, "argv", [f"{store}/abc-cli/bin/.examplesite-wrapped"])
    monkeypatch.setattr(refresh.sys, "executable", f"{store}/def-python/bin/python3.13")

    class P:
        path = Path(f"{store}/ghi-source/pipeline.toml")

    monkeypatch.setattr(refresh.pipeline, "current", lambda: P)
    assert set(real()) >= {f"{store}/abc-cli", f"{store}/def-python", f"{store}/ghi-source"}
    assert all(p.count("/") == store.count("/") + 1 for p in real())
    json.dumps(real())
