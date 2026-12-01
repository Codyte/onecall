# ====================== BEGIN NAV INDEX ======================
# NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex)
# ======================= END NAV INDEX =======================

import json, glob, os, sys

sys.stdout.reconfigure(encoding="utf-8")
AB = os.path.dirname(os.path.abspath(__file__))
for f in sorted(glob.glob(os.path.join(AB, "out-*.json"))):
    try:
        d = json.load(open(f, encoding="utf-8"))
    except ValueError as e:
        print(os.path.basename(f), "invalid json", e)
        continue
    u = d.get("usage") or {}
    ctx = u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
    print(f"{os.path.basename(f)[4:6]} err={d.get('is_error')} turns={d.get('num_turns')} "
          f"s={d.get('duration_ms', 0) / 1000:.0f} "
          f"ctx_sum={ctx:,} read={u.get('cache_read_input_tokens', 0):,} "
          f"write={u.get('cache_creation_input_tokens', 0):,} out={u.get('output_tokens', 0):,}")
for f in sorted(glob.glob(os.path.join(AB, "out-*.json"))):
    try:
        print(f"\n--- {os.path.basename(f)}\n" + (json.load(open(f, encoding="utf-8")).get("result") or "")[:1500])
    except ValueError:
        pass
