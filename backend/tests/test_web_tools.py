"""Web tools: offered only when Web is on, never reach local addresses, parse results and pages."""

import httpx
import pytest

from app.agent import web
from app.agent.registry import ToolContext, ToolError, available_tools, get_tool

SEARCH_HTML = """
<div class="result"><h2><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa&rut=x">Example <b>A</b></a></h2>
<a class="result__snippet" href="x">First   snippet</a></div>
<div class="result"><a class="result__a" href="https://duckduckgo.com/y.js?ad=1">Advert</a></div>
<div class="result"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fb">Second</a>
<a class="result__snippet">Second snippet</a></div>
"""
PAGE_HTML = """<html><head><title> My  Page </title><script>var x=1</script></head><body><nav>menu</nav>
<h1>Hello</h1><p>Body   text here.</p><style>p{}</style><footer>foot</footer></body></html>"""


def _client(handler):
    def make():
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return make


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    """Every host name resolves to a public address unless a test says otherwise."""
    monkeypatch.setattr(web, "_ddg_blocked_until", 0.0)
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))])


def test_tools_offered_only_with_web_on():
    off = {t.name for t in available_tools(ToolContext())}
    on = {t.name for t in available_tools(ToolContext(web=True))}
    assert not {"web_search", "fetch_page"} & off
    assert {"web_search", "fetch_page"} <= on
    assert get_tool("web_search", ToolContext()) is None
    assert get_tool("web_search", ToolContext(web=True)) is not None


def test_prompt_tells_the_model_to_search_by_itself_only_when_web_is_on():
    from app.agent.loop import _with_agent_prompt
    from app.core.engine_base import ChatMessage
    msgs = [ChatMessage(role="user", content="who won yesterday?")]
    on = _with_agent_prompt(msgs, ToolContext(web=True))[0].content
    off = _with_agent_prompt(msgs, ToolContext())[0].content
    assert "web_search BEFORE answering" in on and "Today is" in on
    assert "web_search" not in off


def test_parse_results_unwraps_links_and_drops_ads():
    r = web.parse_results(SEARCH_HTML)
    assert [x["url"] for x in r] == ["https://example.com/a", "https://example.org/b"]
    assert r[0]["title"] == "Example A" and r[0]["snippet"] == "First snippet"


def test_html_to_text_drops_scripts_and_furniture():
    title, text = web.html_to_text(PAGE_HTML)
    assert title == "My Page"
    assert "Hello" in text and "Body text here." in text
    for gone in ("var x", "menu", "foot", "p{}"):
        assert gone not in text


def test_html_to_text_drops_repeated_lines():
    _, text = web.html_to_text("<div>b12433</div><div>b12433</div><div>Pre-release</div><div></div><div>Pre-release</div><p>Done</p>")
    assert text.split() == ["b12433", "Pre-release", "Done"]


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000/api/models", "http://localhost/", "http://[::1]/", "http://10.0.0.5/", "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data", "file:///c:/windows/win.ini", "ftp://example.com/", "http://user:pw@example.com/",
    "http://[64:ff9b::7f00:1]:8000/", "http://[64:ff9b::c0a8:101]/", "http://[2002:7f00:1::]/", "http://[::ffff:127.0.0.1]/",
])
@pytest.mark.asyncio
async def test_local_and_odd_addresses_are_refused(url, monkeypatch):
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: [(2, 1, 6, "", ("127.0.0.1", 80))])
    with pytest.raises(ToolError):
        await web.check_public_url(url)


@pytest.mark.asyncio
async def test_redirect_to_a_local_address_is_refused(monkeypatch):
    def handler(request):
        return httpx.Response(302, headers={"location": "http://127.0.0.1:8000/api/chat"})
    monkeypatch.setattr(web, "_make_client", _client(handler))
    with pytest.raises(ToolError):
        await web._fetch_page({"url": "https://example.com/"}, ToolContext(web=True))


@pytest.mark.asyncio
async def test_search_returns_numbered_results(monkeypatch):
    seen = {}
    def handler(request):
        if request.method == "POST":
            seen["body"] = request.content.decode()
        return httpx.Response(200, text=SEARCH_HTML)
    monkeypatch.setattr(web, "_make_client", _client(handler))
    out = await web._web_search({"query": "qwen  latest", "max_results": 5}, ToolContext(web=True))
    assert "q=qwen+latest" in seen["body"]
    assert out.startswith(web.DATA_NOTE) and "1. Example A" in out and "https://example.org/b" in out


