"""
Terminal access for agent mode (run_command): off by default, every command approved, never
covered by "approve all", bounded by a timeout / output cap / Stop, and a few system-level
commands refused even when approved.
"""

import asyncio
import json
import os
import time

import pytest

from app.agent import loop, terminal
from app.agent.registry import ToolContext, ToolError, available_tools, get_tool, validate_arguments
from app.agent.workspace import Workspace
from app.core.engine_base import ChatCompletionRequest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="run_command targets Windows PowerShell")


@pytest.fixture
def ctx(tmp_path):
    (tmp_path / "sub").mkdir()
    return ToolContext(workspace=Workspace(tmp_path), conversation_id="term", terminal=True)


# --- who gets the tool ------------------------------------------------------------------------

def test_run_command_is_offered_only_when_terminal_is_on_and_a_workspace_is_open(tmp_path):
    ws = Workspace(tmp_path)
    names = lambda c: {t.name for t in available_tools(c)}  # noqa: E731
    assert "run_command" not in names(ToolContext(workspace=ws))
    assert "run_command" in names(ToolContext(workspace=ws, terminal=True))
    assert "run_command" not in names(ToolContext(workspace=None, terminal=True))
    assert get_tool("run_command", ToolContext(workspace=ws)) is None


# --- refusals ---------------------------------------------------------------------------------

@pytest.mark.parametrize("command", [
    "Start-Process cmd -Verb RunAs", "runas /user:Administrator cmd", "shutdown /s /t 0", "Restart-Computer -Force",
    "diskpart", "Format-Volume -DriveLetter D", "format C:", "bcdedit /set x y", "Set-ExecutionPolicy Unrestricted",
    "reg add HKLM\\Software\\X /v a /d b", "reg delete HKCU\\Software\\X", "net user bob pass /add",
    "sc delete SomeService", "schtasks /create /tn x /tr y", "netsh advfirewall set allprofiles state off",
    "Remove-Item C:\\ -Recurse -Force", "rd /s /q D:\\", "del C:", "sudo rm -rf x",
])
def test_system_level_commands_are_refused(command):
    with pytest.raises(ToolError, match="Refused"):
        terminal.check_command(command)


@pytest.mark.parametrize("command", [
    "git status", "npm test", "python -m pytest -q", "dir", "Get-ChildItem -Recurse src",
    "Remove-Item build\\out.txt", "del C:\\Users\\me\\project\\temp.txt", "rd /s /q node_modules",
    "echo 'format is fine' > notes.txt", "cargo build --release",
])
def test_ordinary_commands_pass_the_check(command):
    terminal.check_command(command)


def test_empty_and_oversized_commands_are_refused():
    with pytest.raises(ToolError, match="Give the command"):
        terminal.check_command("   ")
    with pytest.raises(ToolError, match="too long"):
        terminal.check_command("x" * (terminal.MAX_COMMAND_CHARS + 1))


def test_secrets_are_removed_from_the_environment_the_command_gets():
    env = terminal.clean_environment({"PATH": "p", "OPENAI_API_KEY": "k", "GITHUB_TOKEN": "t", "DB_PASSWORD": "x",
                                      "MUSTANG_SESSION_TOKEN": "m", "LLAMA_API_KEY": "l", "HOME": "h"})
    assert env == {"PATH": "p", "HOME": "h"}


# --- running ----------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_command_runs_in_the_folder_and_returns_output_and_exit_code(ctx):
    res = await terminal.run_command("Write-Output hello; (Get-Location).Path", ctx.workspace.root / "sub", 30)
    assert res.exit_code == 0 and "hello" in res.output and res.output.strip().endswith("sub")
    assert res.text(30).startswith("Exit code: 0")
    bad = await terminal.run_command("exit 3", ctx.workspace.root, 30)
    assert bad.exit_code == 3 and bad.text(30).startswith("Exit code: 3")


@pytest.mark.asyncio
async def test_non_ascii_output_survives(ctx):
    res = await terminal.run_command("Write-Output 'café ₹ 日本'", ctx.workspace.root, 30)
    assert "café ₹ 日本" in res.output


@pytest.mark.asyncio
async def test_a_command_that_runs_too_long_is_stopped(ctx):
    t0 = time.time()
    res = await terminal.run_command("Start-Sleep -Seconds 60", ctx.workspace.root, 2)
    assert res.timed_out and time.time() - t0 < 20
    assert "did not finish within 2 s" in res.text(2)
    assert not terminal._running


@pytest.mark.asyncio
async def test_a_chatty_command_keeps_only_the_start_and_the_end(ctx):
    res = await terminal.run_command("1..4000 | ForEach-Object { 'line ' + $_ + ' ' + ('x' * 40) }", ctx.workspace.root, 60)
    assert res.exit_code == 0 and res.total_chars > 100_000
    assert len(res.output) < terminal.HEAD_CHARS + terminal.TAIL_CHARS + 200
    assert res.output.startswith("line 1 ") and "characters left out" in res.output and "line 4000" in res.output


@pytest.mark.asyncio
async def test_the_command_gets_no_secrets_and_no_input(ctx):
    env = {**terminal.clean_environment(), "MY_SECRET_KEY": "hunter2"}  # the caller passes the environment through the filter
    res = await terminal.run_command("Write-Output ('[' + $env:MY_SECRET_KEY + ']'); 'in:' + [Console]::In.ReadLine()",
                                     ctx.workspace.root, 30, env=env)
    assert "hunter2" not in res.output and "[]" in res.output, "the secret did not reach the command"
    assert "in:" in res.output  # reading input returns at once (no hang) because stdin is closed


