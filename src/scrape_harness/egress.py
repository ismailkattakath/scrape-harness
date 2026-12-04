"""Egress preflight (operator decision 2026-11-07, ADR-0004): before any networked crawl, ask
Cloudflare's own diagnostic endpoint where this machine's traffic leaves from, and REFUSE to start
unless it leaves from the operator's home country. It exists because the first real runs went out
through a VPN (loc=AT) and met a Cloudflare managed challenge. There is no override flag: the
operator fixes the network (disconnects the VPN) and re-runs.

Configuration, not code:
  LI_EGRESS_TRACE_URL  default https://www.cloudflare.com/cdn-cgi/trace (never the target site)
  LI_HOME_COUNTRY      default CA (ISO 3166-1 alpha-2, as the trace's `loc` reports it)

Only loc / colo / warp / gateway are kept. The trace also reports the public IP; it is NOT stored.
"""

from __future__ import annotations

import ssl
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime

from . import pipeline, proxy

DEFAULT_TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"
DEFAULT_HOME = "CA"
KEPT = ("loc", "colo", "warp", "gateway")
EXIT_EGRESS = 8


class EgressRefused(Exception):  # noqa: N818 - a refusal, carried to the CLI as exit 8
    attempts: int = 1  # the trace requests it took (2 after the cold-tunnel retry; 0 when the login failed)
    cause: str = (
        "egress"  # egress (the trace failed or answered another country) | proxy_credentials | proxy_config
    )


def trace_url() -> str:
    return pipeline.knob("EGRESS_TRACE_URL") or DEFAULT_TRACE_URL


def home_country() -> str:
    return (pipeline.knob("HOME_COUNTRY") or DEFAULT_HOME).upper()


def parse(body: str) -> dict:
    """The trace is `key=value` lines. Keep only the allowlisted keys (never `ip`)."""
    kv = dict(line.split("=", 1) for line in body.splitlines() if "=" in line)
    return {k: kv[k].strip() for k in KEPT if kv.get(k)}


def fetch(url: str, timeout: float = 10) -> str:
    """The trace, through the run's proxy when one is configured (a run's egress IS the proxy's), so the
    country checked is the one the site will see. An http(s) trace via an HTTP proxy carries the
    hostname (CONNECT / absolute URI): nothing is resolved here."""
    from . import proxy

    px = proxy.config() if url.startswith(("http://", "https://")) else None
    if px:
        u = proxy.url_with_credentials(px)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": u, "https": u}))
    else:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never ambient *_proxy env
    with opener.open(url, timeout=timeout) as r:  # noqa: S310 - a configured diagnostic URL
        return r.read(4096).decode("utf-8", errors="replace")


# A cold tunnel (operator decision 2026-12-04): a WireGuard tunnel behind the run's proxy (wireproxy) drops its
# session keys after ~9 idle minutes, and the first handshake after that can be lost; WireGuard retries it after
# REKEY_TIMEOUT (5 s) and gives a try up after 15 s. The trace's first connection then fails, so it is asked ONCE
# more, of the same proxy, after RETRY_WAIT_S (> 15 s: a fresh handshake has had its chance by then). Only a
# failure to CONNECT retries: any answer (a foreign country, an HTTP status, a garbled body) refuses at once.
RETRY_WAIT_S = 20.0
SLEEP = time.sleep  # a seam: the tests record the wait instead of sleeping


def connection_failed(e: BaseException) -> bool:
    """True when the trace never got an answer because a connection (to the proxy, or through its tunnel)
    failed or timed out: refused, reset, dropped, timed out, or the proxy's CONNECT tunnel failed. False for an
    HTTP response (HTTPError is an answer) and for anything that is not a network failure."""
    if isinstance(e, urllib.error.HTTPError):
        return False
    if isinstance(e, urllib.error.URLError):
        e = e.reason if isinstance(e.reason, BaseException) else e
        if isinstance(e, urllib.error.URLError):  # a reason that is only text: not a connection we can name
            return False
    if isinstance(e, (TimeoutError, ConnectionError, ssl.SSLEOFError)):  # EOF: dropped mid-TLS
        return True
    return isinstance(e, OSError) and str(e).startswith("Tunnel connection failed")


def preflight(get=None) -> dict:
    """Return the egress record, or raise EgressRefused (carrying `attempts`, the trace requests sent). Fails
    CLOSED: an unreachable or unparsable trace refuses exactly like a foreign country does, after ONE retry
    when the first failure was a connection failure (a cold tunnel). A record after a retry carries
    `retries: 1` and the first failure's `first_error` (its type name)."""
    get = get or fetch
    url, home = trace_url(), home_country()
    first: BaseException | None = None
    for attempt in (1, 2):
        try:
            egress = parse(get(url))
            break
        except Exception as e:  # noqa: BLE001 - any failure to learn the egress is a refusal
            if isinstance(e, proxy.ProxyError):  # the proxy's login or config, read before any connection:
                err = EgressRefused(str(e))  # its own words: item names, never a value
                cause = "proxy_credentials" if isinstance(e, proxy.ProxyCredentialsError) else "proxy_config"
                err.attempts, err.cause = attempt - 1, cause  # this one sent nothing; never retried
                raise err from None
            if attempt == 1 and connection_failed(e):
                first = e
                SLEEP(RETRY_WAIT_S)
                continue
            how = f", after 1 retry (first: {type(first).__name__})" if first else ""
            err = EgressRefused(
                f"egress preflight failed ({type(e).__name__}) at {url}{how}; refusing to crawl"
            )
            err.attempts = attempt
            raise err from e
    egress |= {"checked_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "trace_url": url}
    if first:
        egress |= {"retries": 1, "first_error": type(first).__name__}
    loc = egress.get("loc", "").upper()
    if loc != home:
        err = EgressRefused(
            f"egress is {loc or 'unknown'} (colo {egress.get('colo', '?')}, warp {egress.get('warp', '?')}), "
            f"not {home}. A VPN or proxy is probably on. Disconnect it and re-run; there is no override."
        )
        err.attempts = 2 if first else 1
        raise err
    return egress
