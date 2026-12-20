# onecall

Plan shell discovery as dependency layers and run **one bounded call per layer**, instead of one
command per question. Ships as a [Claude Code](https://claude.com/claude-code) and Antigravity skill
(`SKILL.md`) with a live PostToolUse/PostInvocation meter, `oc.py` budget runner, transcript audits,
and a reproducible A/B test.

## Why

Every tool call re-sends the whole context window. On the same read-only task (controlled A/B):

| Method | Turns | Tokens processed | Time |
|---|---|---|---|
| one question per call | 27–28 | 705k–759k | 83–92 s |
| one call per layer | 3 | 72k–73k | 38–45 s |

**Production telemetry across 837 real sessions** (`36,679` requests, `5.874 B` tokens across Claude
Code and Antigravity; see [BENCHMARK.md](BENCHMARK.md)):

- **Adoption inflection:** shell batching jumped from **41%** (pre-`onecall`) to **79–82%** sustained.
- **Measured savings:** **18,357 round-trips / 2.572 B tokens (~52.5 h)** on explicit `onecall`
  syntax alone (`=== N ===`, `oc.py`, `fastsh` batch) — **−30.5%** vs. counterfactual — rising to
  **35,320 round-trips / 5.027 B tokens (~111 h)** when including parallel tool turns (**−46%**).
- **Overflow prevention:** `oc.py` cut Antigravity shell truncations by **9×** (`0.85%` vs `7.8%`
  raw); Claude Code Bash overflows stayed at **0.04%** (`5 / 11,759`).

Measured fixed overhead: ~434–548 tokens of window growth per shell call beyond its result. Full
method in [SKILL.md](SKILL.md); full audit methodology and numbers in [BENCHMARK.md](BENCHMARK.md).

## Layout

- `SKILL.md` — the method, the cap, the anti-patterns.
- `BENCHMARK.md` — controlled A/B + 837-session production telemetry across Claude Code & Antigravity.
- `hooks/posttool.py` — PostToolUse/PostInvocation meter, silent unless a call overflowed, came
  within 5k of the cap, or was the third small independent single-piece call in a row. `--selftest`,
  `--summary <sid>`.
- `scripts/oc.py` — water-filling budget runner with inline `navindex` maps on cut pieces.
- `scripts/calibrate.py` — replays the hook over your transcripts to set its thresholds.
- `scripts/audit.py`, `scripts/audit_agy.py` & `scripts/audit_roi.py` — per-host and unified ROI measurements from your own transcripts.
- `scripts/measure.py` — prefix size, weighted window growth by tool, and cost split.
- `scripts/ab/` — `run.sh <repo>` runs `task.txt` headless under both methods; `report.py`
  compares them.

## Install (Claude Code)

Clone under `~/.agents/skills/onecall` (or `~/.claude/skills/onecall`), then register the hook:

```
python scripts/install.py          # adds or repairs the PostToolUse block, idempotent
python scripts/install.py --check  # read-only; exit 1 when missing or stale
```

It writes this checkout's absolute path, so rerun it after moving the folder or on a new machine.