@pytest.mark.asyncio
async def test_stop_ends_a_running_command_and_its_children(ctx):
    task = asyncio.create_task(terminal.run_command("Start-Sleep -Seconds 60", ctx.workspace.root, 120))
    for _ in range(100):
        if terminal._running:
            break
        await asyncio.sleep(0.05)
    t0 = time.time()
    assert terminal.kill_all() == 1
    res = await asyncio.wait_for(task, 20)
    assert res.stopped and not res.timed_out and time.time() - t0 < 15
    assert "stopped before it finished" in res.text(120)


# --- the tool: validation and approval --------------------------------------------------------

def test_arguments_are_validated(ctx):
    spec = get_tool("run_command", ctx)
    assert validate_arguments(spec, json.dumps({"command": "dir"}))["command"] == "dir"
    with pytest.raises(ToolError):
        validate_arguments(spec, json.dumps({}))
    with pytest.raises(ToolError, match="between 1 and 300"):
        validate_arguments(spec, json.dumps({"command": "dir", "timeout_seconds": 9999}))


@pytest.mark.asyncio
async def test_the_proposal_shows_the_exact_command_and_folder_and_is_always_asked(ctx):
    p = terminal._prepare_run({"command": "git status", "folder": "sub"}, ctx)
    assert p.always_ask and p.summary.startswith("Run in sub: git status")
    assert "$ git status" in p.diff and str(ctx.workspace.root / "sub") in p.diff


def test_a_folder_outside_the_workspace_or_a_file_is_refused(ctx):
    (ctx.workspace.root / "a.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ToolError):
        terminal._prepare_run({"command": "dir", "folder": ".."}, ctx)
    with pytest.raises(ToolError, match="not a folder"):
        terminal._prepare_run({"command": "dir", "folder": "a.txt"}, ctx)
    with pytest.raises(ToolError, match="Refused"):
        terminal._prepare_run({"command": "shutdown /s"}, ctx)


# --- the loop: approval is never skipped ------------------------------------------------------

RUN_A = ("run_command", json.dumps({"command": "Write-Output one"}))
RUN_B = ("run_command", json.dumps({"command": "Write-Output two"}))
CREATE = ("create_file", json.dumps({"path": "f.txt", "content": "x"}))


async def _run(engine, ctx, on_approval=None, **kw):
    events = []
    async for ev in loop.run_agent(engine, ChatCompletionRequest(messages=[{"role": "user", "content": "go"}]), ctx, **kw):
        events.append(ev)
        if ev.kind == "approval" and on_approval and not ev.extra.get("auto"):
            asyncio.get_running_loop().call_soon(on_approval, ev.call_id)
    return events


@pytest.mark.asyncio
async def test_a_command_waits_for_approval_even_with_auto_approve_on(scripted_engine, ctx):
    engine = scripted_engine([{"calls": [CREATE]}, {"calls": [RUN_A]}, {"text": "Done."}])
    asked = []

    def answer(cid):
        if loop.resolve_approval(cid, True):
            asked.append(cid)

    events = await _run(engine, ctx, answer, auto_approve=True)
    approvals = [e for e in events if e.kind == "approval"]
    assert [(e.name, e.extra["auto"]) for e in approvals] == [("create_file", True), ("run_command", False)]
    assert len(asked) == 1, "only the command waited for the user"
    out = next(e for e in events if e.kind == "tool_result" and e.name == "run_command")
    assert out.ok and "one" in out.text and out.text.startswith("Exit code: 0")


@pytest.mark.asyncio
async def test_approve_all_on_a_command_does_not_switch_on_auto_approval_for_later_ones(scripted_engine, ctx):
    engine = scripted_engine([{"calls": [RUN_A]}, {"calls": [RUN_B]}, {"text": "Done."}])
    asked = []

    def answer(cid):
        if loop.resolve_approval(cid, True, approve_all=True):
            asked.append(cid)

    events = await _run(engine, ctx, answer)
    assert len(asked) == 2, "the second command asked again"
    assert [e.extra["auto"] for e in events if e.kind == "approval"] == [False, False]
    assert not loop._approve_all


@pytest.mark.asyncio
async def test_a_denied_command_does_not_run(scripted_engine, ctx):
    marker = ctx.workspace.root / "ran.txt"
    cmd = ("run_command", json.dumps({"command": "Set-Content ran.txt yes"}))
    engine = scripted_engine([{"calls": [cmd]}, {"text": "OK."}])
    await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, False))
    assert not marker.exists()


@pytest.mark.asyncio
async def test_an_approved_command_really_runs_and_without_terminal_the_call_is_unknown(scripted_engine, ctx):
    cmd = ("run_command", json.dumps({"command": "Set-Content ran.txt yes"}))
    await _run(scripted_engine([{"calls": [cmd]}, {"text": "Done."}]), ctx, lambda cid: loop.resolve_approval(cid, True))
    assert (ctx.workspace.root / "ran.txt").exists()

    off = ToolContext(workspace=ctx.workspace, conversation_id="off", terminal=False)
    events = await _run(scripted_engine([{"calls": [cmd]}, {"text": "No."}]), off)
    res = next(e for e in events if e.kind == "tool_result")
    assert not res.ok and "unknown tool" in res.text


@pytest.mark.asyncio
async def test_the_prompt_tells_the_model_about_the_terminal_only_when_it_is_on(scripted_engine, ctx):
    on = scripted_engine([{"text": "hi"}])
    await _run(on, ctx)
    assert "run_command" in on.requests[0].messages[0].content and "cannot delete files or run programs" not in on.requests[0].messages[0].content
    off = scripted_engine([{"text": "hi"}])
    await _run(off, ToolContext(workspace=ctx.workspace, conversation_id="x"))
    assert "cannot delete files or run programs" in off.requests[0].messages[0].content


# --- the chat is saved with the setting; the request flag reaches the agent ---------------------

