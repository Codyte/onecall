<!-- ====================== BEGIN NAV INDEX ====================== -->
<!-- NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex) -->
<!--   L13     544B  onecall — benchmark & production telemetry -->
<!--   L25     862B  1. Controlled A/B benchmark -->
<!--   L42     962B  2. Production telemetry (837 real sessions) -->
<!--   L57     1.0K  3. Adoption inflection (before vs. after) -->
<!--   L75     1.7K  4. Measured savings (transparent attribution tiers) -->
<!--   L97     758B  5. Counterfactual: without `onecall` -->
<!--   L113    910B  6. Remaining opportunities & limitations -->
<!--   L128    607B  7. Reproduce on your own transcripts -->
<!-- ======================= END NAV INDEX ======================= -->

# onecall — benchmark & production telemetry

Real measurements of what layered batching (`onecall`) and its twin `navindex` bridge save in
practice — both in a controlled A/B experiment and across **837 production sessions** (`36,679` API
requests, `5.874 B` tokens processed) spanning **Claude Code** and **Antigravity**.

Every number below is parsed directly from raw session JSONL transcripts (main sessions +
subagents). Attribution tiers are separated explicitly so conservative floors are never conflated
with broader habits.

---

## 1. Controlled A/B benchmark

Same read-only codebase task (4 verbs × 4 questions, 2 runs per arm, headless via `scripts/ab/`):

| Method | Turns | Tokens processed | Wall-clock time | Answer quality |
|---|---:|---:|---:|---|
| One question per call (control) | 27–28 | 705k – 759k | 83 – 92 s | Baseline |
| **One call per layer (`onecall`)** | **3** | **72k – 73k** | **38 – 45 s** | **Identical** |
| **Delta** | **−89% (9× fewer)** | **−90% (~10× fewer)** | **−51% (~2× faster)** | **Same** |

Why the gap is so large: every extra round-trip re-sends the entire accumulated context window
(`p50 = 138k–142k` tokens in production) plus **434–548 tokens** of fixed window growth per shell
call beyond its own output (command text, tool wrapper, reasoning), which is then re-sent on every
subsequent turn (`p50 = 34` re-reads).

---

## 2. Production telemetry (837 real sessions)

Parsed across all main sessions and subagents (`2026-08-31 .. 2026-12-20`):

| Host | Window | Sessions (Main / Sub) | Requests (Main / Sub) | Tokens processed | Context `p50` / `p90` | Turn `p50` |
|---|---|---:|---:|---:|---:|---:|
| **Antigravity** | `2026-11-27 .. 2026-12-20` | **385** (119 / 266) | **13,501** (7,888 / 5,613) | **2.174 B** | 137.8k / 310.2k | 14.0 s |
| **Claude Code** | `2026-08-31 .. 2026-12-15` | **452** (155 / 297) | **23,178** (14,755 / 8,423) | **3.700 B** | 142.1k / 280.3k | 8.6 s |
| **Total** | `2026-08-31 .. 2026-12-20` | **837** (274 / 563) | **36,679** (22,643 / 14,036) | **5.874 B** | ~140k / ~295k | ~10.6 s |

- **Antigravity cache profile:** `168.9 M` uncached + `1,984.7 M` cache read (**92.2% hit rate**) + `19.8 M` output.
- **Claude Code cost profile (`measure.py`):** cache reads account for **62.9%** of relative API cost; fixed prefix `p50 = 87.6k` tokens.

---

## 3. Adoption inflection (before vs. after)

Weekly shell-batching share in Claude Code shows the exact inflection when `onecall` was adopted:

| Period | Host | Shell calls | Batched share | Overflow rate | Notes |
|---|---|---:|---:|---:|---|
| `2026-W36` (pre-`onecall`) | Claude Code | 109 | **41%** | — | Natural baseline |
| `2026-W44 .. W51` (post-`onecall`) | Claude Code | 15,505 | **79% – 82%** | **0.04%** (`5 / 11,759` Bash) | **+39 pp** sustained jump |
| `2026-W48 .. W51` (always-on rule) | Antigravity | 6,352 | **79% – 91%** (`81.7%` avg) | **0.85%** `oc.py` vs **7.8%** raw | **9× fewer overflows** with `oc.py` |

Observed mechanism counts across both hosts (`21,966` total shell calls):
- **6,173** explicit `=== N ===` labelled batches (`2,239` Antigravity + `3,934` Claude Code)
- **593** `oc.py` water-filling runs (`118` Antigravity + `475` Claude Code)
- **86** `fastsh` `run_batch` calls (Antigravity)
- **850** live hook interventions (`280` Antigravity `PostInvocation` + `570` Claude Code `PostToolUse`)

