"""The egress preflight retries ONCE on a cold tunnel (operator decision 2026-12-04): a WireGuard tunnel behind
the run's proxy drops its keys after ~9 idle minutes, and the first handshake afterwards can be lost (WireGuard
retries it after 5 s, giving up a try after 15 s), so the first trace request fails at the CONNECTION level.
Then, and only then, it waits RETRY_WAIT_S and asks the SAME proxy once more. An answer that is not the home
country, an HTTP response, or an unparsable body refuses at once, as before. Both trace requests are counted."""

import http.client
import json
import ssl
import urllib.error

import pytest
from conftest import FIXTURES, LIST
from example_site.source import ExampleSite
from test_egress import FAST, networked_fixture  # noqa: F401 - fixture

from scrape_harness import crawl, egress

CA = (FIXTURES / "trace-ca.txt").read_text()
AT = (FIXTURES / "trace-at.txt").read_text()


class Fake:
    """A transport that answers from a script: an exception is raised, a string is the trace body."""

    def __init__(self, *script):
        self.script, self.calls = list(script), 0

    def __call__(self, url, **kw):
        self.calls += 1
        x = self.script.pop(0)
        if isinstance(x, BaseException):
            raise x
        return x


@pytest.fixture
def slept(monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(egress, "SLEEP", waits.append)
    return waits


COLD = [
    urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")),  # the proxy refused the connect
    urllib.error.URLError(TimeoutError("timed out")),  # the connect or CONNECT timed out
    TimeoutError("timed out"),  # a read timeout through the tunnel (socket.timeout is TimeoutError)
    # the proxy's CONNECT failed (it could not reach the far side): urllib wraps http.client's OSError
    urllib.error.URLError(OSError("Tunnel connection failed: 502 Bad Gateway")),
    http.client.RemoteDisconnected("Remote end closed connection without response"),
    ssl.SSLEOFError(8, "EOF occurred in violation of protocol"),  # dropped mid TLS handshake
]


@pytest.mark.parametrize(
    "err", COLD, ids=["refused", "connect-timeout", "read-timeout", "tunnel", "dropped", "tls-eof"]
)
def test_a_cold_tunnel_fails_then_the_one_retry_passes(err, slept):
    get = Fake(err, CA)
    e = egress.preflight(get=get)
    assert e["loc"] == "CA" and e["retries"] == 1 and e["first_error"] == type(err).__name__
    assert get.calls == 2 and slept == [egress.RETRY_WAIT_S] and egress.RETRY_WAIT_S >= 15


def test_two_connection_failures_refuse_with_exit_8(slept):
    get = Fake(COLD[0], COLD[1])
    with pytest.raises(egress.EgressRefused, match="after 1 retry") as e:
        egress.preflight(get=get)
    assert get.calls == 2 and e.value.attempts == 2 and slept == [egress.RETRY_WAIT_S]


@pytest.mark.parametrize(
    "first",
    [
        AT,  # a trace that answered: the wrong country is a fact, not a cold tunnel
        urllib.error.HTTPError("https://www.cloudflare.com/cdn-cgi/trace", 403, "Forbidden", None, None),
        "<html>not a trace</html>",  # unparsable
        FileNotFoundError("missing"),  # not a connection to a proxy
        urllib.error.URLError(FileNotFoundError(2, "missing")),  # a file:// trace that is not there
        ssl.SSLCertVerificationError("certificate verify failed"),  # an answer we must not trust: no retry
    ],
    ids=["wrong-country", "http-response", "garbage", "not-a-connection", "missing-file", "bad-cert"],
)
def test_no_retry_on_anything_but_a_connection_failure(first, slept):
    get = Fake(first, CA)
    with pytest.raises(egress.EgressRefused) as e:
        egress.preflight(get=get)
    assert get.calls == 1 and slept == [] and e.value.attempts == 1


def test_a_first_pass_records_no_retry(slept):
    e = egress.preflight(get=Fake(CA))
    assert "retries" not in e and "first_error" not in e and slept == []


# ── in a run: counted, recorded, on the card ───────────────────────────────────────────────────────────


def run_once(monkeypatch, fake):
    monkeypatch.setattr(egress, "fetch", fake)
    job = crawl.Run.new("crawl-lists", "http", "example.invalid")
    try:
        crawl.run(job, ExampleSite(), lambda m, r: None, FAST,
                  [{"url": f"{LIST}?page=1", "kind": "list", "meta": {}}],
                  {"backend": "fixture", "root": str(FIXTURES)})  # fmt: skip
    except crawl.Stop as s:
        return crawl.Run.load(job.doc["run_id"]).doc, s.code
    return crawl.Run.load(job.doc["run_id"]).doc, 0


def card_text(doc) -> str:
    from scrape_harness import store

    log = store.runs_dir() / f"{store.safe_name(doc['run_id'])}.log.jsonl"
    return log.read_text()


def test_a_run_after_a_cold_tunnel_counts_both_traces_and_says_so(
    data_dir,
    monkeypatch,
    networked_fixture,  # noqa: F811
    slept,
):
    doc, code = run_once(monkeypatch, Fake(COLD[0], CA))
    assert code == 0 and doc["requests"]["egress_trace"] == 2
    assert doc["egress"]["retries"] == 1 and doc["egress"]["first_error"] == "URLError"
    text = card_text(doc)
    assert "after 1 retry (cold tunnel)" in text
    assert any(json.loads(x).get("reason") == "egress_retry" for x in text.splitlines() if x.startswith("{"))


def test_a_run_whose_retry_fails_too_stops_exit_8_and_counts_both(
    data_dir,
    monkeypatch,
    networked_fixture,  # noqa: F811
    slept,
):
    doc, code = run_once(monkeypatch, Fake(COLD[0], COLD[0]))
    assert code == egress.EXIT_EGRESS == 8
    assert doc["requests"]["egress_trace"] == 2 and doc["status"] == "stopped"