@pytest.mark.asyncio
async def test_terminal_setting_is_saved_with_the_conversation(async_client, tmp_path):
    created = (await async_client.post("/api/conversations", json={"title": "t", "agent_enabled": True, "workspace": str(tmp_path)})).json()
    detail = (await async_client.get(f"/api/conversations/{created['id']}")).json()
    assert detail["terminal_enabled"] is False
    res = await async_client.patch(f"/api/conversations/{created['id']}", json={"terminal_enabled": True})
    assert res.status_code == 200
    assert (await async_client.get(f"/api/conversations/{created['id']}")).json()["terminal_enabled"] is True
    await async_client.patch(f"/api/conversations/{created['id']}", json={"title": "renamed"})
    assert (await async_client.get(f"/api/conversations/{created['id']}")).json()["terminal_enabled"] is True, "other updates keep it"


@pytest.mark.asyncio
async def test_the_request_flag_offers_the_tool_and_the_default_does_not(async_client, scripted_engine, tmp_path):
    eng = scripted_engine([{"text": "a"}])
    await async_client.post("/api/chat/completions", json={
        "conversation_id": "t1", "messages": [{"role": "user", "content": "hi"}], "agent": {"workspace": str(tmp_path)}})
    assert "run_command" not in [t.function.name for t in eng.requests[0].tools]
    eng2 = scripted_engine([{"text": "b"}])
    await async_client.post("/api/chat/completions", json={
        "conversation_id": "t2", "messages": [{"role": "user", "content": "hi"}],
        "agent": {"workspace": str(tmp_path), "terminal": True}})
    assert "run_command" in [t.function.name for t in eng2.requests[0].tools]


@pytest.mark.asyncio
async def test_a_programs_own_exit_code_is_reported_not_a_generic_1(ctx):
    root = ctx.workspace.root
    assert (await terminal.run_command("cmd /c exit 5", root, 30)).exit_code == 5
    assert (await terminal.run_command("cmd /c exit 0", root, 30)).exit_code == 0
    assert (await terminal.run_command("Get-Item does_not_exist_zzz", root, 30)).exit_code == 1, "a failed cmdlet is a failure"
    assert (await terminal.run_command("cmd /c exit 7  # a trailing comment", root, 30)).exit_code == 7
    assert (await terminal.run_command("cmd /c exit 4; Write-Output after", root, 30)).exit_code == 4, "a program's failure is not hidden by a later cmdlet"


@pytest.mark.asyncio
async def test_a_streak_of_failing_commands_gets_a_warning_and_then_a_wrap_up(scripted_engine, ctx):
    fail = lambda i: ("run_command", json.dumps({"command": f"Write-Output try{i}; exit 3"}))  # noqa: E731
    engine = scripted_engine([{"calls": [fail(i)]} for i in range(1, loop.COMMAND_STREAK_STOP + 2)] + [{"text": "It keeps failing; here is why."}])
    events = await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True))
    results = [e for e in events if e.kind == "tool_result"]
    assert len(results) == loop.COMMAND_STREAK_STOP, "the reply stopped using tools after the streak"
    assert "commands in a row have failed" not in results[1].text
    assert "3 commands in a row have failed" in results[2].text
    done = events[-1]
    assert done.kind == "done" and done.reason == "tool_errors"


@pytest.mark.asyncio
async def test_a_working_command_resets_the_failure_streak(scripted_engine, ctx):
    bad = lambda i: ("run_command", json.dumps({"command": f"Write-Output bad{i}; exit 3"}))  # noqa: E731
    good = ("run_command", json.dumps({"command": "Write-Output fine"}))
    plan = [bad(1), bad(2), good, bad(3), bad(4), good]
    engine = scripted_engine([{"calls": [c]} for c in plan] + [{"text": "Done."}])
    events = await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True))
    assert not any("commands in a row have failed" in e.text for e in events if e.kind == "tool_result")
    assert events[-1].reason is None


def test_the_prompt_says_to_write_files_with_create_file_not_the_shell():
    assert "ONLY with create_file and edit_file" in loop.TERMINAL_ON and "npm create vite" in loop.TERMINAL_ON


def test_agents_md_is_added_to_the_prompt_and_capped(tmp_path):
    from app.core.engine_base import ChatMessage
    ws = Workspace(tmp_path)
    ctx_ = ToolContext(workspace=ws, terminal=True)
    msgs = [ChatMessage(role="user", content="hi")]
    assert "Project notes" not in loop._with_agent_prompt(msgs, ctx_)[0].content
    (tmp_path / "AGENTS.md").write_text("Run tests with `pytest -q`.\n" + "x" * 5000, encoding="utf-8")
    prompt = loop._with_agent_prompt(msgs, ctx_)[0].content
    assert "Project notes from AGENTS.md" in prompt and "pytest -q" in prompt and "[cut]" in prompt
    assert len(prompt) < len(loop.TERMINAL_ON) + loop.PROJECT_NOTE_CHARS + 6000
    (tmp_path / "AGENTS.md").unlink()
    (tmp_path / "CLAUDE.md").write_text("Use tabs.", encoding="utf-8")
    assert "Project notes from CLAUDE.md" in loop._with_agent_prompt(msgs, ctx_)[0].content


def test_source_files_can_be_written_and_dangerous_ones_never(tmp_path):
    from app.agent import tools
    ws = Workspace(tmp_path)
    plain = ToolContext(workspace=ws, conversation_id="p")
    term = ToolContext(workspace=ws, conversation_id="t", terminal=True)
    tools._prepare_create("vite.config.js", "export default {}", plain)  # web projects are .js
    tools._prepare_create("vite.config.js", "export default {}", term)
    for name in ("setup.ps1", "build.bat", "run.cmd"):  # shell scripts: only with Terminal on
        with pytest.raises(ToolError, match="Terminal"):
            tools._prepare_create(name, "x", plain)
        tools._prepare_create(name, "x", term)
    for name in ("a.exe", "a.vbs", "a.msi", "a.lnk", "a.reg", "a.dll", "a.hta", "a.jse"):  # never
        for c in (plain, term):
            with pytest.raises(ToolError, match="program and script"):
                tools._prepare_create(name, "x", c)


