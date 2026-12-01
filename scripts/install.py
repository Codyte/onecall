#!/usr/bin/env python3
"""Register the onecall PostToolUse hook in ~/.claude/settings.json, idempotently.

Usage: python install.py [--check] [--settings PATH]

Writes this checkout's absolute hook path, so each machine registers a command valid for its own
home dir; rerunning after the skill folder moved repairs the stored path. `--check` only reports
(exit 1 when missing or stale). Unreadable JSON or an unexpected shape leaves the file untouched.
"""
# ====================== BEGIN NAV INDEX ======================
# NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex)
#   L23      28B  MATCHER
#   L24      80B  HOOK
#   L25      42B  COMMAND
#   L28     102B  ours
#   L32     688B  wire
#   L45     815B  main
#   L64     574B  selftest
# ======================= END NAV INDEX =======================

import json, os, pathlib, sys

MATCHER = "Bash|PowerShell"
HOOK = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "posttool.py"
COMMAND = f'python "{HOOK.as_posix()}"'


def ours(h):
    return "onecall" in h.get("command", "") and "posttool.py" in h.get("command", "")


def wire(data):
    """Bring data to the wanted state in place; return 'ok', 'repaired' or 'added'."""
    groups = data.setdefault("hooks", {}).setdefault("PostToolUse", [])
    found = [(g, h) for g in groups for h in g.get("hooks", []) if ours(h)]
    if len(found) == 1 and found[0][1].get("command") == COMMAND and found[0][0].get("matcher") == MATCHER:
        return "ok"
    for g, h in found:  # stale path, wrong matcher or duplicates: drop and re-add once
        g["hooks"].remove(h)
    groups[:] = [g for g in groups if g.get("hooks")]
    groups.append({"matcher": MATCHER, "hooks": [{"type": "command", "command": COMMAND}]})
    return "repaired" if found else "added"


def main(args):
    path = pathlib.Path(args[args.index("--settings") + 1] if "--settings" in args
                        else os.path.expanduser("~/.claude/settings.json"))
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        state = wire(data)
    except Exception:
        print(f"{path}: unreadable or unexpected shape, left untouched; add the hook by hand: {COMMAND}")
        return 2
    if "--check" in args:
        print(f"onecall hook: {'ok' if state == 'ok' else 'missing or stale'} ({path})")
        return 0 if state == "ok" else 1
    if state != "ok":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"onecall hook: {state} -> {COMMAND}")
    return 0


def selftest():
    d = {}
    assert wire(d) == "added" and wire(d) == "ok"
    d["hooks"]["PostToolUse"][0]["hooks"][0]["command"] = 'python "/old/onecall/hooks/posttool.py"'
    d["hooks"]["PostToolUse"].insert(0, {"matcher": "Edit", "hooks": [{"type": "command", "command": "x"}]})
    assert wire(d) == "repaired" and wire(d) == "ok"
    assert [g["matcher"] for g in d["hooks"]["PostToolUse"]] == ["Edit", MATCHER]
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        sys.exit(main(sys.argv[1:]))
