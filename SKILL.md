---
name: onecall
description: >-
  Plan shell discovery as dependency layers and run one bounded call per layer, instead of one
  command per question. Every round-trip re-reads the whole context window, so fewer, fuller calls
  keep a session fresh for longer. Use whenever you are about to run several greps, reads, git or
  status commands in a row, explore an unfamiliar area, or when the onecall hook reports an
  overflow, a near-cap result, or a streak of small single-piece calls. Includes a transcript
  audit and a reproducible A/B experiment.
---

<!-- ====================== BEGIN NAV INDEX ====================== -->
<!-- NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex) -->
<!--   L25     715B  onecall — one call per dependency layer -->
<!--   L37     1.4K  Twin skill: navindex -->
<!--   L60     825B  Why -->
<!--   L79     3.8K  The method -->
<!--   L127    1.5K  oc.py: the default runner -->
<!--   L152    1.1K  A refused call is the most expensive call -->
<!--   L169    1.9K  The cap -->
<!--   L198    3.8K  Tools -->
<!--   L243    389B  What this does not change -->
<!-- ======================= END NAV INDEX ======================= -->

# onecall — one call per dependency layer

**Invoked with `init` (`/onecall init`)?** Run `python ~/.agents/skills/onecall/scripts/install.py`
(or `--check` for read-only) to configure `onecall` across all detected agent hosts on this machine
(Claude Code `PostToolUse`, Antigravity `PostInvocation` in `~/.gemini/config/hooks.json` +
`~/.gemini/config/rules/onecall.md`, skill junctions for Claude/Codex, its twin skill `navindex`,
and on Windows the `fastsh` MCP server — SHA-256 verified, MCP-only with zero conflicting hooks;
pass `--no-fastsh` to skip).

**Invoked with a question?** Before the first call, write the list of pieces and their layers,
then make one labelled call per layer (§ The method).

## Twin skill: navindex

