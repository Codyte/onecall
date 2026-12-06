#!/usr/bin/env python3
"""Audit shell-call efficiency from Claude Code transcripts, in tokens only.

Usage: python audit.py [--since YYYY-MM-DD] [PROJECT_DIR ...]   (default: every folder in ~/.claude/projects)

Reports, per corpus:
  - context per request and tokens re-read per round-trip
  - window growth each shell call adds beyond its own result (fixed overhead)
  - chars/token of tool results
  - shell result sizes, overflows (<persisted-output>) and near misses per tool
  - labelled batches (`=== N ===`) vs single-piece calls; of those, read-only lookups and lookups
    right after a lookup (upper bound on missed batches: grep -> sed of the lines found is a real layer)
"""
# ====================== BEGIN NAV INDEX ======================
# NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex)
#   L36      31B  SHELL
#   L37      35B  LABEL
#   L38      61B  SIZE
#   L39     140B  UNIT
#   L41     235B  LOOK
#   L46     310B  pieces
#   L53     220B  lookup
#   L59     210B  text_of
#   L67     1.4K  requests
#   L99      87B  q
#   L104    5.9K  main
# ======================= END NAV INDEX =======================

import glob, json, os, re, statistics as st, sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

SHELL = ("Bash", "PowerShell")
LABEL = re.compile(r"=== ?[\d.]+")
SIZE = re.compile(r"Output too large \(([\d.]+)(KB|MB|B)\)")
UNIT = {"B": 1, "KB": 1024, "MB": 1024 ** 2}
# read-only lookups: the calls a layer could have batched (edits, builds, commits are actions)
LOOK = re.compile(r"^(?:cd \S+ *(?:;|&&) *)?(?:\w+=\S+ +)*(grep|rg|cat|head|tail|sed -n|ls|find|wc|"
                  r"git (?:log|status|show|diff|grep)|get-content|select-string|get-childitem|gci|type)\b",
                  re.I)


def pieces(cmd):
    """Top-level commands, not counting cd/echo/assignments (same rule as hooks/posttool.py)."""
    cmd = re.split(r"<<-?\s*['\"]?\w+", cmd)[0]
    return sum(1 for s in re.split(r";|&&|\|\||\n", cmd)
               if s.strip() and not re.match(r"(cd|echo|set|export|\w+=)\b", s.strip()))


def lookup(t):
    """A single-piece shell tool_use that only reads."""
    cmd = (t.get("input") or {}).get("command", "").strip()
    return t.get("name") in SHELL and not LABEL.search(cmd) and bool(LOOK.match(cmd))


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(c.get("text", "") for c in content if isinstance(c, dict))
    return ""


