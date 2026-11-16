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
| 2 | `.js` allowed. Died when a long `App.jsx` call hit the token limit and llama-server answered 500 ("Failed to parse tool call arguments"), which crashed the whole run |
| 3 | Cut-off calls are retried with a "make the file smaller" note; the model split the page into 6 components plus mock data and styles (about 15 source files), ran `npm run build`, which failed on one wrong CSS import; step limit (45) reached before the fix |
| 4 | Build output was full of colour codes; stripped. The model chose the TypeScript template, created `hero.tsx` and `Hero.tsx` (same file on Windows), then re-read `App.tsx` 13 times: stopped as a repeated call |
| 5 | Wrote 8 components. Test harness hung after a cut-off call (the engine process had exited); not investigated further |

## Changes this led to (all covered by tests)

- Commands get the user's full PATH from the Windows registry, plain output (no colour codes, `NO_COLOR`, `CI=1`), and no keyboard input.
- File tools accept `.js`; shell scripts (`.ps1`, `.bat`, `.cmd`) only when Terminal is on; binaries, installers, shortcuts, registry and Windows Script Host files stay refused.
- A tool call cut off by the token limit is retried with a note instead of crashing the reply.
- After 3 failed commands in a row the result carries a warning; after 6 the reply is wrapped up with an explanation.
- A file re-read with nothing changed in between gets a hint; a redundant leading `cd <folder>` is removed.
- The model is told to write small files, never to write files through the shell, to verify with the build, and not to start dev servers.
- The final turn after a step limit or failure streak tells the model to answer with what it found.
- Default step limit 24 -> 40.
- Web search and page reading (see README); `AGENTS.md` / `CLAUDE.md` in the workspace are read into the prompt.

## What this does not show

- A 9B local model does not reliably finish a project like this on its own. It wrote the files, installed the
  dependencies and ran the build, but the finished, building site was not produced in any run.
- Results vary between runs (different template, different mistakes). Five runs is not a benchmark.
- Larger models were not tested.
