# Handoff · onecall · 2026-09-21

## Goal
Polish the new `onecall` skill (one bounded shell call per dependency layer): fix the hook's
parallel-call false positive, calibrate it on real transcripts, make install repeatable, close
the PowerShell cap. Items 5-6 below wait for a week of real use.

## State
- HEAD: `a4ec39c` (repo `Codyte/onecall`, private, pushed). Super-repo `Codyte/skills` has it as
  submodule (`e7785c5`, pushed); its other dirty submodules (handoff, navindex, tia) were left alone.
- Live state: hook registered by hand in this machine's `~/.claude/settings.json` (`PostToolUse`,
  matcher `Bash|PowerShell`, `python "C:/Users/Carlos_Ortiz/.agents/skills/onecall/hooks/posttool.py"`).
  Writes `%TEMP%/onecall-<session>.json`. The other machine has neither the submodule checkout
  nor the hook yet.
- Done: SKILL.md (6-step method + measured numbers), hooks/posttool.py (`--selftest` ok),
  scripts/audit.py (reproduced: 433 tok fixed/call, Bash cap 28 095–30 618), scripts/ab/
  (A/B: 27-28 turns / ~730k tokens vs 3 turns / ~72k). Global `~/.claude/CLAUDE.md` rule and
  memory `batch-tool-calls.md` now point here.

## Decisions (and why)
- Name `onecall`, private repo — user choice.
- No `session-inject.json` entry — the host already discovers the skill via the
  `~/.claude/skills` junction; injecting again only costs tokens.
- Nudge thresholds (2 000 chars, 3 in a row) are guesses — step 2 replaces them with data.
- A/B `task.txt` is tia-specific (verbs in `src/Tia.Cli/Dispatch.cs`); B2's only miss was a
  bounded grep that found nothing and no verification layer — became method step 6.

## Next steps (ordered)
1. **Hook false positive:** parallel tool calls in one message count as separate calls. In
   `posttool.py`, read the last assistant entry of `transcript_path` and key the streak by
   `requestId` (standing rule). Extend `--selftest`.
2. **Calibrate on history:** replay `classify()` over transcripts (reuse `audit.py:requests`),
   report nudges per session and how many followed an already-labelled/parallel call; set
   `SMALL`/`STREAK` from that.
3. **`scripts/install.py`:** idempotent register of the PostToolUse block with this machine's
   absolute path, `--check` read-only (model: `handoff/load_handoff.py --ensure-hook`).
4. **PowerShell cap:** probe with 29k and 31k outputs, plus an accented variant (chars vs bytes).
   Update SKILL.md § The cap.
5. Later (after ~2026-09-28): `audit.py --since DATE` for before/after; A/B `score.py` with
   expected answers, a non-tia task, 3+ runs per arm.
6. Minor: PreToolUse warn for `cat`/wide `sed`/uncut grep; cover `Read` without `limit`;
   `agents/openai.yaml`; prune `onecall-*.json` > 7 days; `__navi__.md` via navindex.
7. `handoff/SKILL.md` § First call still says "8-12 pieces, 12k, 50k Bash" — point it at onecall
   (separate repo `Codyte/handoff`).

## Key files
- `hooks/posttool.py` — `classify()`, `main()`, `selftest()`
- `scripts/audit.py` — `requests()` parses transcripts per API request (dedupes by requestId)
- `SKILL.md` — method; § The cap; § Tools
- `~/.claude/settings.json` — the `PostToolUse` block

## First call
`cd /c/Users/Carlos_Ortiz/.agents/skills/onecall; echo "=== 1 ==="; git status --short; git log --oneline -3; echo "=== 2 ==="; python hooks/posttool.py --selftest 2>&1; echo "=== 3 ==="; grep -n 'def \|STREAK\|SMALL' hooks/posttool.py | head -20; echo "=== 4 ==="; grep -n 'def requests' -A 30 scripts/audit.py | head -40; echo "=== 5 ==="; f=$(ls -t ~/.claude/projects/c--Users-Carlos-Ortiz--agents-skills-tia/*.jsonl | head -1); tail -3 "$f" | cut -c1-300`

## Skills
- onecall
- navindex

## Effort
medium for step 1 — transcript read inside a hook must stay fast and never fail loudly. Raise to
high if PostToolUse fires before the assistant entry is flushed to the transcript.
