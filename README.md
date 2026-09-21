# onecall

Plan shell discovery as dependency layers and run **one bounded call per layer**, instead of one
command per question. Ships as a [Claude Code](https://claude.com/claude-code) skill
(`SKILL.md`) with a live PostToolUse meter, a transcript audit, and a reproducible A/B test.

## Why

Every tool call re-sends the whole context window. On the same read-only task:

| Method | Turns | Tokens processed | Time |
|---|---|---|---|
| one question per call | 27–28 | 705k–759k | 83–92 s |
| one call per layer | 3 | 72k–73k | 38–45 s |

Measured across 161 real sessions: ~434 tokens of fixed window growth per shell call beyond its
result, and a ~30 000-char tool cap past which the whole result becomes a 2 KB preview. The
method and the numbers are in [SKILL.md](SKILL.md).

## Layout

- `SKILL.md` — the method, the cap, the anti-patterns.
- `hooks/posttool.py` — PostToolUse meter, silent unless a call overflowed, came within 5k of
  the cap, or was the third small independent single-piece call in a row. `--selftest`,
  `--summary <sid>`.
- `scripts/calibrate.py` — replays the hook over your transcripts to set its thresholds.
- `scripts/audit.py` — the measurements above, from your own transcripts.
- `scripts/ab/` — `run.sh <repo>` runs `task.txt` headless under both methods; `report.py`
  compares them.

## Install (Claude Code)

Clone under `~/.agents/skills/onecall` (or `~/.claude/skills/onecall`), then register the hook:

```
python scripts/install.py          # adds or repairs the PostToolUse block, idempotent
python scripts/install.py --check  # read-only; exit 1 when missing or stale
```

It writes this checkout's absolute path, so rerun it after moving the folder or on a new machine.