@pytest.mark.asyncio
async def test_editing_an_existing_js_file_works(scripted_engine, ctx):
    (ctx.workspace.root / "vite.config.js").write_text("export default { a: 1 }\n", encoding="utf-8")
    edit = ("edit_file", json.dumps({"path": "vite.config.js", "old_text": "a: 1", "new_text": "a: 2"}))
    events = await _run(scripted_engine([{"calls": [edit]}, {"text": "Done."}]), ctx, lambda cid: loop.resolve_approval(cid, True),
                        auto_approve=True)
    res = next(e for e in events if e.kind == "tool_result")
    assert res.ok, res.text
    assert "a: 2" in (ctx.workspace.root / "vite.config.js").read_text(encoding="utf-8")


CUT = {"error": 'llama-server error 500: {"error":{"code":500,"message":"Failed to parse tool call arguments as JSON: x"}}'}


@pytest.mark.asyncio
async def test_a_tool_call_cut_off_by_the_token_limit_is_retried_not_fatal(scripted_engine, ctx):
    make = ("create_file", json.dumps({"path": "src/A.jsx", "content": "export const A = () => null\n"}))
    engine = scripted_engine([CUT, {"calls": [make]}, {"text": "Done."}])
    events = await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True), auto_approve=True)
    assert (ctx.workspace.root / "src" / "A.jsx").exists()
    assert events[-1].kind == "done" and events[-1].reason is None
    retry = engine.requests[1].messages[-1]
    assert retry.role == "user" and "could not be read" in retry.content and "FENCED BLOCK" in retry.content


@pytest.mark.asyncio
async def test_repeated_cut_offs_end_with_an_explanation_and_other_engine_errors_still_raise(scripted_engine, ctx):
    engine = scripted_engine([CUT, CUT, CUT, {"text": "The file was too big to write in one go."}])
    events = await _run(engine, ctx)
    assert events[-1].reason == "tool_errors"
    with pytest.raises(RuntimeError, match="out of memory"):
        await _run(scripted_engine([{"error": "llama-server error 500: out of memory"}]), ctx)


@pytest.mark.asyncio
async def test_colour_codes_are_removed_from_command_output(ctx):
    cmd = "[Console]::Out.Write([char]27 + '[31mred error' + [char]27 + '[0m' + [char]10 + 'plain')"
    res = await terminal.run_command(cmd, ctx.workspace.root, 20)
    assert "red error" in res.output and "plain" in res.output and "\x1b" not in res.output and "[31m" not in res.output


@pytest.mark.asyncio
async def test_commands_run_with_plain_output_settings(ctx):
    res = await terminal.run_command("Write-Output \"$env:NO_COLOR|$env:CI\"", ctx.workspace.root, 20)
    assert "1|1" in res.output


def test_a_redundant_leading_cd_is_dropped_only_when_it_names_the_folder_it_runs_in(tmp_path):
    ws = Workspace(tmp_path)
    app_dir = tmp_path / "app"
    (app_dir / "inner").mkdir(parents=True)
    drop = terminal.drop_redundant_cd
    assert drop("cd app && npm run build", app_dir, ws) == ("npm run build", True)
    assert drop('cd "app"; npm run build', app_dir, ws) == ("npm run build", True)
    assert drop("Set-Location app; npm test", app_dir, ws) == ("npm test", True)
    assert drop("cd inner && npm run build", app_dir, ws)[1] is False  # a real sub-folder: keep it
    assert drop("cd other && ls", app_dir, ws)[1] is False  # not this folder: the command fails on its own
    assert drop("cd app && npm run build", tmp_path, ws)[1] is False  # from the top, app exists: keep
    assert drop("npm run build", app_dir, ws) == ("npm run build", False)


@pytest.mark.asyncio
async def test_the_proposal_shows_that_the_cd_was_left_out_and_the_command_runs(scripted_engine, ctx):
    (ctx.workspace.root / "app").mkdir()
    cmd = ("run_command", json.dumps({"command": "cd app && Write-Output ran-in-app", "folder": "app"}))
    events = await _run(scripted_engine([{"calls": [cmd]}, {"text": "Done."}]), ctx, lambda cid: loop.resolve_approval(cid, True))
    approval = next(e for e in events if e.kind == "approval")
    assert "leading cd was left out" in approval.extra["diff"]
    out = next(e for e in events if e.kind == "tool_result")
    assert out.text.startswith("Exit code: 0") and "ran-in-app" in out.text


@pytest.mark.asyncio
async def test_rereading_a_file_with_nothing_changed_gets_a_hint(scripted_engine, ctx):
    (ctx.workspace.root / "App.tsx").write_text("export const a = 1\n", encoding="utf-8")
    read = lambda a, b: ("read_file", json.dumps({"path": "App.tsx", "start_line": a, "end_line": b}))  # noqa: E731
    engine = scripted_engine([{"calls": [read(1, 1)]}, {"calls": [read(1, 2)]}, {"calls": [read(1, 3)]}, {"text": "ok"}])
    events = await _run(engine, ctx)
    results = [e.text for e in events if e.kind == "tool_result"]
    assert "times with nothing changed" not in results[1]
    assert "3 times with nothing changed" in results[2]


def test_create_file_refuses_a_name_that_differs_only_in_case_from_an_existing_file(tmp_path):
    from app.agent import tools
    ctx_ = ToolContext(workspace=Workspace(tmp_path), conversation_id="case")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "hero.tsx").write_text("x", encoding="utf-8")
    with pytest.raises(ToolError, match="already exists.*'hero.tsx'"):
        tools._prepare_create("src/Hero.tsx", "y", ctx_)
    tools._prepare_create("src/hero.tsx", "y", ctx_)  # the exact name replaces it, as before


