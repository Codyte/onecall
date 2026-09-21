#!/usr/bin/env python3
"""PostToolUse hook for Bash|PowerShell: a live meter that speaks only on anomalies.

Silent on a normal call (it costs nothing then). It adds one line of context when:
  - the result overflowed the tool cap (~30 000 chars): the model saw a ~2 KB preview only;
  - the result passed 25 000 chars: one more piece would have lost the whole batch;
  - STREAK single-piece calls in a row came back small: they were one layer, not many.

Per-session counters live in the temp dir; `--summary SESSION_ID` prints them.
`--selftest` runs the classification checks. Never blocks: any error exits 0 silently.
"""
import json, os, re, sys, tempfile

CAP, NEAR, SMALL, STREAK = 30000, 25000, 2000, 3
LABEL = re.compile(r"=== ?[\d.]+")


def result_size(resp):
    if isinstance(resp, str):
        return len(resp)
    if isinstance(resp, dict):
        return sum(len(v) for k, v in resp.items() if k in ("stdout", "stderr", "output") and isinstance(v, str))
    return 0


def classify(state, cmd, size):
    """Update state in place; return a message or None."""
    state["calls"] = state.get("calls", 0) + 1
    state["chars"] = state.get("chars", 0) + size
    if size > CAP:
        state["overflows"] = state.get("overflows", 0) + 1
        state["streak"] = 0
        return (f"onecall: this result overflowed ({size:,} chars > ~{CAP:,}); you only saw a ~2 KB preview. "
                "Re-run as bounded pieces (head -N | cut -c1-M, sum of N*M under 25k) instead of reading the saved file whole.")
    if size > NEAR:
        state["near"] = state.get("near", 0) + 1
        state["streak"] = 0
        return (f"onecall: {size:,} chars, close to the ~{CAP:,} cap where the whole result is lost. "
                "Bound each piece by construction next time.")
    if size < SMALL and not LABEL.search(cmd):
        state["streak"] = state.get("streak", 0) + 1
        if state["streak"] >= STREAK:
            state["streak"] = 0
            state["nudges"] = state.get("nudges", 0) + 1
            return (f"onecall: {STREAK} small single-piece calls in a row. If they did not depend on each other, "
                    "they were one layer: one call with `=== N ===` labels. Each round-trip re-reads the whole window.")
        return None
    state["streak"] = 0
    return None


def state_path(sid):
    return os.path.join(tempfile.gettempdir(), f"onecall-{re.sub(r'[^A-Za-z0-9-]', '', sid or 'none')}.json")


def load(sid):
    try:
        with open(state_path(sid), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def main():
    ev = json.load(sys.stdin)
    if ev.get("tool_name") not in ("Bash", "PowerShell"):
        return
    sid = ev.get("session_id")
    state = load(sid)
    msg = classify(state, (ev.get("tool_input") or {}).get("command", ""), result_size(ev.get("tool_response")))
    with open(state_path(sid), "w", encoding="utf-8") as f:
        json.dump(state, f)
    if msg:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))


def selftest():
    s = {}
    assert classify(s, "echo '=== 1 ==='; ls", 500) is None
    assert classify(s, "ls", 100) is None and classify(s, "pwd", 100) is None
    assert "single-piece" in classify(s, "git status", 100)
    assert s["streak"] == 0 and s["nudges"] == 1
    assert "overflowed" in classify(s, "cat big", 45000)
    assert "close to" in classify(s, "sed -n 1,900p x", 26000)
    assert classify(s, "grep -c x y", 15000) is None
    assert s["calls"] == 7 and s["overflows"] == 1 and s["near"] == 1
    assert result_size({"stdout": "abc", "stderr": "de", "interrupted": False}) == 5
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif "--summary" in sys.argv:
        print(json.dumps(load(sys.argv[-1]), indent=1))
    else:
        try:
            main()
        except Exception:
            pass
