"""A child `<cli>` process (a `run` stage, a `refresh` step) is started with THIS process's import path.

The Nix-built CLI adds its site paths inside the wrapped console script and unsets PYTHONPATH, so a bare
`sys.executable -m scrape_harness.cli` child could not import the harness (2026-12-03: every refresh step
died at import). checks.child-step drives the BUILT CLI; these pin the one helper both paths share."""

import os
import sys

from scrape_harness import refresh, tasks


def test_cli_argv_exports_this_processes_sys_path(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/nonexistent-ambient")
    assert tasks.cli_argv() == [sys.executable, "-m", "scrape_harness.cli"]
    assert os.environ["PYTHONPATH"].split(os.pathsep) == [p for p in sys.path if p]


def test_refresh_steps_and_run_stages_both_use_it(monkeypatch):
    seen = []

    def fake():
        seen.append(1)
        return [sys.executable, "-c", "print('{\"ok\": 1}')"]

    monkeypatch.setattr(tasks, "cli_argv", fake)
    assert refresh._exec(["ignored"]) == (0, [{"ok": 1}])
    stages = tasks.tasks.__code__.co_names
    assert "cli_argv" in stages and seen == [1]
