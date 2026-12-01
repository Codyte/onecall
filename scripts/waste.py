"""Per transcript: where processed tokens went. Usage: python -I waste.py <jsonl>..."""
# ====================== BEGIN NAV INDEX ======================
# NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex)
# ======================= END NAV INDEX =======================

import json, sys, os, collections

for path in sys.argv[1:]:
    reqs = []            # (ctx, out, after_error, tools)
    seen = {}
    last_error = False
    result_bytes = 0
    error_results = 0
    tools = collections.Counter()
    for line in open(path, encoding="utf-8"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        m = e.get("message") or {}
        if e.get("type") == "user" and isinstance(m.get("content"), list):
            errs = [b for b in m["content"] if isinstance(b, dict) and b.get("type") == "tool_result"]
            if errs:
                last_error = any(b.get("is_error") for b in errs)
                error_results += sum(1 for b in errs if b.get("is_error"))
                for b in errs:
                    c = b.get("content")
                    result_bytes += len(json.dumps(c)) if c is not None else 0
        if e.get("type") != "assistant":
            continue
        for b in m.get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                tools[b.get("name")] += 1
        rid = e.get("requestId") or m.get("id")
        u = m.get("usage") or {}
        ctx = u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
        if not ctx:
            continue
        if rid in seen:
            continue
        seen[rid] = True
        reqs.append((ctx, u.get("output_tokens", 0), last_error))
    if not reqs:
        continue
    total = sum(r[0] for r in reqs)
    wasted = sum(r[0] for r in reqs if r[2])
    boot = reqs[0][0]
    growth = (reqs[-1][0] - boot) / max(1, len(reqs) - 1)
    print(f"{os.path.basename(path)[:24]:24} reqs={len(reqs):3} processed={total/1e3:7.1f}k "
          f"after_error_reqs={sum(1 for r in reqs if r[2]):2} wasted={wasted/1e3:6.1f}k ({100*wasted/total:4.1f}%) "
          f"errors={error_results:2} growth/req={growth/1e3:4.1f}k result_bytes={result_bytes/1e3:5.1f}k "
          f"out={sum(r[1] for r in reqs)/1e3:4.1f}k tools={dict(tools.most_common(5))}")
