#!/usr/bin/env python3
"""Unified empirical ROI audit for /onecall and /navindex across Antigravity & Claude Code.

Usage:
  python scripts/audit_roi.py [--since YYYY-MM-DD] [--json] [--agy-brain DIR] [--cc-projects DIR]

Parses all local session JSONL transcripts (main + subagents) on both hosts and reports:
  - Corpus totals (sessions, requests, tokens, p50/p90 context, p50 turn latency)
  - /onecall adoption (weekly batched share, explicit === N === / oc.py / fastsh_batch, overflows)
  - Transparent 3-tier token & round-trip savings computed at each turn's exact context window
  - /navindex usage (__navi__.md reads, header probes, post-index jumps, [navindex map] hooks)
  - Counterfactual comparison (actual vs. without skills)
"""
# ====================== BEGIN NAV INDEX ======================
# NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex)
#   L46      31B  HOME
#   L47      68B  DEFAULT_AGY
#   L48      56B  DEFAULT_CC
#   L50      39B  LABEL_RE
#   L51      89B  CONV_ID_RE
#   L52      91B  TRUNC_RE
#   L53      65B  OC_PIECE_RE
#   L54     104B  NAV_CMD_RE
#   L55      65B  META_TOOLS
#   L58     236B  unquote
#   L69     168B  parse_ts
#   L78     120B  q
#   L85     210B  text_of
#   L93     1.1K  count_shell_pieces
#   L121    9.8K  audit_antigravity
#   L329    1.4K  parse_cc
#   L359    6.0K  audit_claude
#   L485    1.1K  print_summary
#   L501    797B  main
# ======================= END NAV INDEX =======================

import argparse, glob, json, os, re, sys
from collections import Counter, defaultdict
from datetime import datetime

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HOME = os.path.expanduser("~")
DEFAULT_AGY = os.path.join(HOME, ".gemini", "antigravity", "brain")
DEFAULT_CC = os.path.join(HOME, ".claude", "projects")

LABEL_RE = re.compile(r"===\s*[\d.]+")
CONV_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TRUNC_RE = re.compile(r"<truncated\s+(\d+)\s+bytes>|Output truncated|bytes omitted", re.I)
OC_PIECE_RE = re.compile(r"^\s*\??\s*[\w./-]+\s*::\s*\S+", re.M)
NAV_CMD_RE = re.compile(r"navindex\.py|__navi__\.md|BEGIN NAV INDEX|@nav\b|@slice\b|--outline\b", re.I)
META_TOOLS = {"update_focus", "update_steps", "task_boundary"}


def unquote(v):
    if not isinstance(v, str):
        return str(v)
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        try:
            return json.loads(v)
        except Exception:
            return v[1:-1]
    return v