MAKE_JSX = ("create_file", json.dumps({"path": "src/App.jsx", "content": "export default () => null\n"}))
BUILD_OK = ("run_command", json.dumps({"command": "Write-Output build-ok"}))
BUILD_BAD = ("run_command", json.dumps({"command": "Write-Output build-failed; exit 2"}))


@pytest.mark.asyncio
async def test_finishing_after_writing_code_without_a_build_gets_one_reminder(scripted_engine, ctx):
    engine = scripted_engine([{"calls": [MAKE_JSX]}, {"text": "All done!"}, {"calls": [BUILD_OK]}, {"text": "Built fine."}])
    events = await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True), auto_approve=True)
    assert events[-1].kind == "done" and events[-1].reason is None
    assert len(engine.requests) == 4
    reminder = engine.requests[2].messages[-1]
    assert reminder.role == "user" and "have not run a successful build" in reminder.content
    assert any(e.kind == "tool_result" and e.name == "run_command" and e.ok for e in events)


@pytest.mark.asyncio
async def test_no_reminder_without_code_changes_or_without_terminal_or_after_a_passing_build(scripted_engine, ctx, tmp_path):
    notes = ("create_file", json.dumps({"path": "NOTES.md", "content": "hi\n"}))
    engine = scripted_engine([{"calls": [notes]}, {"text": "Done."}])
    await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True), auto_approve=True)
    assert len(engine.requests) == 2, "a markdown note is not code"

    no_term = ToolContext(workspace=ctx.workspace, conversation_id="nt", terminal=False)
    engine = scripted_engine([{"calls": [MAKE_JSX]}, {"text": "Done."}])
    await _run(engine, no_term, auto_approve=True)
    assert len(engine.requests) == 2, "without Terminal there is nothing to run"

    fresh = ("create_file", json.dumps({"path": "src/Other.jsx", "content": "export default () => 1\n"}))
    engine = scripted_engine([{"calls": [fresh]}, {"calls": [BUILD_OK]}, {"text": "Done."}])
    await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True), auto_approve=True)
    assert len(engine.requests) == 3, "it already built successfully after the last change"


@pytest.mark.asyncio
async def test_a_failing_build_keeps_the_reminder_but_it_gives_up_after_two(scripted_engine, ctx):
    engine = scripted_engine([{"calls": [MAKE_JSX]}, {"calls": [BUILD_BAD]}, {"text": "Done?"}, {"text": "Still done."},
                              {"text": "Really done."}])
    events = await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True), auto_approve=True)
    reminders = [r for r in engine.requests for m in r.messages[-1:] if m.role == "user" and "have not run a successful" in m.content]
    assert len(reminders) == loop.MAX_VERIFY_NUDGES
    assert events[-1].kind == "done"


@pytest.mark.asyncio
async def test_a_broken_call_on_the_final_turn_ends_the_reply_instead_of_crashing(scripted_engine, ctx):
    ok_but_failing = ("run_command", json.dumps({"command": "Write-Output x; exit 4"}))
    # A streak of failed commands forces the wrap-up turn; there the model writes another broken call and the engine answers 500.
    script = [{"calls": [("run_command", json.dumps({"command": f"Write-Output n{i}; exit 4"}))]} for i in range(loop.COMMAND_STREAK_STOP)] + [CUT]
    engine = scripted_engine(script)
    events = await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True))
    assert events[-1].kind == "done" and events[-1].reason == "tool_errors"
    assert any(e.kind == "content" and "couldn't finish" in e.text for e in events)


RESTARTED = {"error": "The model engine stopped responding and is being restarted. Please send your message again in a moment."}


@pytest.mark.asyncio
async def test_a_hung_engine_that_restarts_does_not_end_the_run(scripted_engine, ctx):
    make = ("create_file", json.dumps({"path": "notes.txt", "content": "x\n"}))
    engine = scripted_engine([{"calls": [make]}, RESTARTED, {"text": "Done after the restart."}])
    events = await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True), auto_approve=True)
    assert events[-1].kind == "done" and events[-1].reason is None
    assert (ctx.workspace.root / "notes.txt").exists()
    # the turn was asked again with the same history (nothing was lost or added)
    assert [m.role for m in engine.requests[1].messages] == [m.role for m in engine.requests[2].messages]


@pytest.mark.asyncio
async def test_engine_restarts_are_retried_only_twice(scripted_engine, ctx):
    engine = scripted_engine([RESTARTED, RESTARTED, RESTARTED])
    with pytest.raises(RuntimeError, match="stopped responding"):
        await _run(engine, ctx)
    assert len(engine.requests) == loop.MAX_ENGINE_RETRIES + 1


FULL = {"error": 'llama-server error 400: {"error":{"code":400,"message":"request (16398 tokens) exceeds the available context size (16384 tokens), try increasing it","type":"exceed_context_size_error"}}'}


@pytest.mark.asyncio
async def test_a_prompt_that_does_not_fit_is_shrunk_and_asked_again(scripted_engine, ctx):
    big = "x" * 5000
    make = lambda i: ("create_file", json.dumps({"path": f"f{i}.txt", "content": big}))  # noqa: E731
    read = ("read_file", json.dumps({"path": "f1.txt"}))
    engine = scripted_engine([{"calls": [make(1)]}, {"calls": [make(2)]}, {"calls": [make(3)]}, {"calls": [read]}, FULL, {"text": "Done."}])
    events = await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True), auto_approve=True)
    assert events[-1].kind == "done" and events[-1].reason is None
    full_size = lambda req: sum(len(m.content or "") + sum(len(c.function.arguments) for c in (m.tool_calls or [])) for m in req.messages)  # noqa: E731
    before, after = engine.requests[4], engine.requests[5]  # the request that failed, and its retry
    assert full_size(after) < full_size(before) - 4000
    assert "omitted: already written to disk" in "".join(c.function.arguments for m in after.messages for c in (m.tool_calls or []))
    assert after.messages[-1].role == "tool", "the newest messages are untouched"


