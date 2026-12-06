"""web_search / fetch_page: parsing, private-address blocking, redirects, audit. No real network."""
import socket

import httpx
import pytest

from core.config import load_config
from tools.audit import AuditLog
from tools.base import ToolError
from tools.internet import (
    UNTRUSTED,
    FetchPage,
    WebSearch,
    check_url,
    html_to_text,
    parse_ddg,
    parse_searxng,
    reset_block,
)
from tools.scope import Scope

from .conftest import SCOPE

DDG_HTML = """
<div class="result"><h2><a rel="nofollow" class="result__a" href="https://nmap.org/book/vscan.html">Service
 and <b>Version</b> Detection</a></h2>
<a class="result__snippet" href="https://nmap.org/book/vscan.html">Nmap <b>-sV</b> probes open ports.</a></div>
<div class="result"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fa%3Fb%3D1&amp;rut=x">Two</a>
<a class="result__snippet">Second &amp; snippet</a></div>
<div class="result"><a class="result__a" href="https://duckduckgo.com/y.js?ad=1">Ad</a></div>
"""  # noqa: E501

IPS = {"nmap.org": "45.33.49.119", "example.org": "93.184.215.14", "evil.test": "10.0.0.5",
       "lab.example.com": "172.30.0.11", "v6.example.com": "::1", "mapped.example.com": "::ffff:127.0.0.1"}


def fake_resolve(host, port, proto=0):
    if host not in IPS:
        raise socket.gaierror("no such host")
    fam = socket.AF_INET6 if ":" in IPS[host] else socket.AF_INET
    return [(fam, socket.SOCK_STREAM, 6, "", (IPS[host], port))]


def make(cls, tmp_path, handler, **cfgover):
    cfg = load_config()
    cfg["tools"]["internet"] = {**cfg["tools"].get("internet", {}), **cfgover}
    audit = AuditLog(str(tmp_path / "audit.jsonl"))
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return cls(cfg, None, Scope(SCOPE), audit, http=http, resolve=fake_resolve), tmp_path / "audit.jsonl"


def test_parse_ddg_titles_links_and_skips_ads():
    r = parse_ddg(DDG_HTML)
    assert [x["url"] for x in r] == ["https://nmap.org/book/vscan.html", "https://example.org/a?b=1"]
    assert r[0]["title"] == "Service and Version Detection"
    assert r[0]["snippet"] == "Nmap -sV probes open ports."
    assert r[1]["snippet"] == "Second & snippet"


def test_web_search_formats_results_and_audits(tmp_path):
    seen = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, text=DDG_HTML)
    t, log = make(WebSearch, tmp_path, h, engine="duckduckgo")
    res = t.run(query="nmap version detection", max_results=1)
    assert res.ok and UNTRUSTED in res.output and "nmap.org/book/vscan.html" in res.output
    assert "example.org" not in res.output
    assert seen[0].url.host == "html.duckduckgo.com" and b"q=nmap" in seen[0].content
    assert '"tool": "web_search"' in log.read_text()


@pytest.fixture(autouse=True)
def _unblock():
    reset_block()
    yield
    reset_block()


def test_web_search_block_pauses_and_says_no_retry(tmp_path):
    calls = []
    t, _ = make(WebSearch, tmp_path, lambda r: calls.append(r) or httpx.Response(202, text="anomaly"),
                engine="duckduckgo")
    res = t.run(query="x")
    assert not res.ok and "HTTP 202" in res.output and "Do not call web_search again" in res.output
    res2 = t.run(query="y")  # paused: no second request to the engine
    assert not res2.ok and "pauses" in res2.output and len(calls) == 1


def test_disabled_and_empty_query(tmp_path):
    t, _ = make(WebSearch, tmp_path, lambda r: httpx.Response(200), enabled=False)
    assert not t.run(query="x").ok
    t, _ = make(WebSearch, tmp_path, lambda r: httpx.Response(200))
    assert "missing query" in t.run(query=" ").output


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://nmap.org/", "http://localhost:11434/",
                                 "http://127.0.0.1/", "http://172.30.0.11/", "http://dvwa.lab.local/",
                                 "http://evil.test/", "http://lab.example.com/", "http://v6.example.com/",
                                 "http://mapped.example.com/", "http://192.168.1.1/", "http://169.254.169.254/"])
def test_check_url_blocks_non_public(url):
    def res(host, port, proto=0):
        try:
            return fake_resolve(host, port, proto)
        except socket.gaierror:  # literal IPs
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, port))]
    with pytest.raises(ToolError):
        check_url(url, res)


def test_check_url_allows_public():
    assert check_url("https://nmap.org/book/vscan.html", fake_resolve) == "https://nmap.org/book/vscan.html"


