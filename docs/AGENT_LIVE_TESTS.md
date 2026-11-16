# Agent mode: live tests with a local model

The agent was tested end to end on one real request that had failed in the installed app:

> *"Create a portfolio website for a Junior AI engineer with mock data I will give mine later. The portfolio should not look like AI slop website it should feature 5 projects and all the details needed for a portfolio. Use react vite and tailwind css"*

Model: Huihui Qwen3.5 9B (Q4_K_M), 16,384 context, RTX 5050 (8 GB). Terminal on, a scratch workspace, file changes and
commands auto-approved by the test script. The script is not part of the product: it calls the same `run_agent` loop
the app uses and then judges the result itself (see "How a run was judged").

## What the first real failure showed

The saved chat from the installed app (50+ steps, no project) had three causes: `npm`/`node` were "not recognized" (the
app's PATH lacked Node), the model then spent ~25 commands fighting PowerShell quoting to write files through the
shell, and nothing stopped the loop.

## How a run was judged

"The build passes" turned out to be a weak test. A run counts as a success only if all of these hold:

1. the loop ended by itself (not a step limit or error stop) with a final answer;
2. `npm run build` run independently afterwards exits 0;
3. the built page, loaded in headless Edge, shows real text (not blank, not the default Vite starter page);
4. no code file imports a file that does not exist, and no written component is unused by the page.

Checks 3 and 4 were added late, after finding that several earlier "successes" were a blank white page (a hook used
without an import) or the unchanged starter template with the new components never wired in.

## Results

About 55 runs in total. Early runs (1 to 11) were mostly crashes and stalls that led to the fixes below. The runs after
the page check existed (series 12 to 16, 15 runs):

| Series | Runs | Verified success | What the others did |
|---|---|---|---|
| 12 | 45-47 | 2 | one showed the unchanged starter page (this was not yet detected) |
| 13 | 48-50 | 1 | TypeScript template mixed with .jsx files; Tailwind configured as a PostCSS plugin (step limit) |
| 14 | 51-53 | 1 | two ended on the unchanged starter page (now detected) |
| 15 | 54-56 | 2 | one added an icon library and imported icons that no longer exist (step limit) |
| 16 (final code) | 57-59 | 3 | all three passed the checks; one (run 57) rendered a real page with a single featured project although five were asked for, which none of the checks can see |

That is 9 of 15 that pass the checks (one of them short of the request, see run 57): **roughly half to two thirds of
the runs end with a verified working site; the rest stop with an honest failure (step limit, or a message that
something still fails) instead of claiming success.** Series 16 ran the final code, including the starter-page check
and the no-extra-packages rule, and passed 3 of 3; that is a small sample. Two of the failures were the
starter-page case that the final version catches, and the icon-library case has a prompt rule; series 16 is the only
run of these fixes. The pages from successful runs (checked in a browser) have a hero, About,
Projects (5), Skills and Contact sections; the code has small mistakes and a generic design.

A better model would very likely do better; larger models were not tested (a 27B model runs at 2-3 tokens/s on this PC).

## What was wrong, and what fixed it

| Problem found in live runs | Fix |
|---|---|
| `npm` not found in the app | the command's PATH comes from the Windows registry; plain output (no colour codes, `NO_COLOR`, `CI=1`), no keyboard input |
| File tools refused `.js` | `.js` allowed; `.ps1/.bat/.cmd` only with Terminal on; binaries and installers still refused |
| llama-server froze for minutes and was restarted | the engine's history fitter could not shorten the file contents inside the model's own earlier tool calls, so prompts reached the window size; old file contents are now cut, old steps of a long turn are dropped (the digest says what was done), and each reply's token allowance follows what will really be sent |
| a request that does not fit the window crashed the run | old history is shrunk and the turn is asked again |
| llama-server restarted mid-run killed the run | the loop waits for the engine and asks the same turn again |
| long files cut off or with unescaped quotes made broken tool-call JSON | files can be written as fenced code blocks (no escaping); broken calls get specific advice and a retry |
| model re-read files in loops / repeated the same call | repeated reads return the result with a warning; failed-command streaks warn, then stop with an explanation |
| claiming success without doing the work | before a reply may end it is checked: failed file writes (per file), no code written for a "create" request, no successful build, imports of files that do not exist, written files the page never uses |
| a passing build with a blank page or the starter page | after a web build, the built page is loaded in headless Edge/Chrome and the result (with the browser's own error) is added to the command output |
| hooks/components used but not imported | warning in the file-write result |
| build errors made the model spend steps reading files | the failing `file:line` spots in a command's output come back with the code around them |
| wrong setup (Tailwind v4, `.jsx` in a TypeScript project, extra icon libraries) | exact working config and rules in the instructions; warning when a `.jsx` file is written in a TypeScript project |

Every one of these has automated tests (584 backend tests pass; some page-check tests need Edge or Chrome and skip
without one).

## What this does not show

- A 9B local model is not Claude Code or Codex. Half of the runs fail to finish a working site; the safeguards make
  them fail honestly instead of falsely, but a person still has to continue or fix them.
- Eleven fixes were each made after a failing run and then measured on few runs, so the results are an indication,
  not a benchmark. One task, one model.
- The page check needs Edge or Chrome on the PC (switch it off with `MUSTANG_PAGE_CHECK=0`). It runs the page the model
  wrote inside a headless browser with a temporary profile; it is not a sandbox.
- Web search results depend on Bing/DuckDuckGo pages, the models sometimes ignore what they read, and Wikipedia is
  refused (HTTP 403) because it requires a contact address in the request. Setting `MUSTANG_WEB_CONTACT` to your own
  email or web address adds one (a request with a contact address was accepted in a test; this was not re-tested after
  the setting was added).
