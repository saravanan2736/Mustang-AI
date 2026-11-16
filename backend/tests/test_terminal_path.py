"""run_command must work even when the backend's own PATH has no PowerShell folder (installed app / tray start)."""

import os

import pytest

from app.agent import terminal

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows shell lookup")


@pytest.mark.asyncio
async def test_command_runs_with_a_minimal_path(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    result = await terminal.run_command("echo hello; where.exe cmd", tmp_path, 30)
    assert result.exit_code == 0, result.text(30)
    assert "hello" in result.output