def _bing_href(url: str) -> str:
    import base64
    token = "a1" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
    return f"https://www.bing.com/ck/a?!&amp;&amp;p=abc&amp;ptn=3&amp;u={token}&amp;ntb=1"


def _bing_html(*urls: str) -> str:
    items = "".join(
        f'<li class="b_algo" data-id><h2><a href="{_bing_href(u)}">Title &#183; {i}</a></h2><p>Snippet {i}</p></li>'
        for i, u in enumerate(urls, 1))
    return f'<ol id="b_results">{items}<li class="b_ad"><h2><a href="https://ad.example/">ad</a></h2></li></ol>'


def test_parse_bing_results_decodes_links():
    r = web.parse_bing_results(_bing_html("https://example.com/a?x=1&y=2", "https://example.org/b"))
    assert [x["url"] for x in r] == ["https://example.com/a?x=1&y=2", "https://example.org/b"]
    assert r[0]["title"] == "Title · 1" and r[0]["snippet"] == "Snippet 1"


@pytest.mark.asyncio
async def test_search_falls_back_to_bing_when_duckduckgo_blocks(monkeypatch):
    calls = []
    def handler(request):
        calls.append(request.url.host)
        if "duckduckgo" in request.url.host:
            return httpx.Response(202, text="<html>robot check</html>")
        return httpx.Response(200, text=_bing_html("https://example.com/a"))
    monkeypatch.setattr(web, "_make_client", _client(handler))
    out = await web._web_search({"query": "x"}, ToolContext(web=True))
    assert "https://example.com/a" in out and calls[:2] == ["html.duckduckgo.com", "www.bing.com"]
    calls.clear()  # DuckDuckGo is then skipped for a while
    await web._web_search({"query": "y"}, ToolContext(web=True))
    assert calls[0] == "www.bing.com" and "html.duckduckgo.com" not in calls


@pytest.mark.asyncio
async def test_search_includes_the_text_of_the_top_results(monkeypatch):
    def handler(request):
        if request.url.host == "html.duckduckgo.com":
            return httpx.Response(200, text=SEARCH_HTML)
        if request.url.host == "example.com":
            return httpx.Response(200, text=PAGE_HTML, headers={"content-type": "text/html"})
        return httpx.Response(500, text="down")  # the second result fails: it is left out, the search still works
    monkeypatch.setattr(web, "_make_client", _client(handler))
    out = await web._web_search({"query": "x"}, ToolContext(web=True))
    assert "Text of result 1 (https://example.com/a)" in out and "Body text here." in out
    assert "Text of result 2" not in out and "Answer only from what is shown" in out


@pytest.mark.asyncio
async def test_fetch_page_returns_text_in_parts(monkeypatch):
    long_html = "<html><body>" + "<p>" + "word " * 5000 + "</p></body></html>"
    monkeypatch.setattr(web, "_make_client", _client(lambda r: httpx.Response(200, text=long_html, headers={"content-type": "text/html"})))
    ctx = ToolContext(web=True)
    first = await web._fetch_page({"url": "https://example.com/"}, ctx)
    assert first.startswith(web.DATA_NOTE) and "fetch_page again with start=" in first
    nxt = await web._fetch_page({"url": "https://example.com/", "start": 6000}, ctx)
    assert "Characters 6001-" in nxt