def requests(path):
    """One row per API request in the main thread: context size, tool_uses, results that fed it."""
    reqs, seen, pending = [], set(), []
    side = os.sep + "subagents" + os.sep in os.path.normpath(path)   # a worker: all sidechain
    for line in open(path, encoding="utf-8", errors="replace"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("isSidechain") and not side:
            continue
        m = e.get("message") or {}
        c = m.get("content")
        if e.get("type") == "user" and isinstance(c, list):
            pending += [x for x in c if isinstance(x, dict) and x.get("type") == "tool_result"]
        elif e.get("type") == "assistant" and m.get("usage"):
            rid = e.get("requestId") or m.get("id")
            tools = [x for x in c or [] if isinstance(x, dict) and x.get("type") == "tool_use"]
            if rid in seen:  # streamed chunks of one request
                reqs[-1]["tools"] += tools
                continue
            seen.add(rid)
            u = m["usage"]
            reqs.append(dict(
                ctx=u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                + u.get("cache_creation_input_tokens", 0),
                out=u.get("output_tokens", 0), tools=tools, res=pending,
                date=(e.get("timestamp") or "")[:10], file=os.path.basename(path)[:8]))
            pending = []
    return reqs


def q(xs, p):
    xs = sorted(xs)
    return xs[int(p * (len(xs) - 1))] if xs else 0


def main(roots, since="", per_agent=False):
    ctx, ratios, stick, growth = [], [], [], []
    inline = {t: [] for t in SHELL}
    over = {t: [] for t in SHELL}
    labelled = single = looks = chained = sessions = chunked = 0
    rows = []   # per transcript: master sessions and their subagents (orchestrate workers)
    for root in roots:
        for f in sorted(glob.glob(os.path.join(root, "*.jsonl"))
                        + glob.glob(os.path.join(root, "*", "subagents", "*.jsonl"))):
            reqs = [r for r in requests(f) if r["date"] >= since]
            if len(reqs) < 5:
                continue
            sessions += 1
            n = len(reqs)
            before = (labelled, single, looks, chained)
            for i, r in enumerate(reqs):
                ctx.append(r["ctx"])
                if r["res"]:
                    stick.append(n - i - 1)
                for t in r["tools"]:
                    cmd = (t.get("input") or {}).get("command", "")
                    if t.get("name") in SHELL:
                        if LABEL.search(cmd):
                            labelled += 1
                        elif pieces(cmd) > 1:
                            chunked += 1   # several commands joined by ; or && with no === labels: still one round-trip
                        else:
                            single += 1
                            looks += lookup(t)
                if i + 1 >= n:
                    continue
                nxt = reqs[i + 1]
                # lone lookup answered by another lone lookup: the missed batch onecall targets
                if len(r["tools"]) == 1 == len(nxt["tools"]) and lookup(r["tools"][0]) and lookup(nxt["tools"][0]):
                    chained += 1
                byid = {x.get("tool_use_id"): x for x in nxt["res"]}
                for t in r["tools"]:
                    if t.get("name") not in SHELL or t.get("id") not in byid:
                        continue
                    body = text_of(byid[t["id"]].get("content"))
                    cmd = (t.get("input") or {}).get("command", "").replace("\n", " ")[:140]
                    m = SIZE.search(body) if "<persisted-output>" in body[:40] else None
                    row = (r["date"], r["file"], cmd)
                    if m:
                        over[t["name"]].append((float(m.group(1)) * UNIT[m.group(2)],) + row)
                    else:
                        inline[t["name"]].append((len(body),) + row)
                if len(r["tools"]) == 1 and r["tools"][0].get("name") in SHELL and len(nxt["res"]) == 1:
                    chars = len(text_of(nxt["res"][0].get("content")))
                    delta = nxt["ctx"] - r["ctx"]
                    if chars > 2000 and delta - r["out"] > 0:
                        ratios.append(chars / (delta - r["out"]))
                    if 0 < delta < 60000:
                        growth.append(delta - chars / 2.15)
            after = (labelled, single, looks, chained)
            rows.append((os.path.basename(f)[:28], n) + tuple(x - y for x, y in zip(after, before)))

    cpt = st.median(ratios) if ratios else 2.15
    fixed = st.median(growth) if growth else 0
    print(f"sessions={sessions} requests={len(ctx)}")
    print(f"context re-read per round-trip  p25={q(ctx,.25):,} p50={q(ctx,.5):,} p90={q(ctx,.9):,} tokens")
    print(f"window growth per shell call beyond its result  p25={q(growth,.25):,.0f} "
          f"p50={fixed:,.0f} p75={q(growth,.75):,.0f} tokens")
    print(f"chars/token in tool results  median={cpt:.2f} (n={len(ratios)})")
    print(f"requests that re-send a tool result  p50={q(stick,.5)} p75={q(stick,.75)}")
    print(f"shell calls  labelled batches={labelled}  multi-piece without labels={chunked}  single-piece={single} "
          f"(read-only lookups={looks}, lookup right after lookup={chained})")
    print(f"  batched share (labelled + multi-piece) = {100 * (labelled + chunked) / max(1, labelled + chunked + single):.0f}% of shell calls; "
          "the number to watch is 'lookup right after lookup', not the share")
    print("  window sources, cost split and the gate replay: python scripts/measure.py [--since D] --gate")
    if per_agent:
        print("\nper transcript (subagents are orchestrate workers)")
        print(f"{'transcript':28} {'reqs':>5} {'label':>6} {'single':>6} {'lookup':>6} {'chain':>6}")
        for r in rows:
            print(f"{r[0]:28} {r[1]:>5} {r[2]:>6} {r[3]:>6} {r[4]:>6} {r[5]:>6}")
    for name in SHELL:
        k, o = sorted(inline[name]), sorted(over[name])
        if not k and not o:
            continue
        sizes = [r[0] for r in k]
        print(f"\n## {name}: {len(k)} inline, {len(o)} overflowed")
        print(f"inline size p50={q(sizes,.5):,} p90={q(sizes,.9):,} p99={q(sizes,.99):,} max={max(sizes or [0]):,}")
        if o:
            print(f"largest inline {k[-1][0]:,} B / smallest overflow {o[0][0]:,.0f} B -> cap sits between")
        for lo in (12000, 20000, 25000):
            print(f"  inline >= {lo:,}: {sum(s >= lo for s in sizes)}")
        for r in o:
            print(f"  OVER {r[0]:>11,.0f}  {r[1]} {r[2]}  {r[3]}")
        for r in [r for r in k if r[0] >= 20000]:
            print(f"  NEAR {r[0]:>11,}  {r[1]} {r[2]}  {r[3]}")

    life = q(stick, .5)
    item = 1000 / cpt
    print(f"\nsimulation: 100 needed items of 1k chars, start window {q(ctx,.5):,}, {fixed:,.0f} tok fixed/call")
    for calls in (100, 20, 5):
        w, reread = q(ctx, .5), 0
        for _ in range(calls):
            reread += w
            w += fixed + (100 // calls) * item
        print(f"  {calls:>3} calls: tokens re-read {reread:>11,.0f}, window +{w - q(ctx,.5):>7,.0f}")
    print(f"a 1k-char speculative piece re-sent {life}x = {item * life:,.0f} tokens re-read")


if __name__ == "__main__":
    a = sys.argv[1:]
    since = a[a.index("--since") + 1] if "--since" in a else ""
    roots = [x for x in a if not x.startswith("--") and x != since]
    main(roots or glob.glob(os.path.expanduser("~/.claude/projects/*")), since, "--per-agent" in a)
