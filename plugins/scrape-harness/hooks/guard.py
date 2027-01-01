"""Deterministic Claude Code hook gates of the scrape-harness PLUGIN, for any consumer project. Stdlib
only; every rule's names come from the project's pipeline.toml. One file, one entry per event:

  guard.py bash      PreToolUse(Bash)                     network politeness + secret egress
  guard.py write     PreToolUse(Write|Edit|NotebookEdit)  no data in the repo, no forbidden literals
  guard.py subagent  SubagentStop(scrape-harness:analyst)  the answer must validate as finding.v1
  guard.py engineer  SubagentStop(scrape-harness:pipeline-engineer)  the answer must validate as diagnosis.v1
  guard.py session   SessionStart                         task seed from [[stages]] + a status line (context only)
  guard.py watch     plugin monitor (monitors.json)       one line per run transition / new incident (by id)
  guard.py steward   SubagentStop(scrape-harness:run-steward)  keep working while an incident is unacked,
                                                          and the answer must validate as run_report.v1
  guard.py teammate  TeammateIdle (run-steward only)      the same, for an Agent Teams teammate
  guard.py precompact PreCompact                          keep open incident ids in the summary

Every gate FAILS CLOSED: unreadable input or an internal error blocks (exit 2) with a reason,
because a hook that throws and exits non-2 lets the call through.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

# The ONE segmenter, shellseg.py, ships byte-identical in both harness plugins, vendored from
# kattakath/plugin-lib (scrape-harness's `plugin-lib-parity` check). Imported from this file's own directory; if it is missing the
# guard FAILS CLOSED (exit 2), because a guard that crashes with exit 1 lets the tool call through.
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import shellseg
except ImportError as _e:  # pragma: no cover - a broken install
    sys.stderr.write(f"{__name__}: hooks/shellseg.py missing ({_e}); failing closed\n")
    raise SystemExit(2)

DATA_EXT = {".jsonl", ".ndjson", ".csv", ".tsv", ".parquet", ".sqlite", ".db"}
NETWORK = ("none", "site", "paid")
NAME = r"[A-Z][A-Z0-9_]*"
CONSUMER_KEYS = ("cli", "env_prefix", "data_env", "state_env", "state_dirname", "secret_envs", "site_hosts")
# The pipeline.v1 this plugin was built against. The plugin auto-updates from the marketplace while a
# project's harness is pinned, so they can skew: a key this plugin does not know means the PLUGIN is
# older than the harness; a key it needs but cannot find means the HARNESS (or the pipeline) is older.
# Both fail closed with the update to run. A harness test asserts these equal its pipeline.v1 schema.
SCHEMA = "pipeline.v1"
KNOWN_TOP = frozenset(
    {
        "schema",
        "name",
        "consumer",
        "plugins",
        "claude",
        "crawl",
        "groups",
        "stages",
        "utilities",
        "plan_outputs",
        "files",
        "offline_flags",
    }
)
KNOWN_CONSUMER = frozenset(
    {"cli", "env_prefix", "data_env", "state_env", "state_dirname", "default_site", "default_region",
     "approval_key_fingerprint", "secret_envs", "site_hosts", "site_overlay"}
)  # fmt: skip
# A consumer may keep its SITE specifics outside its repo: with [consumer].site_overlay = true, these paths
# come from its site file's [pipeline.*] tables (the harness's own rule and allowlist, pipeline.py): the file
# is $<PREFIX>_SITE_CONFIG, else $<data_env>/config/site.toml. Anything else in that file is the consumer's.
OVERLAY_ALLOWED = {
    "consumer": ("default_site", "default_region", "site_hosts"),
    "plugins": ("sources", "python_path", "schema_dirs"),
    "crawl": ("proxy", "refresh", "max_tasks_per_minute"),
}
SITE_CONFIG_DEFAULT = ("config", "site.toml")  # under the data root
UPDATE_PLUGIN = "update the plugin: `claude plugin marketplace update scrape-harness && claude plugin update scrape-harness@scrape-harness`"
UPDATE_HARNESS = "update the harness: `nix flake update scrape-harness` (or add the key to pipeline.toml)"
# A NANP phone number that is not in the fictional 555-01xx block.
PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?([2-9]\d{2})\)?[\s.-]?(\d{3})[\s.-]?(\d{4})(?!\d)")


def block(reason: str) -> None:
    print(reason, file=sys.stderr)
    raise SystemExit(2)


def ask(reason: str) -> None:
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": reason,
        }
    }
    print(json.dumps(out))
    raise SystemExit(0)


def project_dir() -> Path:
    """The consumer project (Claude Code sets CLAUDE_PROJECT_DIR for plugin hooks too); never the plugin."""
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()


def literals() -> list[str]:
    """Forbidden literals from <PREFIX>_FORBIDDEN_LITERALS: a colon-separated list of files (e.g. the
    identity list and the site-word list, each kept once, outside the repo). Unset: no literal check.
    Set but ANY listed file unreadable: block (a typo must never silently disable the check)."""
    raw = os.environ.get(knob("FORBIDDEN_LITERALS"))
    if not raw:
        return []
    out = []
    for f in raw.split(":"):
        try:
            out += [ln.strip().lower() for ln in Path(f).expanduser().read_text().splitlines() if ln.strip()]
        except OSError as e:
            block(f"blocked: a forbidden-literals file is unreadable ({type(e).__name__}); failing closed")
    return out


def pipeline_file() -> Path:
    return Path(os.environ.get("SCRAPE_HARNESS_PIPELINE") or project_dir() / "pipeline.toml")


_DOC: dict | None = None
_OVERLAY_ERR: str | None = None  # why a declared site overlay could not be read (None: read, or none declared)


def doc() -> dict:
    """pipeline.toml, read once. Stdlib only (the hook runs outside the CLI's environment), so each
    reader below checks exactly the keys it uses and FAILS CLOSED on anything missing or malformed:
    an unreadable pipeline must never mean "no rules"."""
    global _DOC
    if _DOC is None:
        p = pipeline_file()
        try:
            _DOC = tomllib.loads(p.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as e:
            block(
                f"blocked: cannot read the pipeline declaration {p} ({type(e).__name__}: {e}); failing closed"
            )
        skew(_DOC, p)
        overlay(_DOC)
    return _DOC


def overlay_file(d: dict) -> Path | None:
    """The site file of a consumer that declares site_overlay; None when neither env names one."""
    c = d.get("consumer") or {}
    if raw := os.environ.get(f"{c.get('env_prefix')}_SITE_CONFIG"):
        return Path(raw).expanduser()
    if data := os.environ.get(str(c.get("data_env"))):
        return Path(data).expanduser().joinpath(*SITE_CONFIG_DEFAULT)
    return None


def overlay(d: dict) -> None:
    """Merge a declared site overlay's allowlisted [pipeline.*] keys into the pipeline (a table value updates
    the repo's table, anything else replaces it). Unreadable: remembered in _OVERLAY_ERR, so the Bash gate
    refuses what needs the site (network commands, direct HTTP) and nothing else. A key outside the
    allowlist blocks everything, as a broken pipeline does."""
    global _OVERLAY_ERR
    c = d.get("consumer")
    if not isinstance(c, dict) or c.get("site_overlay") is not True:
        return
    p = overlay_file(d)
    if p is None:
        _OVERLAY_ERR = f"neither {c.get('env_prefix')}_SITE_CONFIG nor {c.get('data_env')} is set"
        return
    try:
        ov = tomllib.loads(p.read_text(encoding="utf-8")).get("pipeline", {})
    except (OSError, tomllib.TOMLDecodeError) as e:
        _OVERLAY_ERR = f"the site file {p} is unreadable ({type(e).__name__})"
        return
    for table, keys in ov.items() if isinstance(ov, dict) else [("pipeline", None)]:
        allowed = OVERLAY_ALLOWED.get(table, ())
        if not isinstance(keys, dict) or set(keys) - set(allowed):
            block(
                f"blocked: the site file {p}: [pipeline.{table}] may hold only "
                f"{', '.join(allowed) or 'nothing (not an overlay table)'}; failing closed"
            )
        base = d.setdefault(table, {})
        for k, v in keys.items():
            if isinstance(v, dict) and isinstance(base.get(k), dict):
                base[k] = {**base[k], **v}
            else:
                base[k] = v


def skew(d: dict, p: Path) -> None:
    """Plugin/harness version mismatch, both directions, failing closed."""
    if d.get("schema") != SCHEMA:
        block(
            f"blocked: plugin/harness version mismatch: {p} declares schema {d.get('schema')!r}, this plugin "
            f"knows {SCHEMA!r}; {UPDATE_PLUGIN} (or, if the pipeline is the stray one, fix its `schema`); failing closed"
        )
    unknown = sorted(set(d) - KNOWN_TOP) + sorted(
        f"consumer.{k}"
        for k in set(d.get("consumer") or {}) - KNOWN_CONSUMER
        if isinstance(d.get("consumer"), dict)
    )
    if unknown:
        block(
            f"blocked: plugin/harness version mismatch: {p} has key(s) this plugin does not know "
            f"({', '.join(unknown)}): the plugin is OLDER than the harness; {UPDATE_PLUGIN}; failing closed"
        )


def consumer() -> dict:
    c = doc().get("consumer")
    if not isinstance(c, dict):
        block(f"blocked: {pipeline_file()}: `[consumer]` is missing; failing closed")
    for k in CONSUMER_KEYS:
        v = c.get(k)
        ok = (
            all(isinstance(x, str) and x for x in v)
            if isinstance(v, list)
            else isinstance(v, str) and bool(v)
        ) and (k not in ("secret_envs", "site_hosts") or isinstance(v, list))
        if k in ("env_prefix", "data_env", "state_env"):
            ok = ok and bool(re.fullmatch(NAME, v))
        if k == "secret_envs":
            ok = ok and all(re.fullmatch(NAME, x) for x in v)
        if k == "cli":
            ok = ok and bool(re.fullmatch(r"[a-z][a-z0-9-]*", v))
        if not ok:
            hint = (
                f" (if pipeline.toml is right, the harness is OLDER than this plugin: {UPDATE_HARNESS})"
                if k not in c
                else ""
            )
            block(f"blocked: {pipeline_file()}: consumer.{k} is missing or malformed{hint}; failing closed")
    return c


def knob(name: str) -> str:
    return f"{consumer()['env_prefix']}_{name}"


def cli_prefix() -> str:
    """`<cli> X`, `python -m scrape_harness.cli X`, or `nix run <flake> -- X`."""
    cli = re.escape(consumer()["cli"])
    return rf"(?:(?:^|[\s;&|(])(?:{cli}|python3?\s+-m\s+scrape_harness\.cli)|\bnix\s+run\b[^;&|]*?\s--)"


def network_rules() -> tuple[re.Pattern, dict[str, bool], re.Pattern]:
    """(network-command regex, name -> operator_only, offline-flag regex), from pipeline.toml."""
    p, doc_ = pipeline_file(), doc()
    cmds: dict[str, bool] = {}
    for table in ("stages", "utilities"):
        rows = doc_.get(table)
        if not isinstance(rows, list) or (table == "stages" and not rows):
            block(f"blocked: {p}: `{table}` is missing or not a list of tables; failing closed")
        for c in rows:
            name, net = (c.get("name"), c.get("network")) if isinstance(c, dict) else (None, None)
            if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]*( [a-z][a-z0-9-]*)?", name):
                block(f"blocked: {p}: a {table} entry has no valid `name`; failing closed")
            if net not in NETWORK:
                block(f"blocked: {p}: {name}: `network` must be one of {', '.join(NETWORK)}; failing closed")
            if net != "none":
                cmds[name] = bool(c.get("operator_only", False))
    flags = doc_.get("offline_flags")
    if not isinstance(flags, list) or not all(isinstance(f, str) and f.startswith("--") for f in flags):
        block(f"blocked: {p}: `offline_flags` is missing or not a list of --flags; failing closed")
    names = sorted(cmds, key=len, reverse=True)  # "crawl resume" before any shorter prefix
    alts = "|".join(r"\s+".join(map(re.escape, n.split())) for n in names) or r"(?!)"
    network = re.compile(cli_prefix() + rf"\s+({alts})\b")
    offline = "|".join(r"[ =]".join(map(re.escape, f.split())) + r"(?![\w-])" for f in flags) or r"(?!)"
    return network, cmds, re.compile(offline)


# ── Bash ─────────────────────────────────────────────────────────────────────────────────────


def bash(event: dict) -> None:
    cmd = event["tool_input"]["command"]
    c = consumer()
    cli = c["cli"]
    for name in c["secret_envs"]:
        if re.search(rf"\$\{{?{name}\b", cmd):
            block(
                f"blocked: the command expands ${name}. Only {cli} reads it, from its environment; "
                "never echo, log or pass it on a command line."
            )
    if re.search(r"\bsecret\s+reveal\b", cmd):
        block(
            f"blocked: `secret reveal` prints a secret. Use `secret exec NAME=<item> -- {consumer()['cli']} ...` instead."
        )
    if _OVERLAY_ERR and (re.search(r"\b(curl|wget|http|xh)\b", cmd, re.I) or network_rules()[0].search(cmd)):
        block(
            f"blocked: this project keeps its site specifics in a site file (pipeline.toml site_overlay), and "
            f"{_OVERLAY_ERR}, so the guard cannot tell the site's hosts: network commands and direct HTTP "
            f"clients are refused until it is readable (set {c['env_prefix']}_SITE_CONFIG, or write "
            f"${c['data_env']}/{'/'.join(SITE_CONFIG_DEFAULT)}); failing closed"
        )
    hosts = "|".join(map(re.escape, c["site_hosts"])) or r"(?!)"
    if re.search(rf"\b(curl|wget|http|xh)\b[^|;&]*(?:{hosts})", cmd, re.I):
        block(
            "blocked: direct HTTP to the crawled site. Each GET can count as a view of a real person's page; "
            f"pages are fetched only by `{cli}` through its rate-limited, refetch-ruled driver."
        )
    q = re.escape(cli)
    # `<cli> approve` is NOT gated here: since approvals are signed by the operator's Secure Enclave key
    # through Secretive, the Touch ID prompt is the gate. An agent may invoke it; only a finger completes it.
    if re.search(
        rf"(?:^|[\s;&|(]){q}\s+cooldown\s+clear\b|\bcooldown\s+clear\b.*--approve-operator|--approve-operator\b",
        cmd,
    ):
        ask(
            f"This clears a site cooldown (`{cli} cooldown clear`). That is the operator's decision; approve only if "
            "the operator asked for it, with the reason recorded."
        )
    if re.search(r"--approve-politeness-override\b", cmd):
        ask(
            "This command raises the crawl's concurrency/rate ceiling (--approve-politeness-override). Only the "
            "operator may approve that, for this run."
        )
    network, operator_only, offline_re = network_rules()
    matches = list(network.finditer(cmd))
    # Each networked command is judged on ITS OWN segment: an offline flag elsewhere on the line (`… ; echo
    # --dry-run`) never excuses it. Only ever stricter than a whole-line search: a segment is part of the line.
    unexcused = [x for x in matches if not offline_re.search(segment(cmd, x.start(1)))]
    m = unexcused[0] if unexcused else (matches[0] if matches else None)
    offline = bool(matches) and not unexcused
    # The consumer's refresh app (`nix run .#refresh`, scrape-harness lib.consumerTools) passes
    # --approve-network itself, so no flag is visible here: the app's name is the approval request.
    if refresh_app_runs(cmd, cli, offline_re):
        ask(
            f"This runs the refresh app, which calls `{cli} refresh --approve-network` itself: once the operator has "
            f"signed the plan (`{cli} approve <plan_hash>`), it makes real requests (counted page views / paid API "
            "calls). Approve only if the operator asked for THIS refresh."
        )
    steer = refresh_steer(cmd, m)
    net_ok = rf"--approve-network\b|\b{knob('NETWORK_APPROVED')}=1\b"
    if re.search(net_ok, cmd):
        if steer and not offline:
            ask(
                f"`{cli} {m.group(1)}` run on its own: this project declares [crawl.refresh], so prefer `{cli} refresh` "
                f"(or `nix run .#refresh`), the one bounded chain under one approval. It will make real requests "
                "(counted page views). Approve only if the operator asked for THIS standalone run."
            )
        # However the CLI is reached (wrapper, script, nix run), an approval flag goes to the HUMAN:
        # an agent that adds the flag itself must not thereby approve its own run.
        ask(
            f"This command carries a network approval (--approve-network / {knob('NETWORK_APPROVED')}=1): it will make "
            "real requests (counted page views / paid API calls). Approve only if the operator asked for THIS run."
        )
    if m and operator_only[" ".join(m.group(1).split())]:
        ask(
            f"`{cli} {m.group(1)}` is operator-only (pipeline.toml): it acts on the site directly (e.g. opens the "
            "dedicated browser HEADED to clear a challenge or gate by hand). Only the operator runs this."
        )
    if m and not offline:
        block(
            f"blocked: `{cli} {m.group(1)}` touches the network. Plan it with --dry-run, or ask the operator "
            "and re-run with --approve-network (that run will still ask for confirmation)."
            + (f" For an update of the data, prefer `{cli} refresh` (or `nix run .#refresh`)." if steer else "")
        )


SEGMENT_BREAK = shellseg.NESTED_BREAK  # list/pipe operators, newlines, subshell and $( ` boundaries


def segment(cmd: str, at: int) -> str:
    """The shell segment of `cmd` holding position `at`: from the last break before it to the next one, the
    breaks found on the UNMASKED text (shellseg.py, mask=False): a ; inside quotes still breaks, because a
    quoted `bash -c '…'` script is run, and that can only make a check stricter. Text-only: what a script, alias, function, variable or xargs runs is invisible here."""
    return shellseg.segment(cmd, at, SEGMENT_BREAK, mask=False)


# The consumer's refresh app: `nix run <flake>#refresh`, `#apps.<system>.refresh`, `#packages.<system>.refresh`
# (not `#refresh-x`, not `#<cli> -- refresh`), or its binary `<cli>-refresh` (scrape-harness lib.consumerTools).
REFRESH_APP = r"\bnix\s+run\b[^;&|\n]*?#(?:(?:apps|packages)\.[\w-]+\.)?refresh(?![\w-])"


def refresh_app_runs(cmd: str, cli: str, offline_re: re.Pattern) -> bool:
    """True when some invocation of the refresh app in `cmd` is not offline. Each one is judged on its OWN
    segment (up to the next ; & | or newline): `nix run .#refresh -- --dry-run && nix run .#refresh` runs it."""
    app = re.compile(rf"{REFRESH_APP}|(?:^|[\s;&|(/]){re.escape(cli)}-refresh(?![\w-])")
    for m in app.finditer(cmd):
        seg = re.match(r"[^;&|\n]*", cmd[m.start() :]).group(0)
        if not offline_re.search(seg):
            return True
    return False
# The standalone runs a declared [crawl.refresh] replaces. Not --sample (ADR-0010's own design run), not a
# step that a refresh itself started (--refresh-run), and never `crawl resume` (a different command name).
REFRESH_STEERED = ("crawl-lists", "fetch-ads")


def refresh_steer(cmd: str, m: re.Match | None) -> bool:
    """True: `m` is a standalone crawl-lists / fetch-ads run that `<cli> refresh` should replace."""
    if not m or " ".join(m.group(1).split()) not in REFRESH_STEERED:
        return False
    if re.search(r"--(?:sample|refresh-run)\b", cmd):
        return False
    steps = (doc().get("crawl") or {}).get("refresh")
    return isinstance(steps, dict) and bool(steps.get("steps"))


# ── Write / Edit ─────────────────────────────────────────────────────────────────────────────


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def write(event: dict) -> None:
    ti = event["tool_input"]
    raw = ti.get("file_path") or ti.get("notebook_path")
    if not raw:
        block("blocked: no file path in the tool input")
    path = Path(raw).expanduser().resolve()
    c = consumer()
    state = os.environ.get(c["state_env"]) or str(
        Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / c["state_dirname"]
    )
    if _inside(path, Path(state).expanduser().resolve()):
        block(
            f"blocked: {path} is in the {c['cli']} state folder (browser profile, queues, approvals). Only `{c['cli']}` writes it."
        )
    data = os.environ.get(c["data_env"])
    if data and _inside(path, Path(data).expanduser().resolve()):
        block(
            f"blocked: {path} is in the data folder. Data files are written only by `{c['cli']}`, append-only and "
            "schema-validated; never by hand."
        )
    repo = project_dir()
    if _inside(path, repo):
        rel = path.relative_to(repo)
        if path.suffix.lower() in DATA_EXT or rel.parts[:1] == ("data",):
            block(
                f"blocked: {rel} looks like a data file. No data in this repo; it lives under ${c['data_env']}."
            )
        if path.suffix.lower() == ".html" and rel.parts[:2] != ("tests", "fixtures"):
            block(
                f"blocked: {rel}: HTML in the repo is only allowed as a synthetic test fixture (tests/fixtures/)."
            )
        text = "\n".join(str(ti.get(k, "")) for k in ("content", "new_string", "new_source"))
        low = text.lower()
        hit = next((lit for lit in literals() if lit in low), None)
        if hit:
            block(
                f"blocked: the new text contains a forbidden literal (entry {literals().index(hit) + 1} of "
                f"${knob('FORBIDDEN_LITERALS')}). This repo carries no operator identity."
            )
        for m in PHONE.finditer(text):
            if not (m.group(2) == "555" and m.group(3).startswith("01")):
                block(
                    f"blocked: {rel}: the new text contains a phone-number-shaped string. Use the fictional "
                    "555-01xx block in synthetic fixtures; real numbers never enter the repo."
                )


# ── SubagentStop ─────────────────────────────────────────────────────────────────────────────


def _li() -> list[str]:
    cli = consumer()["cli"]
    if shutil.which(cli):
        return [cli]
    if shutil.which("nix"):
        return ["nix", "run", f"{project_dir()}#default", "--"]
    return []


EXIT_CONTRACT = 2  # the CLI's exit for an object that fails its contract (`<cli> validate`)


def contract_check(event: dict, contract: str) -> tuple[str, str]:
    """("ok" | "invalid" | "skew", why): the agent's final message against `<cli> validate <contract> -`.

    "skew" is ONLY the CLI saying it does not know this contract: an older pinned harness raises
    KeyError("unknown contract '<name>'; known: ...") (contracts._validator), uncaught, so exit 1 with that
    text on stderr. An invalid object exits EXIT_CONTRACT; anything else (prose: a JSON decode error, also
    exit 1) is invalid too, so only the exact skew is let through."""
    msg = event.get("last_assistant_message")
    if not isinstance(msg, str) or not msg.strip():
        return "invalid", (
            f"Your final message must be exactly one JSON object valid against schemas/{contract}.schema.json."
        )
    cli = _li()
    if not cli:  # invalid, not skew: the one retry still applies, so it cannot trap the agent
        return "invalid", (
            f"blocked: cannot validate the agent's output against {contract}: neither "
            f"`{consumer()['cli']}` nor `nix` is on PATH."
        )
    r = subprocess.run([*cli, "validate", contract, "-"], input=msg, capture_output=True, text=True, timeout=120)
    if r.returncode == 0:
        return "ok", ""
    if r.returncode != EXIT_CONTRACT and f"unknown contract '{contract}'" in r.stderr:
        return "skew", (
            f"scrape-harness: this project's harness does not know {contract} yet, so the agent's answer was not "
            f"checked; update the harness: `nix flake update scrape-harness`."
        )
    return "invalid", (
        f"Your output is not a valid {contract} (schemas/{contract}.schema.json). Reply again with ONLY the "
        "corrected JSON object.\n" + (r.stderr or r.stdout)[-1500:]
    )


def allow_with(message: str) -> None:
    """Exit 0 with one line for the operator (never traps the agent)."""
    print(json.dumps({"systemMessage": " ".join(message.split())}))
    raise SystemExit(0)


def contract_gate(event: dict, contract: str, still_invalid: str, hold: str | None = None) -> None:
    """SubagentStop: block (exit 2, stderr = the next instruction) until the answer validates. One retry
    only on a contract failure (stop_hook_active), so a stuck agent cannot loop; `hold` (an unacked
    incident) blocks whatever the retry state. An older harness that lacks the contract: allow, say so."""
    try:
        verdict, why = contract_check(event, contract)
    except (Exception, SystemExit) as e:  # noqa: BLE001 - a timeout, an unrunnable CLI, a broken pipeline:
        # invalid, so the hold below still blocks and anything else gets its one retry (never a trap)
        verdict, why = "invalid", f"could not validate the answer against {contract} ({type(e).__name__}: {e})."
    if hold:
        block(hold + (f"\nAlso: {why}" if verdict == "invalid" else ""))
    if verdict == "skew":
        allow_with(why)
    if verdict == "invalid":
        if event.get("stop_hook_active"):
            print(still_invalid, file=sys.stderr)
            raise SystemExit(0)
        block(why)
    raise SystemExit(0)


def subagent(event: dict) -> None:
    """SubagentStop(scrape-harness:analyst): one finding.v1."""
    # After the one retry, `<cli> findings append` re-validates anyway, so stopping cannot let an invalid
    # record into the register.
    contract_gate(event, "finding.v1", "analyst output still invalid; the caller's `findings append` will reject it.")


def engineer(event: dict) -> None:
    """SubagentStop(scrape-harness:pipeline-engineer): one diagnosis.v1."""
    contract_gate(
        event,
        "diagnosis.v1",
        "pipeline-engineer output still not a valid diagnosis.v1; do not act on it as a diagnosis.",
    )


# ── Incidents: keep the steward on them, and through compaction ─────────────────────────────────


def _unacked_reason() -> str | None:
    try:
        open_ = open_incidents()
    except (
        SystemExit
    ):  # a broken pipeline.toml: the Bash gate already blocks everything; do not trap the agent
        return None
    if not open_:
        return None
    cli = consumer()["cli"]
    ids = ", ".join(f"{r['id']} ({r.get('kind')} in {r.get('stage')})" for r in open_)
    return (
        f"Unacked incident(s): {ids}. Before stopping: read {incidents_file()}, follow the runbook-stop skill, "
        f'report to the operator, then `{cli} incidents ack <id> --note "<what was done or decided>"` for each. '
        "If only the operator can act, ack with a note saying exactly what you asked him for."
    )


def steward(event: dict) -> None:
    """SubagentStop(scrape-harness:run-steward): exit 2 keeps it working (its stderr is the next
    instruction) while any incident is unacked, retry or not; and its answer must be one run_report.v1."""
    contract_gate(
        event,
        "run_report.v1",
        "run-steward output still not a valid run_report.v1; read the run record yourself before reporting.",
        hold=_unacked_reason(),
    )


def teammate(event: dict) -> None:
    """TeammateIdle (no matcher: fires for every teammate): only a teammate named run-steward is kept
    working, by exit 2, while an incident is unacked. An idle teammate has no final answer to check."""
    if event.get("teammate_name") != "run-steward":
        raise SystemExit(0)
    reason = _unacked_reason()
    if reason:
        block(reason)
    raise SystemExit(0)


def precompact(event: dict) -> None:
    """PreCompact: stdout (exit 0) is instructions for the compaction summary: keep open incident ids."""
    try:
        open_ = open_incidents()
    except SystemExit:
        raise SystemExit(0) from None
    if open_:
        print(
            "Preserve verbatim in the summary: these scrape-harness incidents are OPEN (unacked): "
            + "; ".join(
                f"{r['id']} {r.get('kind')} in {r.get('stage')} (run {r.get('run_id')})" for r in open_
            )
            + f". The record is {incidents_file()}."
        )
    raise SystemExit(0)


# ── SessionStart: seed the task list from [[stages]] ─────────────────────────────────────────


def task_seed() -> list[dict]:
    """One task per declared stage, in order, each blocked by the one before. Agents may split, merge,
    fan out or skip them; the stage name stays in the subject so the run card and the task list agree."""
    c, stages = consumer(), doc().get("stages")
    if not isinstance(stages, list) or not stages:
        raise ValueError("`stages` is missing or empty")
    cli, n, out = c["cli"], len(stages), []
    for i, st in enumerate(stages, 1):
        name, net = st.get("name"), st.get("network")
        if not isinstance(name, str) or net not in NETWORK:
            raise ValueError(f"stage {i} has no valid name/network")
        how = (
            f"Networked ({net}): plan it with `{cli} {name} --plan`; the operator approves the plan; then run "
            f"`{cli} {name}`. Never add an approval flag yourself."
            if net != "none"
            else f"Offline: run `{cli} {name}`."
        )
        io = "; ".join(f"{k}: {', '.join(st.get(k) or []) or 'none'}" for k in ("inputs", "outputs"))
        out.append(
            {
                "subject": f"Stage {i}/{n}: {name}",
                "activeForm": f"Running stage {i}/{n} ({name})",
                "description": f"{how} {io}.",
                "blockedBy": [f"Stage {i - 1}/{n}: {stages[i - 2]['name']}"] if i > 1 else [],
            }
        )
    for inc in open_incidents():  # an open incident blocks its stage's task until it is acked
        subject = f"Incident {inc['id']}: {inc.get('kind')} in {inc.get('stage')}"
        out.append(
            {
                "subject": subject,
                "activeForm": f"Handling incident {inc['id']}",
                "description": f"{inc.get('reason')} Follow runbook-stop, report, then `{cli} incidents ack {inc['id']} --note ...`.",
                "blockedBy": [],
            }
        )
        for t in out:
            if t["subject"].endswith(f": {inc.get('stage')}"):
                t["blockedBy"].append(subject)
    return out


def session(event: dict) -> None:
    """SessionStart cannot block; it adds context. A broken pipeline is SAID, never hidden."""
    try:
        seed = task_seed()
    except SystemExit:  # consumer()/doc() block on a broken pipeline: report it instead
        seed = None
    except Exception:  # noqa: BLE001
        seed = None
    if seed is None:
        text = (
            f"scrape-harness: {pipeline_file()} is missing or invalid, so every Bash call is blocked until it "
            "is fixed. Fix pipeline.toml first."
        )
    else:
        try:  # context only: a status that cannot be read is left out, never an error
            status = f" Status now: {status_line()}"
        except (Exception, SystemExit):  # noqa: BLE001
            status = ""
        # Line 1 is prose (instructions, then the status line); everything after the first newline is the
        # seed JSON, which readers parse as such.
        text = (
            "scrape-harness task seed (from pipeline.toml [[stages]]). If the task list is empty, create one "
            "task per entry with TaskCreate (subject, description, activeForm), then set blockedBy as listed. "
            "If TaskCreate is not available (Claude Code leaves the task tools out on newer models unless "
            "CLAUDE_CODE_ENABLE_TODO_TOOLS=1), list the entries as a numbered checklist in your reply instead "
            "and track them there. "
            "You may split, merge, fan out or mark tasks done/skipped as the work requires; keep the "
            f"'Stage i/N: name' prefix so the run card and the task list agree.{status}\n"
            + json.dumps(seed, ensure_ascii=False)
        )
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}))
    raise SystemExit(0)


# ── Monitor: doorbells from STATE/status.json (a plugin monitor runs `run watch`) ──────────────

WATCH_EVERY_S = float(os.environ.get("SCRAPE_HARNESS_WATCH_EVERY", "5"))  # tests use a short tick
RUNG: set = set()  # incident ids the monitor already announced
STALE_S = 600


def status_file() -> Path:
    c = consumer()
    root = os.environ.get(c["state_env"]) or str(
        Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / c["state_dirname"]
    )
    return Path(root).expanduser() / "status.json"


def read_status() -> dict | None:
    """STATE/status.json (status.v1: the latest run), or None when absent or unreadable. The ONE reader:
    the monitor (watch) and the SessionStart status line both use it."""
    try:
        st = json.loads(status_file().read_text())
    except (OSError, ValueError):
        return None
    return st if isinstance(st, dict) else None


STATUS_MAX = 1500  # chars of the SessionStart status line


def _fact(v: object, n: int = 64) -> str:
    """One value for the status line: one line, capped, with any path-shaped token redacted (status.json's
    `log` is an absolute DATA path; a hook never prints one)."""
    s = re.sub(r"(?<![\w.-])[/~]\S*", "<path>", " ".join(str(v).split()))
    return s if len(s) <= n else s[: n - 1] + "…"


def status_line() -> str:
    """Bounded facts for a session's start, from STATE only: the latest run (status.v1), the open incidents
    (id, kind, exit code), and which of them are cooldowns or breaker latches. Names no path and no env value."""
    cli, out = consumer()["cli"], []
    st = read_status()
    if st:
        req = st.get("requests") if isinstance(st.get("requests"), dict) else {}
        sent = sum(v for v in req.values() if isinstance(v, int))
        out.append(
            f"last run {_fact(st.get('run_id'), 96)}: {_fact(st.get('command'))} stage {_fact(st.get('stage'), 16)}, "
            f"{_fact(st.get('status'), 16)} (updated {_fact(st.get('updated_at'), 32)}); {sent} of "
            f"{_fact(st.get('planned'), 12)} planned requests, {_fact(st.get('challenges'), 12)} challenge(s)."
        )
    else:
        out.append("no run recorded yet (STATE/status.json absent or unreadable).")
    open_ = open_incidents()
    if open_:
        out.append(
            f"{len(open_)} open incident(s): "
            + "; ".join(f"{_fact(r.get('id'), 32)} ({_fact(r.get('kind'), 16)}, exit {_fact(r.get('code'), 4)})" for r in open_)
            + "."
        )
        held = [_fact(r.get("id"), 32) for r in open_ if r.get("kind") in ("cooldown", "gone_storm")]
        if held:
            out.append(f"Cooldown/breaker latch among them: {', '.join(held)}.")
    else:
        out.append("no open incidents.")
    out.append(f"Full state: `{cli} cooldown status`, `{cli} breaker status`, `{cli} incidents list --open`.")
    text = " ".join(out)
    return text if len(text) <= STATUS_MAX else text[: STATUS_MAX - 1] + "…"


def incidents_file() -> Path:
    return status_file().parent / "ops" / "incidents.jsonl"


def incident_lines() -> list[dict]:
    try:
        text = incidents_file().read_text()
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue  # the CLI validates on read; a hook only needs the ids
    return out


def open_incidents() -> list[dict]:
    lines = incident_lines()
    acked = {r.get("id") for r in lines if r.get("event") == "acked"}
    return [r for r in lines if r.get("event") == "opened" and r.get("id") not in acked]


def open_stall(st: dict, minutes: int) -> dict | None:
    """The monitor's own incident (incident.v1, same shape the CLI writes): a run with no progress.
    Appended once per run while it stays open."""
    import secrets
    from datetime import UTC, datetime

    if any(r.get("kind") == "stall" and r.get("run_id") == st.get("run_id") for r in open_incidents()):
        return None
    now = datetime.now(UTC)
    rec = {
        "schema": "incident.v1",
        "id": f"INC-{now:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}",
        "event": "opened",
        "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kind": "stall",
        "code": None,
        "run_id": st.get("run_id"),
        "stage": st.get("command"),
        "reason": f"no progress for {minutes} min (status file untouched, run still marked running)",
    }
    f = incidents_file()
    f.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")
    return rec


def doorbell(inc: dict) -> str:
    cli = consumer()["cli"]
    return (
        f"scrape-harness INCIDENT {inc['id']}: {inc.get('kind')} in {inc.get('stage')} (run {inc.get('run_id')}): "
        f"{inc.get('reason')}. Record: {incidents_file()}. Read the runbook-stop skill, report, then "
        f"`{cli} incidents ack {inc['id']} --note \"<what was done>\"`. Create a task 'Incident {inc['id']}' "
        "that blocks the stopped stage's task until it is acked."
    )


def transitions(prev: dict | None, cur: dict | None, now: float) -> list[str]:
    """The doorbell lines for one tick: a new run, a status change, a new challenge, a stale run.
    Each line names the files that hold the truth; the line itself is only a pointer."""
    if not cur:
        return []
    rid, where = cur.get("run_id"), f"status {status_file()}; log {cur.get('log')}"
    head = f"scrape-harness: {cur.get('command')} {cur.get('stage')} ({rid})"
    out = []
    if not prev or prev.get("run_id") != rid:
        out.append(f"{head}: {cur.get('status')}. {where}")
    elif prev.get("status") != cur.get("status"):
        tail = (
            " Read the runbook-stop skill before acting."
            if cur.get("status") in ("stopped", "aborted")
            else ""
        )
        out.append(f"{head}: {prev.get('status')} -> {cur.get('status')}.{tail} {where}")
    if prev and prev.get("run_id") == rid and cur.get("challenges", 0) > prev.get("challenges", 0):
        out.append(f"{head}: challenge #{cur['challenges']}. {where}")
    try:
        from datetime import datetime

        age = now - datetime.fromisoformat(str(cur.get("updated_at")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        age = 0
    was_stale = bool(prev and prev.get("_stale"))
    if cur.get("status") == "running" and age > STALE_S and not was_stale:
        cur["_stale"] = True
        out.append(f"{head}: no progress for {int(age // 60)} min. {where}")
        inc = open_stall(cur, int(age // 60))
        if inc:
            RUNG.add(inc["id"])
            out.append(doorbell(inc))
    elif was_stale and age <= STALE_S:
        cur["_stale"] = False
    else:
        cur["_stale"] = was_stale
    return out


def watch(_event: dict | None = None) -> None:
    """Long-running: print one line per transition, flushed, forever. Never blocks anything."""
    import time

    def current() -> dict | None:
        global _DOC
        _DOC = None  # re-read pipeline.toml each tick: a fix takes effect without a restart
        return read_status()  # SystemExit: consumer()/doc() refused a broken pipeline.toml

    prev, said_broken = None, False
    try:
        prev = current()  # what is already there is not news
        if prev:
            prev["_stale"] = False
        RUNG.update(r.get("id") for r in incident_lines())
    except SystemExit:
        pass
    rung = RUNG
    while True:
        try:
            cur = current()
            said_broken = False
        except SystemExit:
            if not said_broken:
                print(
                    f"scrape-harness: {pipeline_file()} is missing or invalid; watching paused until fixed",
                    flush=True,
                )
                said_broken = True
            time.sleep(WATCH_EVERY_S)
            continue
        for line in transitions(prev, cur, time.time()):
            print(line, flush=True)
        for inc in open_incidents():  # every newly opened incident rings once, by id
            if inc.get("id") not in rung:
                rung.add(inc.get("id"))
                print(doorbell(inc), flush=True)
        prev = cur or prev
        time.sleep(WATCH_EVERY_S)


def main() -> None:
    gates = {
        "bash": bash,
        "write": write,
        "subagent": subagent,
        "engineer": engineer,
        "session": session,
        "steward": steward,
        "teammate": teammate,
        "precompact": precompact,
    }
    if sys.argv[1:2] == ["watch"]:  # the monitor: no stdin event, runs until the session ends
        watch()
    try:
        gate = gates[sys.argv[1]]
        event = json.load(sys.stdin)
        gate(event)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        if sys.argv[1:2] in (["session"], ["steward"], ["teammate"], ["precompact"]):
            # context-only / keep-working gates: an internal error must neither block compaction nor
            # trap an agent in a loop. The POLICY gates (bash, write, subagent) fail closed below.
            print(f"hook error ({type(e).__name__}: {e}); ignored for {sys.argv[1]}", file=sys.stderr)
            raise SystemExit(0) from None
        block(f"hook error ({type(e).__name__}: {e}); failing closed")


if __name__ == "__main__":
    main()
