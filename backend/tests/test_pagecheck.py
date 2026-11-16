"""After a build passes, the built page is opened in a headless browser: a blank page is reported with its error."""

import asyncio
import json
import os
import subprocess
import time

import pytest

from app.agent import loop, pagecheck, terminal
from app.agent.registry import ToolContext
from app.agent.workspace import Workspace
from app.core.engine_base import ChatCompletionRequest

needs_browser = pytest.mark.skipif(pagecheck.find_browser() is None, reason="needs Edge or Chrome")

GOOD_PAGE = "<!doctype html><html><body><div id=root></div><script>document.getElementById('root').innerHTML = '<h1>Alex</h1><p>" + "hello " * 40 + "</p>'</script></body></html>"
BROKEN_PAGE = "<!doctype html><html><body><div id=root></div><script>useEffect(function(){}, [])</script></body></html>"


def _dist(tmp_path, html):
    (tmp_path / "dist").mkdir(exist_ok=True)
    (tmp_path / "dist" / "index.html").write_text(html, encoding="utf-8")
    return tmp_path


def test_page_text_and_errors_are_read_from_the_dump():
    dom = "<html><head><style>x{}</style></head><body><div id=root><h1>Hi</h1><h2>A</h2><p>text</p></div><script>1</script></body></html>"
    text, heads = pagecheck._page_text(dom)
    assert text == "Hi A text" and heads == 2
    stderr = ('[1:2:INFO:CONSOLE:5] "ext noise", source: chrome-extension://abc/bg.js (5)\n'
              '[1:2:INFO:CONSOLE:9] "Uncaught ReferenceError: useEffect is not defined", source: http://127.0.0.1:5555/assets/a.js (9)\n'
              '[1:2:INFO:CONSOLE:9] "Uncaught ReferenceError: useEffect is not defined", source: http://127.0.0.1:5555/assets/a.js (9)\n')
    assert pagecheck._page_errors(stderr, 5555) == ["Uncaught ReferenceError: useEffect is not defined"]


def test_nothing_is_checked_without_a_fresh_build_or_a_browser_or_when_switched_off(tmp_path, monkeypatch):
    assert pagecheck.check_built_page(tmp_path) is None  # no dist
    _dist(tmp_path, GOOD_PAGE)
    assert pagecheck.check_built_page(tmp_path, started=time.time() + 3600) is None  # not built by this command
    monkeypatch.setattr(pagecheck, "find_browser", lambda: None)
    assert pagecheck.check_built_page(tmp_path) is None
    monkeypatch.setenv("MUSTANG_PAGE_CHECK", "0")
    monkeypatch.setattr(pagecheck, "find_browser", lambda: "x")
    assert pagecheck.check_built_page(tmp_path) is None


def test_a_blank_page_is_reported_with_the_browsers_error_without_a_real_browser(tmp_path, monkeypatch):
    _dist(tmp_path, BROKEN_PAGE)
    monkeypatch.setattr(pagecheck, "find_browser", lambda: "fake-browser")

    def fake_run(args, **kw):
        port = args[-1].rsplit(":", 1)[1].rstrip("/")
        err = f'[1:2:INFO:CONSOLE:9] "Uncaught ReferenceError: useEffect is not defined", source: http://127.0.0.1:{port}/a.js (9)\n'
        return subprocess.CompletedProcess(args, 0, stdout="<html><body><div id=root></div></body></html>", stderr=err)
    monkeypatch.setattr(pagecheck.subprocess, "run", fake_run)
    note = pagecheck.check_built_page(tmp_path)
    assert pagecheck.is_blank_report(note) and "useEffect is not defined" in note and "Fix this" in note


@needs_browser
def test_with_a_real_browser_a_working_page_renders_and_a_broken_one_is_blank(tmp_path):
    ok = pagecheck.check_built_page(_dist(tmp_path, GOOD_PAGE))
    assert ok.startswith("Page check: the built page loaded") and not pagecheck.is_blank_report(ok)
    bad = pagecheck.check_built_page(_dist(tmp_path, BROKEN_PAGE))
    assert pagecheck.is_blank_report(bad) and "useEffect is not defined" in bad


@needs_browser
@pytest.mark.skipif(os.name != "nt", reason="run_command targets Windows PowerShell")
@pytest.mark.asyncio
async def test_a_build_command_that_leaves_a_blank_page_is_not_counted_as_verified(scripted_engine, tmp_path):
    ctx = ToolContext(workspace=Workspace(tmp_path), conversation_id="pc", terminal=True)
    make = ("create_file", json.dumps({"path": "src/App.jsx", "content": "export default () => null\n"}))
    cmd = f"New-Item -ItemType Directory dist -Force | Out-Null; Set-Content dist/index.html '{BROKEN_PAGE}'; Write-Output done # build"
    run = ("run_command", json.dumps({"command": cmd}))
    engine = scripted_engine([{"calls": [make]}, {"calls": [run]}, {"text": "Built it."}, {"text": "Still blank, I could not fix it."}])
    events = []
    async for ev in loop.run_agent(engine, ChatCompletionRequest(messages=[{"role": "user", "content": "go"}]), ctx, auto_approve=True):
        events.append(ev)
        if ev.kind == "approval" and not ev.extra.get("auto"):
            asyncio.get_running_loop().call_soon(loop.resolve_approval, ev.call_id, True)
    result = next(e for e in events if e.kind == "tool_result" and e.name == "run_command").text
    assert result.startswith("Exit code: 0") and "BLANK or broken" in result and "useEffect is not defined" in result
    assert "have not run a successful build" in engine.requests[3].messages[-1].content, "a blank page still counts as unverified"


STARTER_PAGE = ("<!doctype html><html><body><div id=root><section><h1>Get started</h1><p>Edit <code>src/App.jsx</code> and save to test HMR</p>"
                "<h2>Documentation</h2><p>Your questions, answered</p><h2>Connect with us</h2><p>Join the Vite community</p></section></div></body></html>")


def test_the_default_starter_page_is_reported_as_not_the_agents_work(tmp_path, monkeypatch):
    _dist(tmp_path, STARTER_PAGE)
    monkeypatch.setattr(pagecheck, "find_browser", lambda: "fake-browser")
    monkeypatch.setattr(pagecheck.subprocess, "run",
                        lambda args, **kw: subprocess.CompletedProcess(args, 0, stdout=STARTER_PAGE.replace("<div id=root>", '<div id="root">'), stderr=""))
    note = pagecheck.check_built_page(tmp_path)
    assert "default Vite starter content" in note and "src/App.jsx" in note
    assert pagecheck.is_blank_report(note), "it must not count as a verified build"