def parse_ts(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def q(xs, p):
    if not xs:
        return 0
    s = sorted(xs)
    return s[min(len(s) - 1, int(p * (len(s) - 1)))]


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(c.get("text", "") for c in content if isinstance(c, dict))
    return ""


def count_shell_pieces(cmd: str) -> int:
    if not cmd:
        return 0
    if "oc.py" in cmd:
        oc_lines = len(OC_PIECE_RE.findall(cmd))
        c_flags = len(re.findall(r"(?:^|\s)(?:-c|--cmd)\s+", cmd))
        if oc_lines >= 2:
            return min(oc_lines, 15)
        if c_flags >= 2:
            return min(c_flags, 15)
        if "<<" in cmd:
            after = cmd.split("<<", 1)[1]
            lines = [ln.strip() for ln in after.splitlines()[1:]
                     if ln.strip() and not ln.strip().startswith(("EOF", "#"))]
            if len(lines) >= 2:
                return min(len(lines), 15)
    labels = LABEL_RE.findall(cmd)
    if len(labels) >= 2:
        return min(len(labels), 15)
    cmd0 = re.split(r"<<-?\s*['\"]?\w+", cmd)[0]
    parts = [s.strip() for s in re.split(r";|&&|\|\||\n", cmd0) if s.strip()]
    meaningful = [
        p for p in parts
        if not re.match(r"^(cd|set-location|echo|write-output|write-host|set|export|\$\w+\s*=|\w+=|#|if\b|else\b|fi\b|done\b|\}|\{)\b", p, re.I)
    ]
    return min(len(meaningful), 12)


def audit_antigravity(brain_dir, since=""):
    if not os.path.isdir(brain_dir):
        return None
    convs, subagent_ids = [], set()
    for d in sorted(glob.glob(os.path.join(brain_dir, "*")), key=os.path.getmtime):
        if not os.path.isdir(d):
            continue
        cid = os.path.basename(d)
        logs_dir = os.path.join(d, ".system_generated", "logs")
        p = os.path.join(logs_dir, "transcript_full.jsonl")
        if not os.path.isfile(p):
            p = os.path.join(logs_dir, "transcript.jsonl")
        if not os.path.isfile(p):
            continue
        evs = []
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    evs.append(json.loads(line))
                except ValueError:
                    continue
        if not evs:
            continue
        convs.append((cid, evs))
        for i, ev in enumerate(evs):
            if ev.get("type") == "PLANNER_RESPONSE":
                tcs = ev.get("tool_calls") or []
                for tc in tcs:
                    if tc.get("name") == "invoke_subagent":
                        for j in range(i + 1, min(len(evs), i + len(tcs) + 4)):
                            if evs[j].get("type") == "GENERIC":
                                for m in CONV_ID_RE.findall(evs[j].get("content") or ""):
                                    if m != cid:
                                        subagent_ids.add(m)

    tok_in = tok_cache = tok_out = 0
    turn_durations, all_ctx = [], []
    role_counts, role_reqs = Counter(), Counter()
    weekly = defaultdict(lambda: Counter())
    date_min, date_max = "9999-99-99", "0000-00-00"

    FIXED_OVERHEAD = 434
    sh_labelled = sh_ocpy = sh_fastsh_batch = sh_fastsh_run = sh_multi = sh_single = 0
    ov_raw = ov_oc = ov_fastsh = hook_nudges = 0
    rt_exp = rt_mul = rt_par = 0
    tok_exp_rr = tok_exp_gr = tok_mul_rr = tok_mul_gr = tok_par_rr = 0
    nv_md = nv_hdr = nv_jmp = nv_cmd = nv_hook = 0
    rt_nv = 0.0
    tok_nv_rr = tok_nv_bl = 0

    for cid, evs in convs:
        role = "SUB" if cid in subagent_ids else "MAIN"
        planners, i = [], 0
        while i < len(evs):
            if evs[i].get("type") == "PLANNER_RESPONSE":
                tcs = evs[i].get("tool_calls") or []
                between, j = [], i + 1
                while j < len(evs) and evs[j].get("type") != "PLANNER_RESPONSE":
                    between.append(evs[j])
                    j += 1
                planners.append((evs[i], tcs, between))
                i = j
            else:
                i += 1
        if len(planners) < 2:
            continue
        s_date = (planners[0][0].get("created_at") or "")[:10]
        if since and s_date < since:
            continue
        if s_date:
            date_min, date_max = min(date_min, s_date), max(date_max, s_date)
        week = s_date[:7] if s_date else "unknown"
        if s_date:
            try:
                dt_obj = datetime.strptime(s_date, "%Y-%m-%d")
                week = f"{dt_obj.isocalendar()[0]}-W{dt_obj.isocalendar()[1]:02d}"
            except Exception:
                pass

        role_counts[role] += 1
        n_turns = len(planners)
        prev_ts = None
        has_navi, hdr_files = False, set()

        for idx, (ev, tcs, between) in enumerate(planners):
            inp = ev.get("input_tokens") or 0
            cac = ev.get("cache_read_tokens") or 0
            out = ev.get("output_tokens") or 0
            ctx = inp + cac
            rem = max(1, n_turns - idx - 1)
            tok_in += inp; tok_cache += cac; tok_out += out
            all_ctx.append(ctx); role_reqs[role] += 1; weekly[week]["reqs"] += 1

            ts = parse_ts(ev.get("created_at"))
            if ts and prev_ts:
                dt = (ts - prev_ts).total_seconds()
                if 1.0 <= dt <= 180.0:
                    turn_durations.append(dt)
            prev_ts = ts

            for b in between:
                if b.get("type") == "SYSTEM_MESSAGE":
                    sc = b.get("content") or ""
                    if "[Message]" not in sc:
                        if "[navindex map" in sc or "onecall+navindex:" in sc:
                            nv_hook += 1; has_navi = True; rt_nv += 1.0; tok_nv_rr += ctx; weekly[week]["nv"] += 1
                        if "onecall:" in sc:
                            hook_nudges += 1

            act = [tc for tc in tcs if tc.get("name") not in META_TOOLS]
            if len(act) >= 2:
                extra = len(act) - 1
                rt_par += extra; tok_par_rr += extra * ctx

            generics = [x for x in between if x.get("type") == "GENERIC"]
            for k, tc in enumerate(tcs):
                tn = tc.get("name")
                args = tc.get("args") or {}
                res = generics[k] if k < len(generics) else None
                rc = (res.get("content") or "") if res else ""
                rb = len(rc.encode("utf-8"))

                if tn == "run_command":
                    cmd = unquote(args.get("CommandLine", ""))
                    weekly[week]["sh"] += 1
                    is_oc, is_lbl = "oc.py" in cmd, bool(LABEL_RE.search(cmd))
                    pcs = count_shell_pieces(cmd)
                    if is_oc or is_lbl:
                        if is_oc: sh_ocpy += 1
                        else: sh_labelled += 1
                        weekly[week]["bat"] += 1
                        extra = max(1, pcs - 1)
                        rt_exp += extra; tok_exp_rr += extra * ctx; tok_exp_gr += extra * FIXED_OVERHEAD * min(rem, 40)
                    elif pcs >= 2:
                        sh_multi += 1; weekly[week]["bat"] += 1
                        extra = pcs - 1
                        rt_mul += extra; tok_mul_rr += extra * ctx; tok_mul_gr += extra * FIXED_OVERHEAD * min(rem, 40)
                    else:
                        sh_single += 1
                    if rb >= 10000 or TRUNC_RE.search(rc):
                        if is_oc: ov_oc += 1
                        else: ov_raw += 1
                    if NAV_CMD_RE.search(cmd):
                        nv_cmd += 1; has_navi = True
                        if any(x in cmd for x in ("--outline", "--find", "--slice", "--context", "@nav", "@slice", "__navi__.md")):
                            rt_nv += 1.0; tok_nv_rr += ctx; weekly[week]["nv"] += 1

                elif tn == "mcp_fastsh_run_batch":
                    sh_fastsh_batch += 1; weekly[week]["sh"] += 1; weekly[week]["bat"] += 1
                    cmds = args.get("cmds") or args.get("jobs") or []
                    if isinstance(cmds, str):
                        try: cmds = json.loads(cmds)
                        except Exception: cmds = []
                    extra = min(max(2, len(cmds)) - 1, 12) if isinstance(cmds, list) else 1
                    rt_exp += extra; tok_exp_rr += extra * ctx; tok_exp_gr += extra * FIXED_OVERHEAD * min(rem, 40)
                    if rb >= 9500 or TRUNC_RE.search(rc):
                        ov_fastsh += 1

                elif tn == "mcp_fastsh_run":
                    sh_fastsh_run += 1; weekly[week]["sh"] += 1
                    pcs = count_shell_pieces(unquote(args.get("cmd", "")))
                    if pcs >= 2:
                        sh_multi += 1; weekly[week]["bat"] += 1
                        extra = pcs - 1
                        rt_mul += extra; tok_mul_rr += extra * ctx; tok_mul_gr += extra * FIXED_OVERHEAD * min(rem, 40)
                    else:
                        sh_single += 1
                    if rb >= 9500 or TRUNC_RE.search(rc):
                        ov_fastsh += 1

                elif tn == "read_file":
                    fp = unquote(args.get("Path", "")).strip().lower().replace("\\", "/")
                    sl_s, el_s = unquote(args.get("StartLine", "")), unquote(args.get("EndLine", ""))
                    sl, el = (int(sl_s) if sl_s.isdigit() else 0), (int(el_s) if el_s.isdigit() else 0)
                    if "__navi__.md" in fp:
                        nv_md += 1; has_navi = True; rt_nv += 1.5; tok_nv_rr += int(1.5 * ctx); weekly[week]["nv"] += 1
                    elif sl <= 1 and 15 <= el <= 85 and ("BEGIN NAV INDEX" in rc or "NAV INDEX" in rc):
                        nv_hdr += 1; has_navi = True; hdr_files.add(fp)
                        rt_nv += 1.0; tok_nv_rr += ctx; tok_nv_bl += 5000 * min(rem, 20); weekly[week]["nv"] += 1
                    elif sl > 1 and (fp in hdr_files or has_navi):
                        nv_jmp += 1
                    elif "BEGIN NAV INDEX" in rc and sl <= 1 and el == 0:
                        hdr_files.add(fp)

    if not sum(role_counts.values()):
        return None
    sh_tot = sh_labelled + sh_ocpy + sh_fastsh_batch + sh_multi + sh_single
    return dict(
        host="Antigravity", date_range=f"{date_min} .. {date_max}",
        sessions=sum(role_counts.values()), main=role_counts["MAIN"], sub=role_counts["SUB"],
        reqs=sum(role_reqs.values()), tok_total=tok_in + tok_cache + tok_out,
        ctx_p50=q(all_ctx, 0.5), ctx_p90=q(all_ctx, 0.9), turn_sec_p50=round(q(turn_durations, 0.5), 1),
        shell=dict(total=sh_tot, labelled=sh_labelled, ocpy=sh_ocpy, fastsh_batch=sh_fastsh_batch,
                   multi=sh_multi, single=sh_single,
                   batched_pct=round(100.0 * (sh_tot - sh_single) / max(1, sh_tot), 1),
                   ov_raw=ov_raw, ov_oc=ov_oc, ov_fastsh=ov_fastsh, hook_nudges=hook_nudges),
        tier1=dict(rt=rt_exp, tok=tok_exp_rr + tok_exp_gr, reread=tok_exp_rr, growth=tok_exp_gr),
        tier2=dict(rt=rt_par, tok=tok_par_rr),
        tier3=dict(rt=rt_mul, tok=tok_mul_rr + tok_mul_gr),
        navindex=dict(md=nv_md, hdr=nv_hdr, jmp=nv_jmp, cmd=nv_cmd, hook=nv_hook,
                      rt=round(rt_nv, 1), tok=tok_nv_rr + tok_nv_bl),
        weekly={k: dict(v) for k, v in sorted(weekly.items())},
    )


def parse_cc(path):
    reqs, seen, pending = [], set(), []
    is_sub = os.sep + "subagents" + os.sep in os.path.normpath(path)
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try: e = json.loads(line)
            except ValueError: continue
            if e.get("isSidechain") and not is_sub:
                continue
            m = e.get("message") or {}
            c = m.get("content")
            if e.get("type") == "user" and isinstance(c, list):
                pending += [x for x in c if isinstance(x, dict) and x.get("type") == "tool_result"]
            elif e.get("type") == "assistant" and m.get("usage"):
                rid = e.get("requestId") or m.get("id")
                tools = [x for x in c or [] if isinstance(x, dict) and x.get("type") == "tool_use"]
                if rid in seen:
                    reqs[-1]["tools"] += tools
                    continue
                seen.add(rid)
                u = m["usage"]
                reqs.append(dict(
                    ctx=u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0),
                    out=u.get("output_tokens", 0), tools=tools, res=pending,
                    ts=e.get("timestamp") or "", date=(e.get("timestamp") or "")[:10],
                ))
                pending = []
    return is_sub, reqs