`onecall` and [Codyte/navindex](https://github.com/Codyte/navindex.git) work as **twin skills**:
`onecall` bounds round-trips and shell bytes; `navindex` supplies exact line maps so big outputs
and unindexed files never cost an extra discovery turn.

- **Automatic in-memory bridge (`scripts/navbridge.py`) — zero disk mutation:**
  - **`oc.py` on cut/spilled pieces:** when a piece overflows its byte share, `oc.py` runs
    `navindex.outline()` in memory and prints a compact `[navindex map ...]` (≤ 900 B) right above
    the preview with exact line numbers of the spilled `full:` file — jump straight to `read_file`
    with `StartLine`/`EndLine` in 1 round-trip.
  - **`hooks/posttool.py` on shell overflow:** reads the spilled file (or target file) and appends
    the compact line map directly to the overflow nudge.
  - **`hooks/posttool.py` on large unindexed `read_file` (Antigravity):** when a file > 400 lines
    without a `BEGIN NAV INDEX` header is opened from line 1, injects its symbol map once per
    session to prevent blind multi-slice walks.
- **If `navindex` is missing on this machine:** `install.py` clones it automatically into
  `~/.agents/skills/navindex` (unless `--no-twin`). If an agent sees `navindex twin missing`, run:
  ```
  git clone https://github.com/Codyte/navindex.git "$HOME/.agents/skills/navindex"
  ```
  Reuse `~/.agents/skills/navindex` if present; never clone a duplicate copy per host.

## Why

Every tool call re-sends the entire context window. Measured on 161 real sessions (13 021
requests, median window 127k tokens):

- A shell call adds **~434 tokens of fixed overhead** to the window (command text, tool wrapper,
  reasoning) on top of its own result. 100 one-item calls carry ~43k tokens of pure overhead.
- A controlled A/B on the same read-only task (4 verbs × 4 questions, 2 runs per arm):

  | Method | Turns | Tokens processed | Time |
  |---|---|---|---|
  | one question per call | 27–28 | 705k–759k | 83–92 s |
  | one call per layer | 3 | 72k–73k | 38–45 s |

  **~10× fewer tokens, 9× fewer turns, half the time, same answer quality.**

Bytes are not the goal; round-trips are. A needed piece costs the same bytes in one batch or in
three calls. Splitting only adds round-trips.

## The method

1. **List before calling.** Write down every question of the step, not just the next one.
2. **Layer by dependency.** Layer 0 needs nothing; layer 1 needs a value from layer 0. **One call
   per layer**, whatever the topic. Unrelated pieces (git, a doc grep, `ls`, a tool version) are
   cheaper together than apart. Join with `;` and a numbered label (`echo "=== 1 ==="`,
   `=== 2.1 ===` for a sub-item), never `&&`: a failing piece must not kill the rest.
3. **`oc.py` runs the layer and does the budget.** Write the pieces, one per line, and pipe
   them in (below); it measures each output in UTF-8 bytes, shares 25 000 by water-filling, cuts
   what overflows and spills the full text to a file. No N×M arithmetic. Without it (a layer that
   must be one hand-written command), bound each piece: `head -N | cut -c1-M`, sum under
   **25 000**; unknown size `head -c K`; failing piece `2>&1`.
   Slice by stable text markers (`sed -n '/^## Fases/,/^## Next/p'`), never by line numbers,
   which need a previous call to learn. In source files the marker is an anchor plus context:
   `grep -n -A4 'return (f"onecall' hooks/posttool.py | cut -c1-240` fetches the match and its
   body in the same layer, where `grep` for line numbers then `sed -n 'N,Mp'` costs two.
   **Under RTK** (`~/.claude/RTK.md`) the hook rewrites `grep` to `rtk grep`: a `"` inside the
   pattern matches nothing with no error (even via `rtk proxy`), matched lines are elided at 80
   chars, `-h` prints help. `\|` and `-E 'a|b'` work; `command grep` is still rewritten.
   `/usr/bin/grep` bypasses it (raw lines, quotes work). Otherwise write `.` for the `"`. An empty
   grep result is a tooling suspect before it is a finding.
   **Under PowerShell** a flag whose attached value holds spaces (`git log -S"two words"`) can
   reach the program split in two; pass it as one quoted token (`"-Stwo words"`) or run that
   piece under Bash. An empty result there is a quoting suspect too (tia F123: 3 of a worker's 6
   lone `git log -S` calls were quoting retries).
4. **Spend the leftover on the next layer.** Needed pieces came to 8k? The other ~17k carries the
   layer-1 pieces you can already predict (`?` pieces in oc.py: they only get what is left), probes for both branches when the next step depends on
   an answer, and a cheap count (`grep -c`, `wc -c`) before any big sample. A speculative piece
   stays in the window for ~42 turns, so it earns its place only if it is likely to save a call.
5. **Split only when forced.** A layer over 25k splits by piece, never by topic; the pieces that
   decide the others go first.
6. **An empty or ambiguous piece gets a verification layer before the answer.** A bounded grep
   that misses is a pattern problem, not a finding. "Not confirmed" is never a final answer when
   one more batch settles it (the only quality miss in the A/B was exactly this).

7. **Spill a big speculative piece to a file; keep everything else inline.** A piece over ~2 KB
   that you may not need goes to a file named by literal path (`> C:/.../scratch/L1-3.txt`), and the
   layer prints one index line for it: label, `wc -c`, first 2 lines. A piece you will certainly
   read stays inline, and so does a whole layer under ~8 KB: fetching it back is one more
   round-trip at full window price. Fetch spilled pieces later by layer too (several `Read`s with
   offset/limit in one response, or one bounded `sed` call).
   Measured (Modbux, 2026-10-31, 3 steps, Sonnet workers, same brief, spill-everything arm B vs
   inline arm A, refused calls excluded): A 2 134k processed, B 1 813k (-15%). B won where it
   fetched back 32% of what it wrote (step 3: 861k vs 1 711k raw) and lost where it fetched 73%
   of a 7.5 KB layer that would have fit inline (step 2: +168k).

`25k` is a ceiling, not a target: never pad a call to reach it.

## oc.py: the default runner

```
python ~/.claude/skills/onecall/scripts/oc.py <<'EOF'
log :: git log --oneline -15
hooks :: grep -n 'def ' hooks/posttool.py
? big :: cat SKILL.md
ls
EOF
```
- One piece per line, `label :: command`; `?` = speculative (gets only the leftover).
  - `-c "piece"` / `--cmd "piece"` (repeatable): pass inline pieces without stdin or temp `-f` files.
  - `-f FILE` instead of stdin; `--cwd DIR` (and `@cwd DIR` lines between pieces) set working directory.
  - Inline twin directives (0 subprocess): `@nav <path>` (symbol outline) and `@slice <path> <sym1,sym2>`.
- `--budget 25000` (bytes of the whole result; auto-defaults to `9000` inside Antigravity via
  `ANTIGRAVITY_*` env vars, overridable with `OC_BUDGET`), `--width 240` (longer lines cut, marked
  `…[+N]`), `--shell bash|pwsh` (auto-defaults to `pwsh` on Windows under Antigravity/`PSModulePath`),
  `--timeout 60`, `--no-map` (disable inline `navindex` map on cuts), `--keep-ansi` (ANSI is stripped
  by default), `--no-dedup` (collapses >= 5 identical consecutive lines by default). Pieces run in
  sequence, stderr merged, exit kept (non-zero exits keep up to 15 tail lines / 40% share on cuts).
- Prints `=== N label · exit E · shown/total B ===`. A cut piece keeps head, last lines, and an
  inline `[navindex map ... · shown L1-Lh, ...]` pointing to exact lines in the `full:` spill file
  (extension preserved, `<tmp>/oc` auto-cleaned after 48h, skipped for sensitive `.env`/`env` dumps).
- `--selftest` checks the allocator, directives, security guard, and inline map budget.

## A refused call is the most expensive call

An error result buys nothing and still costs one full round-trip. In the run above, the requests
that followed an error were 27% of all worker tokens (1 458k of 5 405k; 32 errors in 6 workers),
more than the spill variant saved. Before sending, check the call against what refused it last
time; on a refusal, change the shape, never resend it. Causes measured there, all inside a
`isolation: "worktree"` agent, whose guard refuses what it cannot prove stays in the worktree:

| refused | write instead |
|---|---|
| a shell variable as an argument (`$O`, `$M`): "a value computed at runtime" | the literal absolute path |
| `git` under Bash: RTK rewrites it to `rtk git` | `git` through PowerShell |
| `cmd //c mklink /J` | PowerShell `New-Item -ItemType Junction -Path <link> -Target <dir>` |
| a glob such as `".claude/**"` in an `npx` argument under Bash | the same command through PowerShell |
| a heredoc or `cat >>` into a file: "too complex to verify" | the Write tool |
| `Edit` "String to replace not found", retried as is | Read the range again, then Edit |

## The cap

- **Claude Code** (`Bash`/`PowerShell`): persists any result over **30 000 UTF-8 bytes** to a file
  and returns a ~2 KB preview (`<persisted-output> Output too large`). The whole batch is lost from
  view, not just the tail. Measured on both Bash and PowerShell: 29 000 ASCII chars inline, 31 000
  ASCII overflow, and 15 500 accented chars (31 000 bytes) overflow too. `cut -c` counts chars, so
  text full of accents spends the budget about twice as fast: halve N×M for it. Target ≤ 25 000 B.
- **Antigravity** (`run_command`): measured hard cap is **10 240 UTF-8 bytes (10 KiB)** *including*
  the ~123-byte tool wrapper header (**~10 117 B net stdout**; `10 000` ASCII B inline, `10 240`
  ASCII B and `6 000` accented chars = `12 000` UTF-8 B both truncate the middle, keeping ~9 886 B
  and saving the full output to `.system_generated/steps/<N>/output.txt`). `read_file` has a 4.5×
  higher cap (**46 080 bytes = 45 KiB / 800 lines**). `oc.py` auto-detects Antigravity and defaults
  to `--budget 9000`.
  - **Antigravity sizing recipe** (maximizes throughput in 1 round-trip without overflowing):
    - Layer ≤ 9.5 KB → **1 `run_command`** (or `oc.py`, auto-9000 B).
    - Layer 10–40 KB of independent pieces → **2–4 parallel `run_command` calls in the same turn**
      (each ≤ 9.5 KB: 1 round-trip, zero truncation, up to ~38 KB returned cleanly).
    - Continuous output > 10 KB → write to a file and read with **`read_file`** (up to 45 KiB per
      call, or parallel `read_file` calls in one turn).

Every one of the 15 real Bash overflows was a single unbounded piece, never too many pieces:

- `grep` on a file with very long lines, without `cut` (9 of 15, up to 5.5 MB);
- `sed -n 'A,Bp'` over a wide range of a big doc or source file;
- `cat` of a whole file, `python -c` dumping JSON, a table printed with `cut -c1-450`.

Near misses (≥20k) were the same shapes: `cat` of whole CLAUDE.md/SKILL.md/source files and long
`sed` ranges.

## Tools

- **Init** `python scripts/install.py [--check] [--doctor] [--no-twin] [--no-fastsh] [--host all|claude|antigravity|codex]`:
  idempotently wires `hooks/posttool.py` for every installed agent on the machine — Claude Code
  (`PostToolUse` `Bash|PowerShell|Read` in `~/.claude/settings.json`), Antigravity (`PostInvocation` in
  `~/.gemini/config/hooks.json` + `~/.gemini/config/rules/onecall.md` with hybrid `fastsh` routing),
  skill junctions for Claude/Codex, ensures its twin skill `navindex` is cloned at `~/.agents/skills/navindex`,
  and on Windows installs/wires `QwinkleTee/fastsh` MCP-only (SHA-256 verified, no `--with-rules` / no
  `PreToolUse` hooks; `--no-fastsh` skips). `--doctor` runs `--check` plus all 4 selftests.
- **Bridge** `scripts/navbridge.py`: soft-imports `navindex.py` for pure in-memory outlining (with
  a minimal built-in fallback for diff/grep/headings if `navindex` is absent). `--selftest` verifies
  both paths.
- **Hook** `hooks/posttool.py` (`PostToolUse` on Claude Code, `PostInvocation` on Antigravity): silent on normal calls. Speaks
  one line on overflow (plus an inline `navindex` map of the spilled output), on a result over 25k
  (9k in Antigravity), on a large (> 400 lines) unindexed `read_file` opened from line 1, or after 3
  small single-piece calls in a row that did not depend on each other (no retry, no token reused
  from the previous output, no action like a commit or build, same user turn, not parallel siblings).
  Replayed over 11k past calls that fires 0.5 times per 100 calls, median 0 per session.
  `python hooks/posttool.py --summary <session_id>` prints the session counters.
- **Calibrate** `python scripts/calibrate.py [--sample N]`: replays the hook over past
  transcripts for a grid of `SMALL`/`STREAK` and prints nudges per session; `--sample` shows
  nudged streaks to judge by eye.
- **Audit** `python scripts/audit.py [--since YYYY-MM-DD] [--per-agent] [~/.claude/projects/<dir>]`: reads
  subagent (orchestrate worker) transcripts too; `--per-agent` adds one row per transcript. Context per round-trip, fixed
  overhead per call, chars/token, overflows and near misses per tool, labelled vs single-piece.
- **Antigravity Audit** `python scripts/audit_agy.py [--since YYYY-MM-DD] [--top N] [--json]`: audits
  `~/.gemini/antigravity/brain/*/transcript_full.jsonl` (Main + Subagents) for token consumption, cache
  busts (`model_switch`, `idle_gap_>5m`), `/handoff` cap simulation (100k/150k), shell 10 KiB overflows,
  `read_file` blind walks, `update_steps`-alone waste, `flash` routing %, and polling violations.
- **Measure** `python scripts/measure.py [--since YYYY-MM-DD] [--gate]` (read-only): first-request window,
  window growth by source weighted by re-reads, input/cache/output cost split, a replay of the gate over the
  transcripts, and lone read-only calls in a row across ALL tools. First run, 101 sessions since 2026-11-01
  (10,962 requests): the fixed prefix is ~87k tokens (tool schemas, system prompt, skill and MCP listings,
  CLAUDE.md, SessionStart hooks) and is re-read every round-trip; cache reads are 61% of the relative cost,
  output 12%; tool results are only 29% of window growth; only 2% of requests are a lone read right after a
  lone read, so call-count is NOT the main lever. The levers are the prefix and the session length (hand off at
  a step boundary above ~100k). `audit.py` now counts multi-piece commands without labels as batched
  (batched share 15% -> 77% the same day).

- **Waste** `python -I scripts/waste.py <transcript.jsonl>...`: per transcript, requests,
  processed tokens, and the share spent on requests that followed an errored tool result; the
  27% above is its output over the 6 worker transcripts.
- **A/B** `bash scripts/ab/run.sh <repo>`: runs `task.txt` headless under both methods and
  `python scripts/ab/report.py` compares turns and tokens. Swap `task.txt` to test another task.

## What this does not change

- Commands that must not run concurrently (a single-session API, a build) still run alone.
- A call whose input depends on the previous output is the next layer, not part of this one.
- A loaded session that is one or two steps from closing a gap should take them before a
  handoff: re-deriving warm context in a new session costs more than the extra turns.
