# Handoff · onecall · 2026-09-21 (6)

## Goal
Cut the context each turn re-reads. The data shows that window size, not batching, is the main cost.
The user has disabled the unused claude.ai plugins, and the effect is not measured yet.

## State
- HEAD: 59e8986 (onecall). Handoff skill: 2be9cb7.
- Live state: the user disabled on claude.ai the synced plugins (apollo, common-room,
  cowork-plugin-management, data, engineering, pdf-viewer), the duplicate `anthropic-skills:*` copies
  and the Gmail/Drive connectors. The session that wrote this handoff was still running with them
  loaded: `~/.claude/plugins/synced/` still held them.
- Baseline before the change (first-request ctx, 2026-09-21): onecall ~55k (54 759 / 54 992),
  tia ~62k (61 598 to 64 261).
- Done this session:
  - Verified handoff 5 by execution: posttool selftest ok; calibrate 24 nudges = 0.2/100
    (175 sessions / 11 450 calls); audit --since works.
  - tia transcript study (168 sessions): first-request ctx p50 57k, peak ctx p50 186k / p90 227k,
    134/168 sessions over 150k, zero compacts, 80 requests/session. Bash results avg 1.7k,
    so output size is not the problem.
  - handoff `check_context` now emits a `systemMessage` (user-only) instead of injecting text into
    the model context. The old nudge fired 628 times in tia without changing the peak.
    Tested on the largest tia transcript; its selftest passes. Commit 2be9cb7 in the handoff repo.
  - `audit.py`: single-piece shell calls are now split into read-only lookups and
    lookup-right-after-lookup (commit 7b5b66b). In tia that count per 100 shell calls fell from 22.4
    (week of 08-24) to 13.5, 10.9, then 9.3 (09-14+). That is an upper bound: grep followed by
    sed of the lines it found is a real dependency.

## Decisions (and why)
- No new nudge for chained lookups: 9.3/100 is an upper bound and the remaining gain is small
  next to the window size.
- The plugins cannot be disabled locally. They sync from claude.ai, and deleting
  `plugins/synced/` would be undone.
- The memory note `rtk-grep-elide-long-lines` stays in the tia project memory. SKILL rule 3
  already carries the fact; no copy.
- `onecall-*.json` state pruning was dropped: no such files exist in `~/.claude`.

## Next steps (ordered)
1. In a fresh session, measure the baseline: compare the first-request ctx of the newest
   transcript with ~55k (onecall) / ~62k (tia). Check that `~/.claude/plugins/synced/` emptied.
   If it refilled, the claude.ai sync is still active for those plugins; tell the user.
2. After 2026-09-28: run `audit.py --since 2026-09-21` on tia and check whether peak ctx fell
   from p50 186k now that the checkpoint reaches the user. Also run the A/B `scripts/ab/run.sh`
   with a non-tia task.

## Key files
- `scripts/audit.py` `lookup()`, `LOOK`, `main()`
- `../handoff/load_handoff.py` `check_context()` (L435)

## First call
`echo "=== 1 ==="; ls ~/.claude/plugins/synced/*/ 2>/dev/null | head; echo "=== 2 ==="; python - <<'EOF'
import json, glob, os
for f in sorted(glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl")), key=os.path.getmtime)[-4:]:
    for line in open(f, encoding="utf-8", errors="replace"):
        if '"usage"' not in line: continue
        d = json.loads(line); u = d["message"]["usage"]
        print(d.get("timestamp","")[:16], os.path.basename(os.path.dirname(f))[-24:], u.get("input_tokens",0)+u.get("cache_read_input_tokens",0)+u.get("cache_creation_input_tokens",0)); break
EOF`

## Open / blockers
- None.

## Skills
- onecall

## Effort
low for step 1: one measurement and one comparison. Raise to medium if the baseline did not drop
while `synced/` is empty; the cause would then be elsewhere in the harness.
