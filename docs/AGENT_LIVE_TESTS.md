# Agent mode: live tests with a local model

Task given to the agent (a real request that failed in the installed app): *"Create a portfolio website for a Junior
AI engineer with mock data ... 5 projects ... Use react vite and tailwind css."*

Model: Huihui Qwen3.5 9B (Q4_K_M), 16,384 context, on an RTX 5050 (8 GB). Terminal on, a scratch workspace,
file changes and commands auto-approved by the test script. The script is not part of the product; it calls the
same `run_agent` loop the app uses. The process PATH was cut down to the Windows folders to imitate the installed
app, which could not find `node`/`npm`.

## What the first real failure showed

The saved chat from the installed app (50+ steps, no project) had three separate causes:

1. `npm` and `node` were "not recognized": the app's PATH did not contain Node.js.
2. The model then spent ~25 commands fighting PowerShell/Node quoting to write files through the shell.
3. Nothing stopped the loop: failed commands (exit code 1) were not counted as failures.

## Fixes made, and what each live run showed

| Run | Result |
|---|---|
| Before | No project. `npm` not found, quoting loop |
| 1 | Scaffold (`npm create vite`) and `npm install tailwindcss @tailwindcss/vite` worked. Stopped when `edit_file` refused `vite.config.js` ("no program or script files (.js)") |
| 2 | `.js` allowed. Died when a long tool call was broken and llama-server answered 500 ("Failed to parse tool call arguments"), which crashed the whole run |
| 3 | Broken calls are retried; the model split the page into components (about 15 source files) and ran `npm run build`, which failed on one wrong CSS import; step limit reached before the fix |
| 4 | Colour codes in build output stripped. The model chose the TypeScript template, created `hero.tsx` and `Hero.tsx` (same file on Windows), then re-read `App.tsx` 13 times |
| 5 | Wrote 8 components; the test harness hung after the engine process exited |
| 7 | Crashed on the final no-tools turn: the model's JSON had an unescaped double quote (not a token cut-off, as I had assumed) |
| 8 | **Built.** 6 components + mock data, the agent's own `npm run build` passed (exit 0), my independent build passed (exit 0, 32 kB of Tailwind CSS), and the served page showed hero, About, Skills, 5 projects and Contact. The harness then hung after the engine was restarted |
| 9 | Independent build passed. The run itself crashed at step 25: the prompt grew to 16,398 tokens against a 16,384 context (llama-server 400) |
| 10 | Stopped after 18 steps with "repeated_calls" while still on the stock template: a failed whole-file edit, then re-reads of the same file were treated as a loop |
| 11 | **Finished by itself** in 28 steps / 210 s: scaffold, Tailwind install, mock data (5 projects), `App.jsx`, styles, three in-loop builds that passed, a final summary. Independent build exit 0; the served page has hero, About, 5 named projects, tech stack and contact |

Runs 8 and 11 are the same task on the same model, with the fixes below in place at the time; runs 3-5, 7, 9 and 10 each
stopped on a different failure that was then fixed. Eleven runs on one task and one model are evidence, not a benchmark.

## Changes this led to (all covered by tests)

- Commands get the user's full PATH from the Windows registry, plain output (no colour codes, `NO_COLOR`, `CI=1`), and no keyboard input.
- File tools accept `.js`; shell scripts (`.ps1`, `.bat`, `.cmd`) only when Terminal is on; binaries, installers, shortcuts, registry and Windows Script Host files stay refused.
- A tool call cut off by the token limit is retried with a note instead of crashing the reply.
- After 3 failed commands in a row the result carries a warning; after 6 the reply is wrapped up with an explanation.
- A file re-read with nothing changed in between gets a hint; a redundant leading `cd <folder>` is removed.
- The model is told to write small files, never to write files through the shell, to verify with the build, and not to start dev servers.
- The final turn after a step limit or failure streak tells the model to answer with what it found.
- Default step limit 24 -> 40.
- Before it finishes, a reply that wrote code but never ran a successful build or test gets a reminder to do so (twice at most), like a stop hook.
- Whole-file rewrites use `create_file`; a name that differs from an existing file only by case is refused (Windows would overwrite the old file and keep its spelling).
- Broken tool-call JSON (usually an unescaped double quote in file content) gets specific advice instead of "too long"; on the final no-tools turn it ends the reply instead of crashing.
- When llama-server was restarted after a hang, the loop waits for the engine and asks the same turn again (twice at most) instead of losing the run.
- When the prompt does not fit the context window, old tool output and the contents of old file writes are shrunk and the turn is asked again.
- Repeating a read-only call with nothing changed returns the real result with a warning (up to 4 times) instead of an error, because old tool output is shortened to save context and the model may need it again.
- Web search and page reading (see README); `AGENTS.md` / `CLAUDE.md` in the workspace are read into the prompt.

## What this does not show

- A 9B local model is not Claude Code or Codex. In the two clean runs it produced a building, complete-looking site,
  but the code has small mistakes (a project description repeated in the hero; one run duplicated text on every card),
  and its design is generic. Expect to review the result.
- Results vary between runs (different template, different mistakes); a bad run can still stop early. Eleven runs on
  one task and one model is not a benchmark, and larger models were not tested.
- The test script is not part of the product; it calls the same `run_agent` loop the app uses, with commands and
  file changes auto-approved.
