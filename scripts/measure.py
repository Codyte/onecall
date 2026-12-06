"""Read-only measurement for the onecall question: where does the window come from, what do calls cost,
and why does the PreToolUse gate rarely fire?   (audit.py counts calls; this script counts sources.)

Usage: python measure.py [--since YYYY-MM-DD] [--project SUBSTR] [--gate]
Reports, over main-thread transcripts in ~/.claude/projects:
  1. first-request window per session (fixed prefix: system prompt, tools, skills, hooks, memory)
  2. window growth by source (tool results by tool name vs everything else) and the same weighted by
     how many later requests re-read it (cost, not size)
  3. usage split input / cache_read / cache_creation / output, and a relative cost (1 / 0.1 / 1.25 / 5)
  4. gate replay (--gate): would should_block have fired, and which rule made a lone read-only shell call
     count as dependent (path/word token reuse, 2-digit number proximity, or neither)
  5. lone read-only tool calls in a row across ALL tools (Read/Grep/Glob/shell), not only the shell
Nothing is written; no transcript is modified.
"""
import glob, json, os, re, statistics as st, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "hooks"))
import posttool as P  # noqa: E402

CPT = 2.2  # chars per token in tool results (audit.py measured median)
SHELL = ("Bash", "PowerShell")
READONLY = ("Read", "Grep", "Glob") + SHELL


