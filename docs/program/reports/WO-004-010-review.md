# Review: WO-004 and WO-010 (2026-11-29) -- both APPROVED

WO-004 (4e96e9d..7d686ef): 90 tests in 1.78 s, each file runs alone, no test asserts on source text, no product
code changed. No run_checks.py check was moved because each also covers other modules (accepted, per step 4).

WO-010 (44fdfff..9fc4f50): 8 new tasks with manual proof of each check; old 23 unchanged; baselines saved.
Baseline for the task engine (A2) to beat:
- Run 1: 26/31, 2 false "done", 6 repeats, 176 calls, 54,582 reasoning chars.
- Run 2: 28/31, 0 false "done", 3 repeats, 130 calls, 34,797 reasoning chars.
- Loops: recover-blocked (retries the identical failed write_file), multi-notepad (retries typing when Notepad
  lacks focus). Overthinking: recover-blocked and multi-calc-file = ~45% of reasoning in run 1.
- Run-to-run swing is large (26 vs 28): the A2 gate must compare the mean of two runs.
Findings for later work orders (not defects of WO-010):
- Screen capture was unavailable in the scorecard process ("could not capture the screen"): her eyes did not
  work during the runs. To be investigated in WO-011.
- Calculator/Settings (UWP) windows not found from the scorecard process -- same failure as WO-001.
- MiniMax returned HTTP 429 at times and fell back to Nemotron.

WO-006: steps 1-5 pushed (b3333ef..7de0641); no report yet. On the PC, turn_detect.py and voice.py show as modified
but only by line endings (git diff --ignore-cr-at-eol is empty): no work was lost. Restore them before continuing.