---

## 4. Measured savings (transparent attribution tiers)

For every consolidated call at turn `i`, avoided tokens are computed at **that exact turn's real
context window `ctx_i`** plus prevented fixed window growth (`434` tok/call in Antigravity, `548`
tok/call in Claude Code × remaining turns in that session, capped at 40 turns):

| Attribution Tier | Host | Round-trips saved | Re-read tokens saved | Growth tokens saved | **Total tokens saved** | Wall-clock saved |
|---|---|---:|---:|---:|---:|---:|
| **Tier 1 — Explicit `onecall` syntax** (`=== N ===`, `oc.py`, `fastsh_batch`) | Antigravity | 5,739 | 832.9 M | 66.7 M | **900 M** (`0.900 B`) | 22.3 h |
| **Tier 1 — Explicit `onecall` syntax** (`=== N ===`, `oc.py`) | Claude Code | 12,618 | 1,474.0 M | 197.7 M | **1,672 M** (`1.672 B`) | 30.1 h |
| **Tier 1 Subtotal (100% attributable floor)** | **Both** | **18,357** | **2,306.9 M** | **264.4 M** | **2.572 B** | **52.5 h** |
| **Tier 2 — Parallel tool calls** (`2+` action tools/turn) | Antigravity | 12,218 | 1,707.0 M | — | **1.707 B** | 47.5 h |
| **Tier 2 — Parallel tool calls** (`2+` action tools/turn) | Claude Code | 4,745 | 748.0 M | — | **0.748 B** | 11.3 h |
| **Tier 1 + 2 Subtotal (Realistic total)** | **Both** | **35,320** | **4,761.9 M** | **264.4 M** | **5.027 B** | **111.3 h** |
| *Tier 3 — Unlabelled multi-piece `;`/newline (excluded)* | *Both* | *48,159* | *7,767.9 M* | *606.4 M* | *8.374 B* | *136.4 h* |

**Why Tier 3 is excluded from the headline totals:** agents naturally write some multi-line scripts
(`mkdir; cp; build`) without `onecall` (the `2026-W36` baseline was 41%). Counting only **Tier 1**
gives a strict, undeniable floor; **Tier 1 + 2** reflects the full layered-turn discipline.

---

## 5. Counterfactual: without `onecall`

Comparing actual observed consumption against the counterfactual (actual + avoided tokens/turns,
including direct `navindex` twin savings of `1,219.5` RTs / `161.0 M` tokens):

| Metric (837 sessions) | Actual (with skills) | Without skills (Conservative floor) | Without skills (Realistic) |
|---|---:|---:|---:|
| **API requests (turns)** | 36,679 | 56,256 (**+53%**) | 73,219 (**2.0×**) |
| **Tokens processed** | 5.874 B | 8.607 B (**+47%**) | 11.062 B (**+88% / 1.9×**) |
| **Cumulative turn latency** | ~107.9 h | ~164.3 h (**+56.5 h**) | ~223.2 h (**+115.3 h**) |

In quota-constrained workflows, `onecall` extends effective session/quota runway by **1.5× to 1.9×**
on the same engineering workload.

---

## 6. Remaining opportunities & limitations

Even with ~80% shell batching, the audit exposes concrete waste still on the table:

- **Long sessions (`> 150k` context):** in Antigravity, `45.1%` of requests ran above `150k` tokens.
  Simulating a `/handoff` reset at `150k` saves **51.7%** of remaining input/cache volume (`64.8%`
  at `100k`). Round-trip reduction (`onecall`) and session length (`handoff`) are orthogonal levers.
- **Raw shell overflows:** `476` truncations in raw `run_command` (`7.8%`) vs `1` in `oc.py` (`0.85%`).
- **Chained lone lookups:** `467` consecutive single-piece read-only shell calls in Claude Code.
- **Methodology caveat:** counterfactual savings assume each consolidated piece in an explicit batch
  would otherwise have been a separate round-trip at the same turn's `ctx`; actual savings could be
  slightly higher due to compounding window growth across later turns.

---

## 7. Reproduce on your own transcripts

```bash
# Unified ROI report across both Antigravity & Claude Code (reproduces Tables 2–5)
python scripts/audit_roi.py

# Claude Code — shell batching, fixed overhead, overflows, and chained lookups
python scripts/audit.py

# Claude Code — prefix size, weighted window growth by tool, cost split
python scripts/measure.py --gate

# Antigravity — tokens, cache hit/busts, handoff cap simulation, shell & read scorecard
python scripts/audit_agy.py

# Controlled headless A/B on any git repo
bash scripts/ab/run.sh /path/to/repo
python scripts/ab/report.py
```
