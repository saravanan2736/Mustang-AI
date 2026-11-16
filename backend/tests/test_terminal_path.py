"""run_command must work even when the backend's own PATH has no PowerShell folder (installed app / tray start)."""

import os

import pytest

from app.agent import terminal

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows shell lookup")


@pytest.mark.asyncio
async def test_tools_on_the_registry_path_are_found_even_if_the_process_path_lacks_them(monkeypatch, tmp_path):
    """Node.js installed after the desktop started (or an app started with its own PATH): npm must still be found."""
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "fakenpm.cmd").write_text("@echo fake-npm-ran\r\n")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(terminal, "_registry_path_entries", lambda: [str(tools), str(tmp_path / "missing")])
    result = await terminal.run_command("fakenpm", tmp_path, 30)
    assert result.exit_code == 0 and "fake-npm-ran" in result.output, result.text(30)


def test_registry_path_is_read_and_merged_without_reordering(monkeypatch, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(); b.mkdir()
    monkeypatch.setattr(terminal, "_registry_path_entries", lambda: [str(a), str(b), str(a)])
    env = terminal.with_full_path({"Path": str(a)})
    assert env["Path"].split(os.pathsep) == [str(a), str(b)]


def test_the_real_registry_reader_finds_the_system_folders():
    entries = [e.lower() for e in terminal._registry_path_entries()]
    assert any(e.rstrip("\\").endswith("system32") for e in entries), entries


@pytest.mark.asyncio
async def test_command_runs_with_a_minimal_path(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    result = await terminal.run_command("echo hello; where.exe cmd", tmp_path, 30)
    assert result.exit_code == 0, result.text(30)
    assert "hello" in result.output
