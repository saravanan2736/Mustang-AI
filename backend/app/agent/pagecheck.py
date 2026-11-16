"""
After a web project builds, load the built page in a headless browser and say what happened.

`npm run build` passes for code that then shows a blank white page (a missing import, a typo in a variable name):
the build never runs the page. The agent has no eyes, so this gives it the one fact that matters, "does it render",
and the browser's own error message when it does not. The page is served from a throw-away localhost server and
loaded by headless Edge or Chrome (already on a Windows PC) with a temporary profile; nothing is installed.
Off with MUSTANG_PAGE_CHECK=0. Returns None whenever it cannot check (no browser, no built page): it never gets
in the way.
"""

import functools
import http.server
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

_BROWSERS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)
STARTER_MARKERS = ("save to test HMR", "Click on the Vite and React logos", "Edit src/App.jsx and save")  # the create-vite page
RENDER_MIN_CHARS = 120  # less visible text than this in the page's root counts as blank
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002  (no request lines on the console)
        pass


def find_browser() -> str | None:
    for path in _BROWSERS:
        if os.path.isfile(path):
            return path
    return shutil.which("msedge") or shutil.which("chrome")


def _page_text(dom: str) -> tuple[str, int]:
    """(visible text of the page body, number of headings) from a dumped DOM."""
    body = re.search(r"<body[^>]*>(.*)</body>", dom, re.S)
    inner = body.group(1) if body else dom
    stripped = re.sub(r"<script.*?</script>|<style.*?</style>|<noscript.*?</noscript>", " ", inner, flags=re.S)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", stripped)).strip()
    return text, len(re.findall(r"<h[1-3][\s>]", inner))


def _page_errors(stderr: str, port: int) -> list[str]:
    """Console errors printed by the browser for OUR page (not for its own extensions)."""
    out = []
    for line in stderr.splitlines():
        if "CONSOLE" not in line or f"127.0.0.1:{port}" not in line:
            continue
        m = re.search(r'"(.*)", source:', line)
        msg = (m.group(1) if m else line).strip()
        if msg and msg not in out:
            out.append(msg[:200])
    return out[:3]


def check_built_page(folder: Path, started: float = 0.0, timeout: float = 45.0) -> str | None:
    """A sentence for the end of a successful build's output, or None if nothing could be checked."""
    if os.environ.get("MUSTANG_PAGE_CHECK", "1") == "0":
        return None
    dist = Path(folder) / "dist"
    index = dist / "index.html"
    try:
        if not index.is_file() or index.stat().st_mtime < started - 2:  # not built by this command
            return None
    except OSError:
        return None
    browser = find_browser()
    if browser is None:
        return None

    handler = functools.partial(_QuietHandler, directory=str(dist))
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    except OSError:
        return None
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    profile = tempfile.mkdtemp(prefix="mustang-pagecheck-")
    try:
        proc = subprocess.run(
            [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions",
             "--virtual-time-budget=6000", "--enable-logging=stderr", "--v=0", f"--user-data-dir={profile}",
             "--dump-dom", f"http://127.0.0.1:{port}/"],
            capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        server.shutdown()
        shutil.rmtree(profile, ignore_errors=True)

    text, headings = _page_text(proc.stdout)
    errors = _page_errors(proc.stderr, port)
    if any(m in text for m in STARTER_MARKERS) and not errors:
        return ("Page check: the built page still shows the default Vite starter content (\"Get started\", the logos and "
                "the counter), so none of your work is visible. src/main.jsx mounts src/App.jsx: rewrite src/App.jsx so it "
                "renders your page (import and use your components there), then build again.")
    if len(text) >= RENDER_MIN_CHARS and not any("Uncaught" in e for e in errors):
        return f"Page check: the built page loaded in a headless browser and shows {len(text)} characters of text and {headings} headings."
    why = " Browser errors: " + " | ".join(errors) + "." if errors else ""
    return ("Page check: the built page is BLANK or broken when it is opened in a browser, even though the build passed."
            f"{why} Fix this before saying the work is done (usually a missing import or a misspelled name).")


def is_blank_report(text: str) -> bool:
    """True for a page check that found a blank/broken page or only the default starter content."""
    return "the built page is BLANK or broken" in text or "the built page still shows the default Vite starter" in text