@pytest.mark.asyncio
async def test_context_errors_give_up_when_nothing_can_be_shrunk(scripted_engine, ctx):
    with pytest.raises(RuntimeError, match="exceeds the available context"):
        await _run(scripted_engine([FULL]), ctx)


def _with_context(engine, n_ctx):
    from app.core.engine_base import EngineState, EngineStatus

    async def status():
        return EngineStatus(state=EngineState.READY, model_name="scripted.gguf", context_size=n_ctx)
    engine.get_status = status
    return engine


@pytest.mark.asyncio
async def test_a_reply_is_never_allowed_more_tokens_than_the_context_has_room_for(scripted_engine, ctx):
    engine = _with_context(scripted_engine([{"text": "Hi."}]), 6000)
    events = await _run(engine, ctx)
    req = engine.requests[0]
    assert events[-1].reason is None
    assert 1024 <= req.max_tokens < loop.AGENT_MIN_TOKENS
    assert loop.estimate_tokens(req.messages, req.tools) + req.max_tokens <= 6000 - loop.CONTEXT_MARGIN + 1


@pytest.mark.asyncio
async def test_a_long_history_does_not_squeeze_the_reply_while_the_engine_can_trim_it(scripted_engine, ctx):
    """The engine drops/shortens old history itself, so the reply allowance follows what will really be sent: a chat
    with lots of old tool output must still leave room for a whole file."""
    big = "y" * 4000
    make = lambda i: ("create_file", json.dumps({"path": f"g{i}.txt", "content": big}))  # noqa: E731
    script = [{"calls": [make(i)]} for i in range(1, 6)] + [{"text": "Done."}]
    engine = _with_context(scripted_engine(script), 16384)
    await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True), auto_approve=True)
    assert all(r.max_tokens >= 4096 for r in engine.requests), [r.max_tokens for r in engine.requests]


def test_make_room_leaves_requests_alone_when_the_window_is_unknown_or_roomy():
    from app.core.engine_base import ChatMessage
    msgs = [ChatMessage(role="user", content="hi")]
    assert loop.make_room(msgs, [], 6144, 0) == 6144
    assert loop.make_room(msgs, [], 6144, 32768) == 6144


FENCE = "```"


@pytest.mark.asyncio
async def test_a_file_written_as_a_fenced_block_is_saved_exactly_as_written(scripted_engine, ctx):
    code = 'const a = "x"\nexport default () => <div className="box">{a}</div>\n'
    reply = f"I'll create the page.\n{FENCE}jsx path=src/App.jsx\n{code}{FENCE}\nThat is the file."
    engine = scripted_engine([{"text": reply}, {"text": "Created it."}])
    events = await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True), auto_approve=True)
    assert (ctx.workspace.root / "src" / "App.jsx").read_text(encoding="utf-8") == code
    kinds = [e.kind for e in events]
    assert kinds.index("content_reset") < kinds.index("tool_call")
    call = next(e for e in events if e.kind == "tool_call")
    assert call.name == "create_file" and call.call_id.startswith("fence_")
    turn = next(e for e in events if e.kind == "assistant_turn")
    assert FENCE not in turn.message.content and "[file src/App.jsx]" in turn.message.content
    assert events[-1].kind == "done" and events[-1].reason is None


@pytest.mark.asyncio
async def test_several_fenced_files_in_one_reply_are_all_saved_up_to_the_limit(scripted_engine, ctx):
    blocks = "\n".join(f"{FENCE}js path=f{i}.js\nexport const n = {i}\n{FENCE}" for i in range(6))
    engine = scripted_engine([{"text": blocks}, {"text": "ok"}])
    await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True), auto_approve=True)
    written = sorted(p.name for p in ctx.workspace.root.glob("f*.js"))
    assert written == [f"f{i}.js" for i in range(loop.MAX_FENCED_FILES)]


@pytest.mark.asyncio
async def test_ordinary_code_blocks_and_chats_without_a_workspace_are_left_alone(scripted_engine, ctx):
    answer = f"Example:\n{FENCE}js\nconsole.log(1)\n{FENCE}\nand an unfinished one {FENCE}jsx path=x.jsx\nconst a = 1"
    engine = scripted_engine([{"text": answer}])
    events = await _run(engine, ctx)
    assert not any(e.kind in ("content_reset", "tool_call") for e in events)
    assert not list(ctx.workspace.root.glob("x.jsx"))
    no_ws = ToolContext(workspace=None, conversation_id="n")
    engine = scripted_engine([{"text": f"{FENCE}js path=a.js\nx\n{FENCE}"}])
    events = await _run(engine, no_ws)
    assert not any(e.kind == "tool_call" for e in events)


@pytest.mark.asyncio
async def test_a_fenced_file_outside_the_workspace_is_refused_like_any_create_file(scripted_engine, ctx):
    engine = scripted_engine([{"text": f"{FENCE}js path=../evil.js\nx\n{FENCE}"}, {"text": "ok"}])
    events = await _run(engine, ctx, lambda cid: loop.resolve_approval(cid, True), auto_approve=True)
    res = next(e for e in events if e.kind == "tool_result")
    assert not res.ok
    assert not (ctx.workspace.root.parent / "evil.js").exists()


def test_make_room_gives_the_reply_what_the_fitted_prompt_leaves_and_never_less_than_the_minimum():
    from app.core.engine_base import ChatMessage
    huge = [ChatMessage(role="user", content="x" * 200000)]  # the current turn alone is too big to trim
    assert loop.make_room(huge, [], 6144, 16384) == loop.MIN_GENERATION
    some = [ChatMessage(role="user", content="x" * 30000)]  # about 10000 tokens at 3 characters per token
    allowed = loop.make_room(some, [], 6144, 16384)
    assert loop.MIN_GENERATION <= allowed <= 6144 and allowed < 6144


