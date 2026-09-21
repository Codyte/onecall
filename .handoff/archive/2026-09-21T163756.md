# Handoff · onecall · 2026-09-21 (3)

## Goal
Close the field-report gaps (tia-cli session: 5 shell calls where 2 were enough) and the
addendum: prefer mechanism over another restatement of the RTK grep rule.

## State
- HEAD: `1d44b1b`, pushed. tia repo `e9d6734` pushed (only AGENTS.md; tia has other uncommitted
  work that is not ours: docs/LIMITES.md, Help.cs, LadConverter.cs, Tia.Tests/Program.cs).
- Done:
  - `31a84ab` `posttool.follows`: tiny/empty previous output (<80 chars) = retry; a number in cmd
    within ±20 of a number printed in the previous output = dependent. calibrate 2000/3: 62 -> 24
    nudges (0.2/100). Sampled suppressions were grep->sed slices and failure retries. Selftest
    extended (field-report case 90,116 after 94/99/112).
  - SKILL.md: top checkpoint ("invoked with a question: list pieces + layers first"); rule 3 has
    the anchor+context source example and the corrected RTK note.
  - `1d44b1b` RTK facts, probed here: a `"` inside the pattern returns nothing, rc=1, no error
    (also via `rtk proxy grep`); matched lines elided at 80 chars; `-h` = help; `\|` and `-E` WORK;
    `command grep` is still rewritten; `/usr/bin/grep` bypasses (raw lines, quotes ok); `-i`/`-A`
    give raw-format output.
  - tia AGENTS.md §8: RTK paragraph replaced by a link to onecall rule 3.
  - `~/.codex/AGENTS.md` (not a repo): one line pointing at onecall SKILL.md, after GRAPHIFY.
  - `~/.claude/skills` is a junction (0xa0000003) -> single copy of the skill.

## Decisions (and why)
- Rejected: "RTK turns `\|` into a literal pipe" (claimed in `31a84ab` message). The probe file had
  a `foo|bar` line, so it was invalid; retested, `\|` works. Real cause of the empty call 3 was the
  `"` in `'print|msg|f"|additionalContext'`.
- Rejected: `command grep` as a bypass (same 154-byte elided output as plain grep). The addendum's
  raw output came from `-i`.
- Skipped `pretool.py` for `sed -n 'N,Mp'`: the ±20 rule removes the false nudge and the SKILL
  recipe prevents the pattern upfront.

## Next steps (ordered)
1. Optional, awaiting user yes: PreToolUse (Bash) hint that fires only when a `grep` (not
   `/usr/bin/grep`) pattern contains `"`, or on `grep -h`. One line: "RTK: quote in pattern
   matches nothing; use /usr/bin/grep or `.`". Needs `scripts/install.py` to register PreToolUse
   too; replay transcripts to confirm it is quiet before installing.
2. Update memory `rtk-grep-elide-long-lines` (+ index line "RTK reescreve o grep") with the quote
   trap and the `/usr/bin/grep` bypass; drop any `\|` claim.
3. Old list: `audit.py --since`; A/B `score.py` with a non-tia task (after 2026-09-28); PreToolUse
   for cat/Read without limit; prune `onecall-*.json` older than 7 days; `__navi__.md`;
   `handoff/SKILL.md` § First call still says "8-12 pieces, 12k, 50k Bash" -> point to onecall
   (30 000 bytes).

## Key files
- `SKILL.md` § The method rule 3 (RTK note, anchor example); top checkpoint
- `hooks/posttool.py`: `follows()`, `selftest()`
- `scripts/install.py` (PostToolUse only today), `scripts/calibrate.py` `replay()`

## First call
`cd /c/Users/Carlos_Ortiz/.agents/skills/onecall; echo "=== 1 ==="; git status --short; git log --oneline -3; echo "=== 2 ==="; python hooks/posttool.py --selftest 2>&1 | tail -1; echo "=== 3 ==="; grep -n -A12 'def main' scripts/install.py | cut -c1-160; echo "=== 4 ==="; grep -n -A6 'Under RTK' SKILL.md | cut -c1-200`

## Open / blockers
- None blocking. Step 1 needs the user's go-ahead (new hook = settings.json change).

## Skills
- onecall

## Effort
low for step 1 — small regex hook plus install registration, pattern already known. Raise to
medium if the replay shows the hint firing on healthy greps.