@pytest.mark.asyncio
async def test_page_is_retried_with_browser_headers_after_403(monkeypatch):
    agents = []
    def handler(request):
        agents.append(request.headers["user-agent"])
        if request.headers["user-agent"].startswith("Mozilla"):
            return httpx.Response(200, text=PAGE_HTML, headers={"content-type": "text/html"})
        return httpx.Response(403, text="no bots")
    monkeypatch.setattr(web, "_make_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handler), headers={"User-Agent": web.USER_AGENT}))
    out = await web._fetch_page({"url": "https://example.com/"}, ToolContext(web=True))
    assert "Body text here." in out
    assert agents[0].startswith("MustangAI") and agents[1].startswith("Mozilla")


@pytest.mark.asyncio
async def test_fetch_page_reads_gzip_pages(monkeypatch):
    import gzip
    packed = gzip.compress(PAGE_HTML.encode())
    monkeypatch.setattr(web, "_make_client", _client(lambda r: httpx.Response(
        200, content=packed, headers={"content-type": "text/html; charset=utf-8", "content-encoding": "gzip"})))
    out = await web._fetch_page({"url": "https://example.com/"}, ToolContext(web=True))
    assert "My Page" in out and "Body text here." in out


@pytest.mark.asyncio
async def test_fetch_page_refuses_binary_and_errors(monkeypatch):
    monkeypatch.setattr(web, "_make_client", _client(lambda r: httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"})))
    with pytest.raises(ToolError, match="pdf"):
        await web._fetch_page({"url": "https://example.com/a.pdf"}, ToolContext(web=True))
    monkeypatch.setattr(web, "_make_client", _client(lambda r: httpx.Response(404, text="no")))
    with pytest.raises(ToolError, match="404"):
        await web._fetch_page({"url": "https://example.com/x"}, ToolContext(web=True))


GH_INFO = {"full_name": "ggml-org/llama.cpp", "description": "LLM inference in C/C++", "stargazers_count": 100, "pushed_at": "2026-11-15T10:00:00Z"}
GH_RELS = [{"tag_name": "b12433", "name": "b12433", "published_at": "2026-11-15T09:00:00Z", "prerelease": True, "body": "fix   things\n\nmore"},
           {"tag_name": "b12432", "name": "b12432", "published_at": "2026-11-14T09:00:00Z", "prerelease": False, "body": ""}]


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["https://github.com/ggml-org/llama.cpp", "https://github.com/ggml-org/llama.cpp/releases",
                                 "https://github.com/ggml-org/llama.cpp/releases/latest"])
async def test_github_repo_urls_return_the_newest_releases_from_the_api(monkeypatch, url):
    hosts = []
    def handler(request):
        hosts.append(request.url.host)
        assert request.headers["accept"] == "application/vnd.github+json"
        return httpx.Response(200, json=GH_RELS if request.url.path.endswith("/releases") else GH_INFO)
    monkeypatch.setattr(web, "_make_client", _client(handler))
    out = await web._fetch_page({"url": url}, ToolContext(web=True))
    assert hosts == ["api.github.com", "api.github.com"]
    assert out.startswith(web.DATA_NOTE) and "Newest release: b12433" in out and "[pre-release]" in out
    assert "notes: fix things more" in out and "LLM inference in C/C++" in out


@pytest.mark.asyncio
async def test_github_api_failure_falls_back_to_the_page_and_other_github_urls_are_untouched(monkeypatch):
    seen = []
    def handler(request):
        seen.append(request.url.host + request.url.path)
        if request.url.host == "api.github.com":
            return httpx.Response(403, json={"message": "rate limit"})
        return httpx.Response(200, text=PAGE_HTML, headers={"content-type": "text/html"})
    monkeypatch.setattr(web, "_make_client", _client(handler))
    out = await web._fetch_page({"url": "https://github.com/a/b"}, ToolContext(web=True))
    assert "Body text here." in out and seen[-1] == "github.com/a/b"
    seen.clear()
    await web._fetch_page({"url": "https://github.com/a/b/issues"}, ToolContext(web=True))
    assert seen == ["github.com/a/b/issues"], "only repository and release pages use the API"


def test_the_user_agent_names_the_operator_only_when_the_user_sets_a_contact(monkeypatch):
    monkeypatch.delenv("MUSTANG_WEB_CONTACT", raising=False)
    assert web.user_agent() == web.USER_AGENT and "@" not in web.user_agent()
    monkeypatch.setenv("MUSTANG_WEB_CONTACT", "  https://example.org/me  ")
    assert web.user_agent() == "MustangAI/0.1 (local desktop assistant; https://example.org/me) httpx"
    monkeypatch.setenv("MUSTANG_WEB_CONTACT", "bad)\nInjected: header")  # no header injection, no broken parentheses
    assert web.user_agent() == web.USER_AGENT