async def _run_prompt(engine, ctx, prompt, on_approval=None, **kw):
    events = []
    async for ev in loop.run_agent(engine, ChatCompletionRequest(messages=[{"role": "user", "content": prompt}]), ctx, **kw):
        events.append(ev)
        if ev.kind == "approval" and on_approval and not ev.extra.get("auto"):
            asyncio.get_running_loop().call_soon(on_approval, ev.call_id)
    return events


def _cmd(text):
    return ("run_command", json.dumps({"command": f"Write-Output {text}"}))


@pytest.mark.asyncio
async def test_reporting_success_without_writing_any_code_for_a_create_request_gets_one_reminder(scripted_engine, ctx):
    steps = [{"calls": [_cmd("scaffold")]}, {"calls": [_cmd("install")]}, {"calls": [_cmd("build-ok")]}]
    engine = scripted_engine(steps + [{"text": "The portfolio is ready!"}, {"calls": [MAKE_JSX]}, {"calls": [_cmd("build-again")]},
                                      {"text": "Now it is."}])
    events = await _run_prompt(engine, ctx, "Create a portfolio website", lambda cid: loop.resolve_approval(cid, True), auto_approve=True)
    assert (ctx.workspace.root / "src" / "App.jsx").exists()
    reminder = engine.requests[4].messages[-1]
    assert reminder.role == "user" and "did not create or change any code file" in reminder.content
    assert events[-1].kind == "done" and events[-1].reason is None


@pytest.mark.asyncio
async def test_no_code_reminder_only_for_create_requests_after_several_steps_and_only_once(scripted_engine, ctx):
    approve = lambda cid: loop.resolve_approval(cid, True)  # noqa: E731
    three = [{"calls": [_cmd(t)]} for t in ("a", "b", "c")]
    # a question, not a create request: no reminder
    engine = scripted_engine(three + [{"text": "Here is the answer."}])
    await _run_prompt(engine, ctx, "Explain what these commands do", approve)
    assert len(engine.requests) == 4
    # too few steps: no reminder
    engine = scripted_engine([{"calls": [_cmd("a")]}, {"text": "Done."}])
    await _run_prompt(engine, ctx, "Create a site", approve)
    assert len(engine.requests) == 2
    # reminded once, then allowed to finish even if it still writes nothing
    engine = scripted_engine(three + [{"text": "Done."}, {"text": "Nothing needed changing."}])
    events = await _run_prompt(engine, ctx, "Build a landing page", approve)
    assert len(engine.requests) == 5 and events[-1].kind == "done"


BAD_WRITE = ("create_file", '{"path": "src/App.jsx", "content": "unterminated')


@pytest.mark.asyncio
async def test_finishing_right_after_a_failed_file_write_gets_a_reminder_once(scripted_engine, ctx):
    approve = lambda cid: loop.resolve_approval(cid, True)  # noqa: E731
    engine = scripted_engine([{"calls": [BAD_WRITE]}, {"text": "The site is ready!"}, {"calls": [MAKE_JSX]}, {"text": "Written."}])
    events = await _run_prompt(engine, ctx, "Write the app", approve, auto_approve=True)
    assert (ctx.workspace.root / "src" / "App.jsx").exists()
    note = engine.requests[2].messages[-1]
    assert note.role == "user" and "failed and the files were NOT written: src/app.jsx" in note.content
    # a model that keeps just talking is reminded at most MAX_VERIFY_NUDGES times, then allowed to finish
    engine = scripted_engine([{"calls": [BAD_WRITE]}, {"text": "Ready."}, {"text": "Really ready."}])
    events = await _run_prompt(engine, ctx, "Write the app", approve, auto_approve=True)
    assert len(engine.requests) == loop.MAX_VERIFY_NUDGES + 2 and events[-1].kind == "done"


@pytest.mark.asyncio
async def test_a_config_file_edit_does_not_count_as_writing_the_code(scripted_engine, ctx):
    approve = lambda cid: loop.resolve_approval(cid, True)  # noqa: E731
    (ctx.workspace.root / "vite.config.js").write_text("export default {}\n", encoding="utf-8")
    cfg = ("edit_file", json.dumps({"path": "vite.config.js", "old_text": "{}", "new_text": "{ a: 1 }"}))
    engine = scripted_engine([{"calls": [_cmd("a")]}, {"calls": [_cmd("b")]}, {"calls": [cfg]}, {"text": "Ready!"}, {"text": "I changed only the config."}])
    await _run_prompt(engine, ctx, "Create a site", approve, auto_approve=True)
    assert "did not create or change any code file" in engine.requests[4].messages[-1].content


@pytest.mark.asyncio
async def test_a_failed_command_that_names_a_source_line_shows_the_code_around_it(scripted_engine, ctx):
    src = ctx.workspace.root / "src"
    src.mkdir()
    (src / "Footer.jsx").write_text("\n".join(f"line {i}" for i in range(1, 21)) + "\n", encoding="utf-8")
    (ctx.workspace.root / "node_modules" / "pkg").mkdir(parents=True)
    (ctx.workspace.root / "node_modules" / "pkg" / "x.js").write_text("a\nb\nc\n", encoding="utf-8")
    cmd = ("run_command", json.dumps({"command": "Write-Output 'src/Footer.jsx:8:13 Unexpected token'; "
                                                  "Write-Output 'node_modules/pkg/x.js:2:1 hmm'; Write-Output 'nope/missing.js:3'; exit 1"}))
    events = await _run_prompt(scripted_engine([{"calls": [cmd]}, {"text": "ok"}]), ctx, "fix it", lambda cid: loop.resolve_approval(cid, True))
    out = next(e for e in events if e.kind == "tool_result").text
    assert out.startswith("Exit code: 1")
    assert "Source around src/Footer.jsx:8:" in out
    assert ">    8 | line 8" in out and "     2 | line 2" in out and "    14 | line 14" in out
    assert "node_modules" not in out.split("Source around", 1)[1] and "missing.js" not in out.split("Source around", 1)[1]


