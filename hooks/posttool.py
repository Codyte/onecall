#!/usr/bin/env python3
"""PostToolUse hook for Bash|PowerShell: a live meter that speaks only on anomalies.

Silent on a normal call (it costs nothing then). It adds one line of context when:
  - the result overflowed the tool cap (~30 000 chars): the model saw a ~2 KB preview only;
  - the result passed 25 000 chars: one more piece would have lost the whole batch;
  - STREAK single-piece calls in a row came back small: they were one layer, not many.
    Parallel calls in one assistant message (same requestId) are one round-trip, so they
    count as a batch, not as a streak. Their tool_use entries reach the transcript one by one
    (the first sibling's hook may not see the rest yet), so a later sibling undoes the
    provisional streak step the first one took.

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


def siblings(transcript, tool_use_id, tail=262144):
    """(requestId, shell tool_uses flushed so far in that request); (None, 1) when unknown."""
    if not transcript or not tool_use_id:
        return None, 1
    with open(transcript, "rb") as f:
        f.seek(max(0, os.path.getsize(transcript) - tail))
        lines = f.read().decode("utf-8", "replace").splitlines()
    by_rid, rid = {}, None
    for line in lines:
        if '"tool_use"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        for x in (e.get("message") or {}).get("content") or []:
            if isinstance(x, dict) and x.get("type") == "tool_use" and x.get("name") in ("Bash", "PowerShell"):
                by_rid.setdefault(e.get("requestId"), set()).add(x.get("id"))
                if x.get("id") == tool_use_id:
                    rid = e.get("requestId")
    return rid, len(by_rid.get(rid, ())) or 1


def classify(state, cmd, size, batch=1, rid=None):
    """Update state in place; return a message or None. batch = shell calls seen in request rid."""
    sibling = rid is not None and rid == state.get("rid")
    state["rid"] = rid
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
    if sibling:
        if state.pop("counted", False):
            state["streak"] = max(0, state.get("streak", 0) - 1)
        return None
    state["counted"] = False
    if size < SMALL and batch == 1 and not LABEL.search(cmd):
        state["streak"] = state.get("streak", 0) + 1
        state["counted"] = True
        if state["streak"] >= STREAK:
            state["streak"] = state["counted"] = 0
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
    try:
        rid, batch = siblings(ev.get("transcript_path"), ev.get("tool_use_id"))
    except Exception:
        rid, batch = None, 1
    msg = classify(state, (ev.get("tool_input") or {}).get("command", ""), result_size(ev.get("tool_response")), batch, rid)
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
    p = {}  # parallel calls in one request never build a streak
    assert all(classify(p, "ls", 100, batch=3) is None for _ in range(5)) and p["streak"] == 0
    r = {}  # siblings flushed late: the first sees batch=1, the later ones undo its step
    assert classify(r, "ls", 100, 1, "q1") is None and classify(r, "pwd", 100, 1, "q2") is None and r["streak"] == 2
    assert classify(r, "a", 100, 1, "q3") is not None  # 3rd distinct request: nudge
    r = {"streak": 1}
    classify(r, "i", 100, 1, "p"); assert r["streak"] == 2
    assert classify(r, "j", 100, 1, "p") is None and r["streak"] == 1
    assert classify(r, "k", 100, 3, "p") is None and r["streak"] == 1
    assert classify(r, "z", 100, 1, None) is None and r["streak"] == 2  # unknown rid never merges
    import tempfile as tf
    rows = [{"requestId": "r1", "message": {"content": [{"type": "tool_use", "id": i, "name": "Bash"}]}}
            for i in ("a", "b")] + [{"requestId": "r2", "message": {"content": [{"type": "tool_use", "id": "c", "name": "Bash"}]}}]
    with tf.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in rows))
    assert siblings(f.name, "a") == ("r1", 2) and siblings(f.name, "c") == ("r2", 1) and siblings(f.name, "zz") == (None, 1)
    os.remove(f.name)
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
