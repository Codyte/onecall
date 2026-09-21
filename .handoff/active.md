# Handoff · onecall · 2026-09-21 (2)

## Goal
Apply the field report from a tia-cli session: the skill + hook were active, yet 5 shell calls
were spent where 2 were enough. Done when a replay of that session's calls needs ≤2 calls under
the skill's guidance and the hook gives no false-positive nudge.

## State
- HEAD: `415473f`, pushed. Old steps 1-4 done this session:
  - `3c8aea4` streak keyed by requestId. Parallel siblings flush to the transcript one by one,
    so a later sibling undoes the first one's provisional step.
  - `9ae25e6` streak counts only independent single-piece calls: it resets on a new user turn
    (`prompt_id`), a retry (same program), a token from the previous output, multi-piece commands
    and actions. Added `scripts/calibrate.py`, which replays `posttool.classify` itself.
    Result: 0.5 nudges/100 calls, p50 0 per session, over 172 sessions / 11 364 calls.
  - `bbe6f75` `scripts/install.py` (idempotent, `--check`, repairs a stale path, fail-closed).
  - `415473f` the cap is **30 000 UTF-8 bytes** in both shells (probed). The hook uses
    `persistedOutputSize` and counts U+FFFD as 1 byte. SKILL § The cap has been updated.
- Live: hook registered on this machine and verified with `install.py --check` = ok.

## Decisions (and why)
- Nudge thresholds SMALL=2000/STREAK=3 kept after adding the resets. At 2000/3 without the
  resets: 16.8/100 calls, about half of them on dependent chains.
- About half of the remaining nudges are sequential TIA operations (single-session API). Accepted,
  because they are rare.
- `persistedOutputSize` is the overflow signal: the stored stdout is cut at 30 000 bytes, so its
  length never shows the overflow.

## Next steps (ordered) — from the field report
1. SKILL.md rule 3, **RTK**: grep is rewritten to rg. Long lines get elided, `\|` alternation and
   embedded quotes can return nothing with no error, and `-h` means help. Prefer
   `grep -n -A<k> '<fixed anchor>'`; for regex over source use python/`rg` explicitly. Treat an
   empty result from a grep with alternation as a tooling suspect before a finding. Link
   `~/.claude/RTK.md`.
2. SKILL.md rule 3: a source-file example of anchor+context, e.g.
   `grep -n -A4 'return (f"onecall' hooks/posttool.py | cut -c1-240`.
3. `posttool.follows`: (a) previous output empty or <80 chars counts as a retry, so dependent;
   (b) a number in cmd within ±20 of a line number printed in the previous output counts as
   dependent. Re-run `python scripts/calibrate.py --sample 8`, keep ≤0.5/100. Extend `--selftest`.
4. SKILL.md top: 2-line checkpoint. When invoked with a question, list the pieces first, then make
   one labelled call per layer.
5. Optional `hooks/pretool.py`: warn on `sed -n 'N,Mp'` whose numbers came from the previous
   output. Only if a calibrate replay shows it quiet.
6. Old list: `audit.py --since`, an A/B `score.py` with a non-tia task (after 2026-09-28); minor
   items (PreToolUse for cat/Read without limit, prune `onecall-*.json` older than 7 days,
   `__navi__.md`); `handoff/SKILL.md` § First call still says "8-12 pieces, 12k, 50k Bash" and
   should point to onecall (30 000 bytes).

## Key files
- `SKILL.md`: § The method rule 3 (marker slicing), § The cap, § Tools
- `hooks/posttool.py`: `follows()`, `classify()`, `selftest()`
- `scripts/calibrate.py`: `replay()`, `--sample`

## First call
`cd /c/Users/Carlos_Ortiz/.agents/skills/onecall; echo "=== 1 ==="; git status --short; git log --oneline -3; echo "=== 2 ==="; sed -n '/^## The method/,/^## The cap/p' SKILL.md; echo "=== 3 ==="; grep -n -A4 'def follows' hooks/posttool.py; echo "=== 4 ==="; python hooks/posttool.py --selftest 2>&1 | tail -2; echo "=== 5 ==="; head -40 ~/.claude/RTK.md | cut -c1-160`

## Open / blockers
- Not verified: is `~/.claude/skills/onecall` a junction or a copy of `~/.agents/skills/onecall`?
  `ls -la` shows a directory. Check with `cmd //c "dir /AL %USERPROFILE%\.claude\skills"` (the
  output did not match here) or `fsutil reparsepoint query`.
- The exact RTK transformation that emptied the grep was not reproduced.

## Skills
- onecall

## Effort
medium for step 1 — doc edits plus a small heuristic in `follows`. Raise to high if calibrate
shows the ±20 rule suppressing real waste streaks.
