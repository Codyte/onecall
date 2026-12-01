#!/usr/bin/env python3
"""Replay the hook's classify() over past transcripts to pick SMALL and STREAK from data.

Usage: python calibrate.py [PROJECT_DIR ...]   (default: every folder in ~/.claude/projects)

For each (SMALL, STREAK) pair it reports streak nudges in total, per 100 shell calls and per
session, using the hook's own rules (pieces, actions, dependent calls, user turns, siblings).
Standing rule: the hook stays silent on normal calls, so pick the pair whose p50 per session
is 0-1. `--sample N` prints N nudged streaks at the current constants to judge them by eye.
"""
# ====================== BEGIN NAV INDEX ======================
# NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex)
#   L21     170B  HERE
#   L26     629B  calls
#   L39     537B  replay
#   L54     1.2K  main
# ======================= END NAV INDEX =======================

import glob, os, random, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "hooks")]
import posttool
from audit import SHELL, requests, text_of, q

def calls(path):
    """Shell calls in order: (request index, batch, cmd, result text, user turn number)."""
    reqs, out, turn = requests(path), [], 0
    for i, r in enumerate(reqs[:-1]):
        byid = {x.get("tool_use_id"): x for x in reqs[i + 1]["res"]}
        shell = [t for t in r["tools"] if t.get("name") in SHELL and t.get("id") in byid]
        turn += not r["res"]  # a request fed by no tool result follows a user prompt
        for t in shell:
            out.append((i, len(shell), (t.get("input") or {}).get("command", ""),
                        text_of(byid[t["id"]].get("content")), turn))
    return out


def replay(sessions, small, streak):
    """Nudges per session, and the nudged streaks (last `streak` calls) for sampling."""
    posttool.SMALL, posttool.STREAK = small, streak
    per, shown = [], []
    for cs in sessions:
        state, n = {}, 0
        for k, c in enumerate(cs):
            msg = posttool.classify(state, c[2], c[3], c[1], c[0], c[4])
            if msg and "single-piece" in msg:
                n += 1
                shown.append(cs[max(0, k - streak + 1):k + 1])
        per.append(n)
    return per, shown


def main(args):
    sample = int(args[args.index("--sample") + 1]) if "--sample" in args else 0
    roots = [a for a in args if not a.startswith("--") and not a.isdigit()] or         glob.glob(os.path.expanduser("~/.claude/projects/*"))
    sessions = [cs for root in roots for f in glob.glob(os.path.join(root, "*.jsonl"))
                if len(cs := calls(f)) >= 5]
    total = sum(map(len, sessions))
    small0, streak0 = posttool.SMALL, posttool.STREAK
    print(f"sessions={len(sessions)} shell calls={total}  (hook: SMALL={small0} STREAK={streak0})")
    print(f"{'SMALL':>6} {'STREAK':>6} {'nudges':>7} {'/100 calls':>10} {'p50/sess':>8} {'p90/sess':>8}")
    for small in (1000, 2000, 4000):
        for streak in (2, 3, 4):
            per, _ = replay(sessions, small, streak)
            print(f"{small:>6} {streak:>6} {sum(per):>7} {100 * sum(per) / total:>10.1f} "
                  f"{q(per, .5):>8} {q(per, .9):>8}")
    if sample:
        _, shown = replay(sessions, small0, streak0)
        for chain in random.Random(1).sample(shown, min(sample, len(shown))):
            print("--")
            for c in chain:
                print(f"  {len(c[3]):>6}  {c[2][:120]!r}")


if __name__ == "__main__":
    main(sys.argv[1:])
