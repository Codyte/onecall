# Handoff · onecall · 2026-09-21 (8)

## Goal
Cut the round-trips agents spend on shell discovery. Plugin trim is closed; focus is now agent
behaviour across hundreds of calls.

## State
- HEAD: ecef827 (onecall). navindex HEAD: a960a82 (pushed).
- Live state: `~/.claude/settings.json` `enabledPlugins` still has 6 `false` flags for
  `@knowledge-work-plugins` — inert (Claude Code ignores them for synced plugins). User chose to
  leave them and the one remaining synced plugin (`cowork-plugin-management`): too few tokens.
- Done:
  - First-request ctx 53.7k → 50.3k: claude.ai-side disable reached the sync (5 of 6 plugin dirs
    gone from `~/.claude/plugins/synced/`), not the local flag.
  - Weekly labelled share of shell calls: 0.3% (08-24) → 20% → 23% → 32% (09-14). Last week:
    1 730 single-piece, of which 607 read-only lookups and 214 lookup-after-lookup.
  - SKILL.md body was loaded once all month (Skill tool); `session-inject.json` inject is `[]`.
    Behaviour comes from the CLAUDE.md "One call per dependency layer" paragraph + hook (47 nudges
    in Sept). 90% of requests carry one tool call; Bash is 1 940 of 2 410 of them.
  - Over 193 sessions / 11 788 calls: 176 results ≥12 KB (sed range/marker 70, grep 48,
    cat/Read-whole 32); 187 size probes followed by a read of the same file; only 16 of 70 big
    seds came after a `__navi__` read.
  - navindex a960a82: header entries carry bytes to the next entry (`L42  2.2K  Why...`); maps and
    root tree tag files >30 KB (`48K`) or with a line >1 000 chars (`wide`). CACHE_VER 8→9. Tests
    pass. Dry count on tia: 47 of 714 files tagged.

## Decisions (and why)
- navindex: option 2 (section bytes) in full, option 1 lite (tag only heavy/wide files) — bytes on
  every file would add ~2 KB to tia's map, read 258 times, for few hits.
- Not done: indexing files over `--max-lines` 8000 (sdk-index.txt etc.), where most big greps land.
  Offered, not requested.

## Next steps (ordered)
1. Sample ~20 of the 214 lookup-after-lookup sequences (last week) and read the reasoning before
   each: rule forgotten (fix: CLAUDE.md wording) vs second question only discovered after the first
   answer (fix: teach both-branch probes, method item 4). The answer picks the fix.
2. Ask before regenerating tia with the new navindex: CACHE_VER bump rewrites every header in one
   big index-only commit.
3. After 2026-09-28: `audit.py --since 2026-09-21` vs `.handoff/baseline-2026-09-21.txt`; A/B
   `scripts/ab/run.sh` with a non-tia task.

## Key files
- `scripts/audit.py` — single-piece / lookup-after-lookup classification (reuse for step 1 sampling)
- `hooks/posttool.py` — streak nudge
- `~/.claude/CLAUDE.md` § Context discipline — the text agents actually see every session
- `~/.agents/skills/navindex/scripts/navindex.py` `_size`, `heft`, `build`

## First call
`cd ~/.agents/skills/onecall; echo "=== 1 ==="; git log --oneline -3; git status --short | head; echo "=== 2 ==="; grep -n -i 'lookup' scripts/audit.py | head -20 | cut -c1-200; echo "=== 3 ==="; sed -n '/One call per dependency layer/,/^- \*\*Heavy/p' ~/.claude/CLAUDE.md | cut -c1-200`

## Open / blockers
- None.

## Skills
- onecall

## Effort
medium for step 1 — transcript reading and judging intent per sequence; the fix choice depends on
it. Raise to high only if the sample splits evenly between the two causes.