def audit_claude(projects_dir, since=""):
    if not os.path.isdir(projects_dir):
        return None
    files = []
    for root in glob.glob(os.path.join(projects_dir, "*")):
        if os.path.isdir(root):
            files += glob.glob(os.path.join(root, "*.jsonl"))
            files += glob.glob(os.path.join(root, "*", "subagents", "*.jsonl"))

    tok_total = 0
    turn_durations, all_ctx = [], []
    role_counts, role_reqs = Counter(), Counter()
    weekly = defaultdict(lambda: Counter())
    date_min, date_max = "9999-99-99", "0000-00-00"
    SHELL, FIXED_OVERHEAD = ("Bash", "PowerShell"), 548

    sh_labelled = sh_ocpy = sh_multi = sh_single = ov = 0
    rt_exp = rt_mul = rt_par = 0
    tok_exp_rr = tok_exp_gr = tok_mul_rr = tok_mul_gr = tok_par_rr = 0
    nv_md = nv_hdr = nv_jmp = nv_cmd = nv_hook = 0
    rt_nv = 0.0
    tok_nv_rr = tok_nv_bl = 0

    for f in sorted(files):
        is_sub, reqs = parse_cc(f)
        if since:
            reqs = [r for r in reqs if r["date"] >= since]
        if len(reqs) < 2:
            continue
        role = "SUB" if is_sub else "MAIN"
        role_counts[role] += 1
        n_turns = len(reqs)
        s_date = reqs[0]["date"]
        if s_date:
            date_min, date_max = min(date_min, s_date), max(date_max, s_date)
        week = s_date[:7] if s_date else "unknown"
        if s_date:
            try:
                dt_obj = datetime.strptime(s_date, "%Y-%m-%d")
                week = f"{dt_obj.isocalendar()[0]}-W{dt_obj.isocalendar()[1]:02d}"
            except Exception:
                pass
        prev_ts = None
        has_navi, hdr_files = False, set()

        for idx, r in enumerate(reqs):
            ctx, out = r["ctx"], r["out"]
            rem = max(1, n_turns - idx - 1)
            tok_total += ctx + out; all_ctx.append(ctx); role_reqs[role] += 1; weekly[week]["reqs"] += 1

            ts = parse_ts(r["ts"])
            if ts and prev_ts:
                dt = (ts - prev_ts).total_seconds()
                if 1.0 <= dt <= 180.0:
                    turn_durations.append(dt)
            prev_ts = ts

            for tr in r["res"]:
                body = text_of(tr.get("content"))
                if "[navindex map" in body or "onecall+navindex:" in body:
                    nv_hook += 1; has_navi = True; rt_nv += 1.0; tok_nv_rr += ctx; weekly[week]["nv"] += 1

            nxt_byid = {tr.get("tool_use_id"): text_of(tr.get("content")) for tr in reqs[idx + 1]["res"]} if idx + 1 < n_turns else {}
            tcs = r["tools"]
            if len(tcs) >= 2:
                extra = len(tcs) - 1
                rt_par += extra; tok_par_rr += extra * ctx

            for t in tcs:
                tn, t_in = t.get("name"), t.get("input") or {}
                body = nxt_byid.get(t.get("id"), "")
                if tn in SHELL:
                    cmd = t_in.get("command") or ""
                    weekly[week]["sh"] += 1
                    is_oc, is_lbl = "oc.py" in cmd, bool(LABEL_RE.search(cmd))
                    pcs = count_shell_pieces(cmd)
                    if "<persisted-output>" in body[:60]:
                        ov += 1
                    if is_oc or is_lbl:
                        if is_oc: sh_ocpy += 1
                        else: sh_labelled += 1
                        weekly[week]["bat"] += 1
                        extra = max(1, pcs - 1)
                        rt_exp += extra; tok_exp_rr += extra * ctx; tok_exp_gr += extra * FIXED_OVERHEAD * min(rem, 40)
                    elif pcs >= 2:
                        sh_multi += 1; weekly[week]["bat"] += 1
                        extra = pcs - 1
                        rt_mul += extra; tok_mul_rr += extra * ctx; tok_mul_gr += extra * FIXED_OVERHEAD * min(rem, 40)
                    else:
                        sh_single += 1
                    if NAV_CMD_RE.search(cmd):
                        nv_cmd += 1; has_navi = True
                        if any(x in cmd for x in ("--outline", "--find", "--slice", "--context", "@nav", "@slice", "__navi__.md")):
                            rt_nv += 1.0; tok_nv_rr += ctx; weekly[week]["nv"] += 1
                elif tn == "Read":
                    fp = (t_in.get("file_path") or "").lower().replace("\\", "/")
                    off, lim = t_in.get("offset") or 0, t_in.get("limit") or 0
                    if "__navi__.md" in fp:
                        nv_md += 1; has_navi = True; rt_nv += 1.5; tok_nv_rr += int(1.5 * ctx); weekly[week]["nv"] += 1
                    elif off <= 1 and 15 <= lim <= 85 and ("BEGIN NAV INDEX" in body or "NAV INDEX" in body):
                        nv_hdr += 1; has_navi = True; hdr_files.add(fp)
                        rt_nv += 1.0; tok_nv_rr += ctx; tok_nv_bl += 5000 * min(rem, 20); weekly[week]["nv"] += 1
                    elif off > 1 and (fp in hdr_files or has_navi):
                        nv_jmp += 1
                    elif "BEGIN NAV INDEX" in body and off <= 1 and lim == 0:
                        hdr_files.add(fp)

    if not sum(role_counts.values()):
        return None
    sh_tot = sh_labelled + sh_ocpy + sh_multi + sh_single
    return dict(
        host="Claude Code", date_range=f"{date_min} .. {date_max}",
        sessions=sum(role_counts.values()), main=role_counts["MAIN"], sub=role_counts["SUB"],
        reqs=sum(role_reqs.values()), tok_total=tok_total,
        ctx_p50=q(all_ctx, 0.5), ctx_p90=q(all_ctx, 0.9), turn_sec_p50=round(q(turn_durations, 0.5), 1),
        shell=dict(total=sh_tot, labelled=sh_labelled, ocpy=sh_ocpy, multi=sh_multi, single=sh_single,
                   batched_pct=round(100.0 * (sh_tot - sh_single) / max(1, sh_tot), 1), overflows=ov),
        tier1=dict(rt=rt_exp, tok=tok_exp_rr + tok_exp_gr, reread=tok_exp_rr, growth=tok_exp_gr),
        tier2=dict(rt=rt_par, tok=tok_par_rr),
        tier3=dict(rt=rt_mul, tok=tok_mul_rr + tok_mul_gr),
        navindex=dict(md=nv_md, hdr=nv_hdr, jmp=nv_jmp, cmd=nv_cmd, hook=nv_hook,
                      rt=round(rt_nv, 1), tok=tok_nv_rr + tok_nv_bl),
        weekly={k: dict(v) for k, v in sorted(weekly.items())},
    )