def test_fetch_page_extracts_text(tmp_path):
    page = ("<html><head><title>Vscan</title><script>evil()</script></head><body><nav>menu</nav>"
            "<h1>Version detection</h1><p>Use <b>-sV</b>.</p><style>x{}</style></body></html>")
    t, _ = make(FetchPage, tmp_path, lambda r: httpx.Response(200, text=page,
                                                              headers={"content-type": "text/html"}))
    res = t.run(url="https://nmap.org/book/vscan.html")
    assert res.ok and "Title: Vscan" in res.output and "Use -sV." in res.output
    assert "evil()" not in res.output and "menu" not in res.output and UNTRUSTED in res.output


def test_fetch_page_redirect_to_private_is_blocked(tmp_path):
    t, _ = make(FetchPage, tmp_path, lambda r: httpx.Response(302, headers={"location": "http://evil.test/x"}))
    res = t.run(url="https://nmap.org/")
    assert not res.ok and "private or local" in res.output


def test_fetch_page_follows_public_redirect(tmp_path):
    def h(req):
        if req.url.host == "nmap.org":
            return httpx.Response(301, headers={"location": "https://example.org/doc"})
        return httpx.Response(200, text="plain text doc", headers={"content-type": "text/plain"})
    t, _ = make(FetchPage, tmp_path, h)
    res = t.run(url="https://nmap.org/")
    assert res.ok and "URL: https://example.org/doc" in res.output and "plain text doc" in res.output


def test_fetch_page_refuses_binary(tmp_path):
    t, _ = make(FetchPage, tmp_path, lambda r: httpx.Response(200, content=b"\x00\x01",
                                                              headers={"content-type": "application/zip"}))
    assert "not a text page" in t.run(url="https://nmap.org/x.zip").output


def test_html_to_text_collapses_space():
    title, text = html_to_text("<title> T </title><p>a\n\n\n b</p><p>c</p>")
    assert title == "T" and text == "a\n\nb\n\nc"


SEARX = {
    "results": [
        {
            "title": "NVD -  CVE-2024-6387",
            "url": "https://nvd.nist.gov/vuln/detail/cve-2024-6387",
            "content": "OpenSSH  race",
        },
        {"title": "Broken brave link", "url": "http:///go/v1/abc", "content": "x"},
        {"title": "dup", "url": "https://nvd.nist.gov/vuln/detail/cve-2024-6387", "content": "y"},
        {"title": "Cisco", "url": "https://sec.cloudapps.cisco.com/a", "content": ""},
    ]
}


def test_parse_searxng_drops_broken_and_duplicate_urls():
    r = parse_searxng(SEARX)
    assert [x["url"] for x in r] == ["https://nvd.nist.gov/vuln/detail/cve-2024-6387", "https://sec.cloudapps.cisco.com/a"]
    assert r[0]["title"] == "NVD - CVE-2024-6387" and r[0]["snippet"] == "OpenSSH race"


def test_web_search_searxng(tmp_path):
    seen = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, json=SEARX)
    t, _ = make(WebSearch, tmp_path, h, engine="searxng", searxng_url="http://127.0.0.1:8888")
    res = t.run(query="regreSSHion")
    assert res.ok and "nvd.nist.gov" in res.output and "http:///go" not in res.output and UNTRUSTED in res.output
    assert seen[0].url.host == "127.0.0.1" and seen[0].url.params["format"] == "json"


def test_web_search_searxng_not_running(tmp_path):
    def h(req):
        raise httpx.ConnectError("refused")
    t, _ = make(WebSearch, tmp_path, h, engine="searxng")
    res = t.run(query="x")
    assert not res.ok and "not running" in res.output and "docker compose" in res.output


def test_fetch_page_empty_js_page_is_an_error_with_hint(tmp_path):
    def h(req):
        if req.url.path == "/vic/forecasts/pakenham.shtml":
            return httpx.Response(301, headers={"location": "https://nmap.org/search?query=pakenham"})
        return httpx.Response(200, text="<html><head><title>Search</title><script>app()</script></head>"
                                        "<body><div id='root'></div></body></html>",
                              headers={"content-type": "text/html"})
    t, _ = make(FetchPage, tmp_path, h)
    res = t.run(url="https://nmap.org/vic/forecasts/pakenham.shtml")
    assert not res.ok and "no readable text" in res.output and "JavaScript" in res.output
    assert "redirected" in res.output and "Do not guess" in res.output


def test_fetch_page_404_says_do_not_guess(tmp_path):
    t, _ = make(FetchPage, tmp_path, lambda r: httpx.Response(404, text="nope"))
    res = t.run(url="https://nmap.org/missing/")
    assert not res.ok and "HTTP 404" in res.output and "Do not guess" in res.output
