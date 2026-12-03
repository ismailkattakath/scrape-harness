"""`nix run .#bench`: one OFFLINE benchmark of the pipeline on the example consumer's synthetic fixture site.

Two rounds, each `crawl-lists` then `fetch-ads`, through the CLI (each its own process, `--driver fixture`,
so no socket opens). Between them one list card changes (its price), so round 2 has a revisit to plan.
Every number is read from what the CLI itself recorded (run docs, run logs, DATA files); none is estimated:

  peak_rss_bytes          the largest resident set of any CLI child (getrusage RUSAGE_CHILDREN; macOS
                          reports bytes, Linux KiB, normalised to bytes)
  bytes_per_page          bytes of the fixture pages GET (from each run log's request events, sized from the
                          fixture map) / those pages
  results_per_request     records appended to DATA (observations + listings) / site requests (list + ad
                          pages + robots.txt)
  change_rate             round 2's revisit lane (card_changed / stale_7d ads) / the ads its crawl sighted

The result is one bench.v1 object (schemas/bench.v1.schema.json), validated by the CLI's own
`validate bench.v1 -`, printed as JSON. Usage: python -m scrape_harness.bench --cli <path to the CLI>
--pipeline <pipeline.toml> --fixtures <fixture dir> [--rev SHA]. Stdlib only: the CLI does the work.
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = "bench.v1"
CHANGED_PRICE = (">12<", ">13<")  # the one card edit between the rounds (fixtures/list-p1.html)
CRAWL = ["crawl-lists", "--subcategory", "widgets", "--stride", "2", "--start", "1"]


def _rss_bytes() -> int:
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def _lines(p: Path) -> int:
    return sum(1 for _ in p.open()) if p.is_file() else 0


def run(cli: str, pipeline: Path, fixtures: Path, rev: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="bench-") as tmp:
        t = Path(tmp)
        fx = t / "fixtures"
        shutil.copytree(fixtures, fx)
        for p in (fx, *fx.rglob("*")):  # a store path is read-only, and round 2 edits a fixture page
            p.chmod(p.stat().st_mode | 0o200)
        data, state = t / "data", t / "state"
        data.mkdir()
        state.mkdir()
        from_toml = _consumer(pipeline)
        env = {**os.environ, "HOME": str(t), from_toml["data_env"]: str(data), from_toml["state_env"]: str(state),
               "SCRAPE_HARNESS_PIPELINE": str(pipeline), f"{from_toml['env_prefix']}_NO_NOTIFY": "1",
               f"{from_toml['env_prefix']}_NO_CLIPBOARD": "1"}  # fmt: skip
        fix = ["--driver", "fixture", "--fixtures", str(fx), "--max-tasks-per-minute", "6000",
               "--approve-politeness-override"]  # fmt: skip

        def cli_run(argv: list[str]) -> None:
            r = subprocess.run([cli, *argv, *fix], env=env, capture_output=True, text=True, timeout=600)
            if r.returncode != 0:
                raise SystemExit(f"bench: `{' '.join(argv)}` exited {r.returncode}\n{r.stderr[-2000:]}")

        sizes = _fixture_sizes(fx)
        rounds = []
        for n in (1, 2):
            if n == 2:
                # card_changed needs a sighting strictly AFTER the last fetch, at whole-second resolution: on a
                # fast machine round 2's crawl could share round 1's fetch second (CI, 2026-12-03: revisit 0)
                time.sleep(1.05 - (time.time() % 1))
                p1 = fx / "list-p1.html"
                html = p1.read_text()
                assert CHANGED_PRICE[0] in html, "bench: the fixture card to change is gone"
                p1.write_text(html.replace(*CHANGED_PRICE, 1))
            before = {k: _lines(data / f"{k}.jsonl") for k in ("observations", "listings")}
            seen = set((data / "runs").glob("*.json")) if (data / "runs").is_dir() else set()
            cli_run(CRAWL)
            cli_run(["fetch-ads"])
            docs = sorted(set((data / "runs").glob("*.json")) - seen)
            rounds.append(_round(data, docs, before, sizes))
        out = {
            "schema": SCHEMA,
            "rev": rev,
            "measured_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "platform": f"{sys.platform}-{os.uname().machine}",
            "fixture": "examples/example_site on example.invalid (tests/fixtures), --driver fixture: offline",
            "peak_rss_bytes": _rss_bytes(),
            "bytes_per_page": _ratio(sum(r["bytes"] for r in rounds), sum(r["pages"] for r in rounds)),
            "results_per_request": _ratio(
                sum(r["results"] for r in rounds), sum(r["requests"] for r in rounds)
            ),
            "change_rate": _ratio(rounds[1]["revisit"], rounds[1]["sighted"]),
            "rounds": rounds,
        }
        r = subprocess.run([cli, "validate", SCHEMA, "-"], input=json.dumps(out), env=env, capture_output=True,
                           text=True, timeout=120)  # fmt: skip
        if r.returncode != 0:
            raise SystemExit(f"bench: the result is not a valid {SCHEMA}:\n{r.stderr or r.stdout}")
        return out


def _ratio(a: int, b: int) -> float:
    return round(a / b, 4) if b else 0.0


def _consumer(pipeline: Path) -> dict:
    import tomllib

    return tomllib.loads(pipeline.read_text())["consumer"]


def _fixture_sizes(fx: Path) -> dict[str, int]:
    """URL path -> bytes the fixture serves for it (urls.json maps URL -> file or {file: ...})."""
    from urllib.parse import urlsplit

    out = {}
    for url, e in json.loads((fx / "urls.json").read_text()).items():
        f = e if isinstance(e, str) else (e or {}).get("file")
        sp = urlsplit(url.split("#", 1)[0])
        key = sp.path + (f"?{sp.query}" if sp.query else "")
        out[key] = (fx / f).stat().st_size if f and (fx / f).is_file() else 0
    return out


def _round(data: Path, docs: list[Path], before: dict, sizes: dict) -> dict:
    pages = requests = byts = 0
    revisit = 0
    for d in docs:
        doc = json.loads(d.read_text())
        req = doc.get("requests") or {}
        pages += req.get("list_pages", 0) + req.get("ad_pages", 0)
        requests += req.get("list_pages", 0) + req.get("ad_pages", 0) + req.get("robots", 0)
        if doc.get("command") == "fetch-ads":
            revisit += ((doc.get("ads") or {}).get("lanes") or {}).get("revisit", 0)
        log = d.with_name(d.name.removesuffix(".json") + ".log.jsonl")
        for line in log.read_text().splitlines() if log.is_file() else ():
            e = json.loads(line)
            if e.get("event") == "request" and e.get("kind") in ("list", "ad"):
                # the log's path drops the query; a list page's URL is ...?page=N (its event carries `page`)
                q = f"?page={e['page']}" if e.get("kind") == "list" and e.get("page") else ""
                byts += sizes.get(f"{e.get('path')}{q}", 0)
    after = {k: _lines(data / f"{k}.jsonl") for k in ("observations", "listings")}
    new_obs = after["observations"] - before["observations"]
    return {
        "pages": pages,
        "requests": requests,
        "bytes": byts,
        "results": new_obs + after["listings"] - before["listings"],
        "sighted": new_obs,
        "revisit": revisit,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bench", description=(__doc__ or "").split("\n\n", 1)[0])
    ap.add_argument("--cli", required=True)
    ap.add_argument("--pipeline", required=True, type=Path)
    ap.add_argument("--fixtures", required=True, type=Path)
    ap.add_argument("--rev", default="unknown")
    a = ap.parse_args(argv)
    print(json.dumps(run(a.cli, a.pipeline, a.fixtures, a.rev), indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