def q(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else 0


def text_len(c):
    if isinstance(c, str):
        return len(c)
    if isinstance(c, list):
        return sum(len(x.get("text", "")) for x in c if isinstance(x, dict))
    return 0


def text_of(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "".join(x.get("text", "") for x in c if isinstance(x, dict))
    return ""


def load(path):
    """-> list of requests: dict(ctx, usage, tools=[(id,name,input)], results=[(id,len,text)], prompt)"""
    reqs, seen, pending, prompt = [], set(), [], 0
    for line in open(path, encoding="utf-8", errors="replace"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("isSidechain"):
            continue
        m = e.get("message") or {}
        c = m.get("content")
        if e.get("type") == "user":
            if isinstance(c, list) and any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c):
                pending += [(x.get("tool_use_id"), text_len(x.get("content")), text_of(x.get("content")))
                            for x in c if isinstance(x, dict) and x.get("type") == "tool_result"]
            elif not e.get("isMeta"):
                prompt += 1
        elif e.get("type") == "assistant" and m.get("usage"):
            rid = e.get("requestId") or m.get("id")
            tools = [(x.get("id"), x.get("name"), x.get("input") or {})
                     for x in c or [] if isinstance(x, dict) and x.get("type") == "tool_use"]
            if rid in seen:
                reqs[-1]["tools"] += tools
                continue
            seen.add(rid)
            u = m["usage"]
            reqs.append(dict(
                ctx=u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0),
                u=u, tools=tools, results=pending, prompt=prompt,
                date=(e.get("timestamp") or "")[:10]))
            pending = []
    return reqs


def main():
    a = sys.argv[1:]
    since = a[a.index("--since") + 1] if "--since" in a else ""
    proj = a[a.index("--project") + 1] if "--project" in a else ""
    gate = "--gate" in a
    files = []
    for root in glob.glob(os.path.expanduser("~/.claude/projects/*")):
        if proj and proj not in root:
            continue
        files += glob.glob(os.path.join(root, "*.jsonl"))
    sessions = []
    for f in files:
        r = load(f)
        r = [x for x in r if x["date"] >= since] if since else r
        if len(r) >= 5:
            sessions.append(r)
    print(f"sessions={len(sessions)} requests={sum(len(s) for s in sessions)}")

    # 1. first-request window
    first = [s[0]["ctx"] for s in sessions]
    print(f"\n[1] first-request window (fixed prefix + first prompt): p25={q(first,.25):,} p50={q(first,.5):,} p90={q(first,.9):,}")
    last = [s[-1]["ctx"] for s in sessions]
    print(f"    last-request window: p50={q(last,.5):,} p90={q(last,.9):,};  growth first->last p50={q([b-a for a,b in zip(first,last)],.5):,}")

    # 2. growth by source, size and re-read weighted
    size, weighted, other, other_w, total_growth = {}, {}, 0, 0, 0
    for s in sessions:
        names = {}
        n = len(s)
        for k, r in enumerate(s):
            for tid, nm, _ in r["tools"]:
                names[tid] = nm
        for k in range(1, n):
            r, prev = s[k], s[k - 1]
            delta = max(0, r["ctx"] - prev["ctx"])
            total_growth += delta
            got = 0
            for tid, ln, _ in r["results"]:
                tok = ln / CPT
                got += tok
                nm = names.get(tid, "?")
                size[nm] = size.get(nm, 0) + tok
                weighted[nm] = weighted.get(nm, 0) + tok * (n - k)
            rest = max(0, delta - got)
            other += rest
            other_w += rest * (n - k)
    tw = sum(weighted.values()) + other_w or 1
    print(f"\n[2] window growth by source (estimated tokens, chars/{CPT}); 'weighted' = tokens x later requests that re-read them")
    print(f"    total growth {int(total_growth):,}; tool results {int(sum(size.values())):,} ({100*sum(size.values())/(total_growth or 1):.0f}%); rest {int(other):,}")
    for nm, v in sorted(weighted.items(), key=lambda kv: -kv[1])[:9]:
        print(f"    {nm:<14} size {int(size[nm]):>10,}  weighted {100*v/tw:5.1f}% of re-read cost")
    print(f"    {'assistant/user/other':<14} size {int(other):>10,}  weighted {100*other_w/tw:5.1f}% of re-read cost")

    # 3. usage split
    inp = sum(r["u"].get("input_tokens", 0) for s in sessions for r in s)
    cr = sum(r["u"].get("cache_read_input_tokens", 0) for s in sessions for r in s)
    cc = sum(r["u"].get("cache_creation_input_tokens", 0) for s in sessions for r in s)
    out = sum(r["u"].get("output_tokens", 0) for s in sessions for r in s)
    cost = inp + 0.1 * cr + 1.25 * cc + 5 * out or 1
    print(f"\n[3] usage: input {inp:,} | cache_read {cr:,} | cache_creation {cc:,} | output {out:,}")
    print(f"    relative cost share (1 / 0.1 / 1.25 / 5): input {100*inp/cost:.1f}%  cache_read {100*0.1*cr/cost:.1f}%  "
          f"cache_creation {100*1.25*cc/cost:.1f}%  output {100*5*out/cost:.1f}%")
    calls = sum(len(s) for s in sessions)
    print(f"    avg cache_read per request {cr//max(1,calls):,}; avg new (creation+input) per request {(cc+inp)//max(1,calls):,}")

    # 4. gate replay
    if gate:
        replay(sessions)

    # 5. lone read-only calls in a row, all tools
    seq, dep, tools_hist = chain_stats(sessions)
    print(f"\n[5] lone read-only calls (Read/Grep/Glob/shell) directly after another lone read-only call: {seq}")
    print(f"    of which the new input reuses a path-like token from the previous result: {dep} ({100*dep/max(1,seq):.0f}%); independent: {seq-dep}")
    print("    by tool pair (new <- previous):", ", ".join(f"{k}:{v}" for k, v in sorted(tools_hist.items(), key=lambda kv: -kv[1])[:8]))


def pathy(s):
    """tokens that really identify something: contain a path separator, an extension or a digit run, >= 5 chars"""
    return [t for t in re.findall(r"[\w./\\:-]{5,}", s) if re.search(r"[/\\.]|\d{2,}", t)]


def chain_stats(sessions):
    seq = dep = 0
    hist = {}
    for s in sessions:
        prev = None  # (name, input_json) of the previous lone read-only request
        for r in s:
            lone = len(r["tools"]) == 1 and r["tools"][0][1] in READONLY and (
                r["tools"][0][1] not in SHELL or not (P.ACTION.search(r["tools"][0][2].get("command", ""))
                                                      or P.LABEL.search(r["tools"][0][2].get("command", ""))
                                                      or P.pieces(r["tools"][0][2].get("command", "")) > 1))
            if lone and prev is not None:
                # r["results"] holds the result of the PREVIOUS request's call
                pres = "".join(t for _, _, t in r["results"])
                cur_in = json.dumps(r["tools"][0][2], ensure_ascii=False)
                seq += 1
                key = f"{r['tools'][0][1]}<-{prev[0]}"
                hist[key] = hist.get(key, 0) + 1
                if any(t in pres and t not in prev[1] for t in pathy(cur_in)):
                    dep += 1
            prev = (r["tools"][0][1], json.dumps(r["tools"][0][2], ensure_ascii=False)) if lone else None
    return seq, dep, hist


def replay(sessions):
    """Feed every shell call (and its result) through the real hook logic, in order."""
    would_block = quiet = 0
    why = {"first/after-nonshell": 0, "word/path token": 0, "number only": 0, "neither (independent)": 0, "labelled (===)": 0, "action regex": 0, "multi-piece": 0}
    words, acts = {}, {}
    for s in sessions:
        state, prev = {}, None
        for k, r in enumerate(s):
            # results in r["results"] belong to the previous request's calls
            if prev is not None and prev["shell"] and len(prev["shell"]) == 1:
                cmd, rid = prev["shell"][0]
                out = "".join(t for _, _, t in r["results"])
                P.classify(state, cmd, out, 1, rid, prev["prompt"])
            shell = [(i.get("command", ""), None) for _, n, i in r["tools"] if n in SHELL]
            if len(shell) == 1:
                cmd = shell[0][0]
                if state.get("prev_cmd") is None or state.get("prompt") != r["prompt"]:
                    why["first/after-nonshell"] += 1
                elif P.LABEL.search(cmd):
                    why["labelled (===)"] += 1
                elif P.ACTION.search(cmd):
                    why["action regex"] += 1
                    m = P.ACTION.search(cmd).group(0)
                    acts[m] = acts.get(m, 0) + 1
                elif P.pieces(cmd) > 1:
                    why["multi-piece"] += 1
                else:
                    quiet += 1
                    pc, po = state["prev_cmd"], state["prev_out"]
                    tok = [t for t in P.TOKEN.findall(cmd) if not t.startswith("-") and P.MARK.search(t)
                           and t in po and t not in pc]
                    seen = {int(n) for n in re.findall(r"\d+", po) if n not in pc}
                    sl = [g for m in P.SLICE.findall(cmd) for g in m if g]
                    num = any(abs(int(n) - x) <= 20 for n in sl for x in seen)
                    if tok:
                        why["word/path token"] += 1
                        for t in tok[:3]:
                            words[t] = words.get(t, 0) + 1
                    elif num:
                        why["number only"] += 1
                    else:
                        why["neither (independent)"] += 1
                if P.should_block(dict(state), cmd):
                    would_block += 1
            prev = dict(shell=shell, prompt=r["prompt"])
    print(f"\n[4] gate replay over {sum(len(s) for s in sessions)} requests: should_block would have fired {would_block} times")
    print("    lone shell calls by why they were NOT blocked (token = word/path from TOKEN regex found in previous output):")
    for k, v in why.items():
        print(f"      {k:<24} {v}")
    print("    ACTION matches (what exempted the call):", ", ".join(f"{t.strip()}:{n}" for t, n in sorted(acts.items(), key=lambda kv: -kv[1])[:12]))
    print("    most frequent reused 'tokens':", ", ".join(f"{t}:{n}" for t, n in sorted(words.items(), key=lambda kv: -kv[1])[:12]))


if __name__ == "__main__":
    main()
