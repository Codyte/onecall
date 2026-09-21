# Handoff · onecall · 2026-09-21 (4)

## Goal
The field report from the tia-cli session (2026-09-21) has been verified and closed. The dated A/B
and optional housekeeping remain.

## State
- Verified by execution:
  - Acceptance: `calibrate.replay` over tia session `257e5daa…jsonl` (14 shell calls) gives
    **0 nudges**. It suppresses the chain grep(empty, 63 B) -> python heredoc -> `sed -n '90,116p'`.
  - `posttool.py --selftest` passes. It already covers retry-after-empty
    (`follows("grep -nE 'a|b' p.py", "", "python - <<'EOF'")`) and the ±20 rule
    (`90,116p` after `94/99/112`).
  - `calibrate.py --sample 8`: 174 sessions and 11 414 calls. SMALL=2000 STREAK=3 gives
    24 nudges = **0.2/100** (limit 0.5). calibrate was re-run after `follows()` changed (62 -> 24 in `31a84ab`).
  - The step-4 checkpoint already exists at SKILL.md L14-15 (top of the file, before § Why), so it was
    not duplicated under § The method.
- Done this session:
  - `audit.py --since YYYY-MM-DD` filters requests by timestamp date. The audit line in SKILL.md
    § Tools shows the new flag.
  - `handoff/SKILL.md` § First call no longer says "8-12 pieces, 12k, 50k Bash". It now points
    to onecall § The cap (~30 000 bytes, both shells).

## Decisions (and why)
- **Rejected: PreToolUse `pretool.py`** (it would fire on grep with `"` in the pattern, or `grep -h`).
  A replay over 11 430 calls fires 365 times (**3.2/100**, 16x the posttool rate), and only 34 of
  those calls had an empty result. Most hits are piped greps or `-o` greps that returned output. It
  is too noisy. SKILL rule 3's recipe and the `follows()` retry rule cover the case.
- No new restatements in CLAUDE.md/AGENTS.md: two in-context ones did not prevent the violations.
  Hooks and recipes are the levers.
- Correction recorded: `command grep` does not bypass RTK; `/usr/bin/grep` does. The empty grep came
  from the `"` in the pattern.

## Next steps (ordered)
1. After 2026-09-28: A/B `scripts/ab/run.sh` with a non-tia task. Use `audit.py --since 2026-09-21`
   to compare the week before and the week after.
2. Memory `rtk-grep-elide-long-lines`: add the quote trap and the `/usr/bin/grep` bypass.
3. Optional: prune `onecall-*.json` state older than 7 days; generate `__navi__.md`; add PreToolUse
   for cat/Read without a limit (replay it first against the same 0.5/100 bar).

## Key files
- `hooks/posttool.py` `follows()`, `selftest()`; `scripts/calibrate.py` `calls()`/`replay()`
- `scripts/audit.py` `main(roots, since)`

## First call
`cd /c/Users/Carlos_Ortiz/.agents/skills/onecall; echo "=== 1 ==="; git status --short; git log --oneline -3; echo "=== 2 ==="; python hooks/posttool.py --selftest 2>&1 | tail -1; echo "=== 3 ==="; ls scripts/ab | head`

## Open / blockers
- None.
