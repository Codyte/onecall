# Standing · onecall

- **Measure in tokens, turns and window size, never dollars** (user, 2026-09-21). Quality of the
  answer outranks saving tokens; a result that saves tokens but misses an item is a regression.
- **Tool cap is ~30 000 chars** (Bash: largest inline 28 095, smallest overflow 30 618 over 161
  sessions). Over it the whole result becomes a ~2 KB `<persisted-output>` preview. Not 50k.
- **Several tool calls in one assistant message are one round-trip.** Any counter of "calls" must
  group by request (transcript `requestId`), not by PostToolUse event.
- **The hook stays silent on normal calls.** Every line it prints is re-sent every later turn;
  a nudge that fires on healthy behaviour costs more than it saves.
- **No agent attribution in commits** (no `Co-Authored-By`, no "Generated with").
- **A new nudge ships only if a transcript replay keeps it <= 0.5/100 calls** (`calibrate.py`).
  Rejected on that bar: PreToolUse for grep with `"` in the pattern or `grep -h` (3.2/100,
  2026-09-21). Do not re-propose it without a narrower trigger and a new replay.