def print_summary(results):
    for d in results:
        if not d:
            continue
        sh, t1, t2, nv = d["shell"], d["tier1"], d["tier2"], d["navindex"]
        h1 = t1["rt"] * d["turn_sec_p50"] / 3600.0
        h2 = (t1["rt"] + t2["rt"]) * d["turn_sec_p50"] / 3600.0
        print(f"=== {d['host']} ({d['date_range']}) ===")
        print(f"Sessions : {d['sessions']} (Main {d['main']}, Sub {d['sub']}) | Reqs: {d['reqs']:,} | Consumed: {d['tok_total']/1e9:.3f}B tok | p50={d['ctx_p50']:,} | turn={d['turn_sec_p50']}s")
        print(f"Shell    : {sh['total']:,} calls | batched {sh['batched_pct']}% | lbl={sh['labelled']:,} oc.py={sh['ocpy']:,} single={sh['single']:,}")
        print(f"Tier 1   : {t1['rt']:,} RTs | {t1['tok']/1e9:.3f}B tok ({t1['reread']/1e6:.1f}M reread + {t1['growth']/1e6:.1f}M growth) | ~{h1:.1f}h")
        print(f"Tier 1+2 : {t1['rt']+t2['rt']:,} RTs | {(t1['tok']+t2['tok'])/1e9:.3f}B tok | ~{h2:.1f}h")
        print(f"Navindex : md={nv['md']} hdr={nv['hdr']} jmp={nv['jmp']} cmd={nv['cmd']} hook={nv['hook']} -> {nv['rt']:,.1f} RTs | {nv['tok']/1e6:.1f}M tok")
        print()


def main():
    ap = argparse.ArgumentParser(description="Unified /onecall + /navindex ROI audit across Antigravity & Claude Code.")
    ap.add_argument("--since", default="", help="Only include sessions on/after YYYY-MM-DD")
    ap.add_argument("--json", action="store_true", help="Output JSON")
    ap.add_argument("--agy-brain", default=DEFAULT_AGY)
    ap.add_argument("--cc-projects", default=DEFAULT_CC)
    args = ap.parse_args()

    res = [r for r in (audit_antigravity(args.agy_brain, args.since), audit_claude(args.cc_projects, args.since)) if r]
    if not res:
        print("No transcripts found.")
        return 1
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print_summary(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