@pytest.mark.asyncio
async def test_a_command_that_succeeds_gets_no_source_context(ctx):
    (ctx.workspace.root / "a.py").write_text("x = 1\n", encoding="utf-8")
    ok = await terminal.run_command("Write-Output 'a.py:1 fine'", ctx.workspace.root, 20)
    assert ok.exit_code == 0
    assert terminal.source_context("File \"" + str(ctx.workspace.root / "a.py") + "\", line 1", ctx.workspace.root, ctx.workspace).startswith("\n\nSource around a.py:1:")
    assert terminal.source_context("see ../outside.py:3", ctx.workspace.root, ctx.workspace) == ""


@pytest.mark.asyncio
async def test_writing_some_other_file_does_not_hide_a_failed_write_and_styles_are_not_the_code(scripted_engine, ctx):
    """Run 40: App.jsx failed (broken JSON), a README write succeeded, App.css was edited: it still reported success."""
    approve = lambda cid: loop.resolve_approval(cid, True)  # noqa: E731
    css = ctx.workspace.root / "App.css"
    css.write_text("a { color: red }\n", encoding="utf-8")
    edit_css = ("edit_file", json.dumps({"path": "App.css", "old_text": "red", "new_text": "blue"}))
    readme = ("create_file", json.dumps({"path": "README.md", "content": "# x\n"}))
    script = [{"calls": [_cmd("a")]}, {"calls": [_cmd("b")]}, {"calls": [BAD_WRITE]}, {"calls": [edit_css]}, {"calls": [readme]},
              {"text": "Everything is ready!"}, {"calls": [MAKE_JSX]}, {"text": "Now it is written."}]
    engine = scripted_engine(script)
    events = await _run_prompt(engine, ctx, "Create a site", approve, auto_approve=True)
    reminder = engine.requests[6].messages[-1]
    assert reminder.role == "user" and "src/app.jsx" in reminder.content
    assert (ctx.workspace.root / "src" / "App.jsx").exists()
    assert events[-1].kind == "done"
    # once the same file is written, nothing is left to remind about
    engine = scripted_engine([{"calls": [BAD_WRITE]}, {"calls": [MAKE_JSX]}, {"text": "Done."}])
    await _run_prompt(engine, ctx, "Write the app", approve, auto_approve=True)
    assert len(engine.requests) == 3


@pytest.mark.asyncio
async def test_a_file_that_imports_a_missing_file_blocks_the_success_report_until_it_exists(scripted_engine, ctx):
    approve = lambda cid: loop.resolve_approval(cid, True)  # noqa: E731
    app = ("create_file", json.dumps({"path": "src/App.jsx", "content": "import Contact from './components/Contact'\nexport default () => <Contact />\n"}))
    contact = ("create_file", json.dumps({"path": "src/components/Contact.jsx", "content": "export default () => <p>hi</p>\n"}))
    engine = scripted_engine([{"calls": [app]}, {"calls": [_cmd("build-ok")]}, {"text": "All done!"},
                              {"calls": [contact]}, {"calls": [_cmd("build-ok2")]}, {"text": "Now it is."}])
    events = await _run_prompt(engine, ctx, "Write the app", approve, auto_approve=True)
    note = engine.requests[3].messages[-1]
    assert note.role == "user" and "import files that do not exist" in note.content and "./components/Contact" in note.content
    assert (ctx.workspace.root / "src" / "components" / "Contact.jsx").exists()
    assert events[-1].kind == "done" and events[-1].reason is None


@pytest.mark.asyncio
async def test_missing_import_reminders_stop_after_two(scripted_engine, ctx):
    approve = lambda cid: loop.resolve_approval(cid, True)  # noqa: E731
    app = ("create_file", json.dumps({"path": "src/App.jsx", "content": "import X from './nope'\nexport default X\n"}))
    engine = scripted_engine([{"calls": [app]}, {"text": "Done."}, {"text": "Done again."}, {"text": "Done a third time."}, {"text": "x"}])
    events = await _run_prompt(engine, ctx, "Write the app", approve, auto_approve=True)
    reminders = [r for r in engine.requests if r.messages[-1].role == "user" and "import files that do not exist" in r.messages[-1].content]
    assert len(reminders) == loop.MAX_VERIFY_NUDGES and events[-1].kind == "done"


@pytest.mark.asyncio
async def test_components_that_the_page_never_imports_block_the_success_report(scripted_engine, ctx):
    approve = lambda cid: loop.resolve_approval(cid, True)  # noqa: E731
    root = ctx.workspace.root
    (root / "src").mkdir()
    (root / "index.html").write_text('<div id="root"></div><script type="module" src="/src/main.jsx"></script>', encoding="utf-8")
    (root / "src" / "main.jsx").write_text("import App from './App.jsx'\n", encoding="utf-8")
    (root / "src" / "App.jsx").write_text("export default () => 'stock'\n", encoding="utf-8")
    hero = ("create_file", json.dumps({"path": "src/Hero.jsx", "content": "export default () => <h1>Alex</h1>\n"}))
    wire = ("create_file", json.dumps({"path": "src/App.jsx", "content": "import Hero from './Hero'\nexport default () => <Hero />\n"}))
    engine = scripted_engine([{"calls": [hero]}, {"calls": [_cmd("build-ok")]}, {"text": "Portfolio ready!"}, {"calls": [wire]},
                              {"calls": [_cmd("build-ok2")]}, {"text": "Now the page uses it."}])
    events = await _run_prompt(engine, ctx, "Write the app", approve, auto_approve=True)
    note = engine.requests[3].messages[-1]
    assert note.role == "user" and "never used by the page" in note.content and "src/Hero.jsx" in note.content
    assert events[-1].kind == "done" and events[-1].reason is None
