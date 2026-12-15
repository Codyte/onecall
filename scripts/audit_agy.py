#!/usr/bin/env python3
"""Audit Antigravity conversation efficiency & behavioral compliance from brain transcripts.

Usage:
  python audit_agy.py [--since YYYY-MM-DD] [--brain DIR] [--top N] [--json]

Reads `<brain>/<conv-id>/.system_generated/logs/transcript_full.jsonl` (falls back to
`transcript.jsonl`) and prints a compact (< 9 KB) report covering:
  - Token consumption (uncached / cache read / output), cache hit rate & mid-session cache busts
  - Context window distribution, Main vs Subagent split, and /handoff cap simulation (100k / 150k)
  - /onecall shell batching, 10 KiB overflows, oc.py adoption, and parallelism per turn
  - read_file volume, duplicate reads, NAV INDEX usage, and blind multi-slice walks
  - Behavioral scorecard: meta-only turns, sleep/polling, flash subagent routing, SKILL.md re-reads
"""
# ====================== BEGIN NAV INDEX ======================
# NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex)
#   L44      89B  DEFAULT_BRAIN
#   L45      46B  META_TOOLS
#   L46      89B  CONV_ID_RE
#   L47      39B  LABEL_RE
#   L48     278B  LOOK_RE
#   L55      61B  EXIT_CODE_RE
#   L56      91B  TRUNC_RE
#   L57      77B  SLEEP_RE
#   L60     120B  q
#   L67     236B  unquote
#   L78     168B  parse_ts
#   L87     312B  shell_pieces
#   L96     1.5K  load_conversations
#   L135     14K  audit
#   L477    2.5K  print_report
#   L501    813B  main
# ======================= END NAV INDEX =======================

import argparse, glob, json, os, re, sys
from collections import Counter, defaultdict
from datetime import datetime

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

DEFAULT_BRAIN = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity", "brain")
META_TOOLS = {"update_focus", "update_steps"}
CONV_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
LABEL_RE = re.compile(r"===\s*[\d.]+")
LOOK_RE = re.compile(
    r"^(?:cd\s+\S+\s*(?:;|&&)\s*)?(?:\w+=\S+\s+)*"
    r"(grep|rg|cat|head|tail|sed\s+-n|ls|dir|find|wc|"
    r"git\s+(?:log|status|show|diff|grep|branch|rev-parse)|"
    r"get-content|gc|select-string|sls|get-childitem|gci|type|test-path)\b",
    re.I,
)
EXIT_CODE_RE = re.compile(r"Command exited with code (\d+)")
TRUNC_RE = re.compile(r"<truncated\s+(\d+)\s+bytes>|Output truncated|bytes omitted", re.I)
SLEEP_RE = re.compile(r"\b(start-sleep|sleep\s+\d+|timeout\s+/t)\b", re.I)


def q(xs, p):
    if not xs:
        return 0
    s = sorted(xs)
    return s[min(len(s) - 1, int(p * (len(s) - 1)))]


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


def shell_pieces(cmd):
    cmd0 = re.split(r"<<-?\s*['\"]?\w+", cmd)[0]
    parts = [s.strip() for s in re.split(r";|&&|\|\||\n", cmd0) if s.strip()]
    return sum(
        1 for p in parts
        if not re.match(r"^(cd|set-location|echo|write-output|write-host|set|export|\$\w+\s*=|\w+=)\b", p, re.I)
    )


def load_conversations(brain_dir):
    convs = []
    subagent_ids = set()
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
    return convs, subagent_ids


def audit(brain_dir, since="", top_n=10):
    convs, subagent_ids = load_conversations(brain_dir)

    sessions = []
    role_stats = defaultdict(lambda: Counter())
    role_peaks = defaultdict(list)
    model_stats = defaultdict(lambda: Counter())

    first_ctx, all_ctx, peak_ctx = [], [], []
    tot_in = tot_cache = tot_out = 0
    elig_in = elig_cache = 0
    cache_busts = Counter()
    cache_bust_tok = Counter()
    sim_100k = sim_150k = 0

    act_per_turn = Counter()
    meta_only_turns = meta_only_tok = 0

    sh_total = sh_labelled = sh_multi = sh_ocpy = sh_single_look = sh_andand = 0
    sh_overflows = oc_overflows = raw_overflows = sh_nearmiss = sh_nonzero = sh_sleep = 0
    sh_sizes = []

    rf_total = rf_dup = rf_navi = rf_blind_walks = rf_onecall_skill = 0
    twin_navindex_maps = missed_navi_opportunities = 0
    rf_bytes = []
    navi_cache = {}
    tok_dir_cache = {}

    def dir_has_navi(d):
        if not d or d.startswith(("\\\\", "//")):
            return False
        if d not in navi_cache:
            navi_cache[d] = os.path.isfile(os.path.join(d, "__navi__.md"))
        return navi_cache[d]

    def resolve_tok_dir(tok):
        if tok in tok_dir_cache:
            return tok_dir_cache[tok]
        res = None
        if ("/" in tok or "\\" in tok) and not tok.startswith(("\\\\", "//", "-")) and "://" not in tok:
            if os.path.isdir(tok):
                res = os.path.normcase(os.path.abspath(tok))
            elif os.path.isfile(tok):
                res = os.path.normcase(os.path.dirname(os.path.abspath(tok)))
        tok_dir_cache[tok] = res
        return res

    sub_models = Counter()
    sub_ws = Counter()
    mt_status = 0
    sched_poll = 0
    waste_reqs = waste_tok = total_reqs = 0
    main_src_reads = main_src_edits = main_gt150k = main_boot = 0

    for cid, evs in convs:
        is_sub = cid in subagent_ids
        role = "SUB" if is_sub else "MAIN"
        planners = []
        i = 0
        while i < len(evs):
            if evs[i].get("type") == "PLANNER_RESPONSE":
                tcs = evs[i].get("tool_calls") or []
                between = []
                j = i + 1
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

        s_in = s_cache = s_out = s_peak = s_errs = 0
        s_models = Counter()
        s_read_seen = set()
        s_slices = defaultdict(list)
        s_navi_dirs = set()
        s_dir_touches = Counter()
        s_boot = False
        for ev in evs:
            if ev.get("type") == "SYSTEM_MESSAGE":
                sc = ev.get("content") or ""
                if "[Message]" not in sc and ("[navindex map" in sc or "onecall+navindex:" in sc):
                    twin_navindex_maps += 1
        prev_ctx = prev_model = prev_ts = None
        prev_between = []
        prev_err = False
        off_100 = off_150 = 0

        for idx, (ev, tcs, between) in enumerate(planners):
            inp = ev.get("input_tokens") or 0
            cac = ev.get("cache_read_tokens") or 0
            out = ev.get("output_tokens") or 0
            ctx = inp + cac
            tot = ctx + out
            model = ev.get("model") or "unknown"
            ts = parse_ts(ev.get("created_at"))

            total_reqs += 1
            tot_in += inp
            tot_cache += cac
            tot_out += out
            s_in += inp
            s_cache += cac
            s_out += out
            if ctx > s_peak:
                s_peak = ctx
            s_models[model] += 1
            all_ctx.append(ctx)

            # Handoff simulation
            e100 = ctx - off_100
            if e100 > 100000:
                off_100 = ctx - 25000
                e100 = 25000
            sim_100k += max(19000, e100)

            e150 = ctx - off_150
            if e150 > 150000:
                off_150 = ctx - 25000
                e150 = 25000
            sim_150k += max(19000, e150)

            if idx == 0:
                first_ctx.append(ctx)
            else:
                elig_in += inp
                elig_cache += cac
                if prev_ctx and prev_ctx > 15000 and cac < prev_ctx * 0.3:
                    dt = (ts - prev_ts).total_seconds() if (ts and prev_ts) else 0
                    if prev_model and model != prev_model:
                        r = "model_switch"
                    elif any(x.get("type") == "CHECKPOINT" for x in prev_between):
                        r = "checkpoint"
                    elif dt > 300:
                        r = "idle_gap_>5m"
                    else:
                        r = "other_miss"
                    cache_busts[r] += 1
                    cache_bust_tok[r] += inp

            if prev_err:
                waste_reqs += 1
                waste_tok += tot

            ms = model_stats[model]
            ms["reqs"] += 1
            ms["in"] += inp
            ms["cache"] += cac
            ms["out"] += out
            ms["ctx"] += ctx

            rs = role_stats[role]
            rs["reqs"] += 1
            rs["in"] += inp
            rs["cache"] += cac
            rs["out"] += out

            action_tcs = [tc for tc in tcs if tc.get("name") not in META_TOOLS]
            if tcs and not action_tcs:
                meta_only_turns += 1
                meta_only_tok += tot
            elif action_tcs:
                k = len(action_tcs)
                act_per_turn[k if k <= 4 else "5+"] += 1

            generics = [x for x in between if x.get("type") == "GENERIC"]
            turn_err = False
            for k, tc in enumerate(tcs):
                tn = tc.get("name")
                args = tc.get("args") or {}
                res = generics[k] if k < len(generics) else None
                rc = (res.get("content") or "") if res else ""
                rb = len(rc.encode("utf-8"))
                if res and (res.get("status") == "ERROR" or res.get("error")):
                    turn_err = True
                    s_errs += 1

                if tn == "run_command":
                    sh_total += 1
                    sh_sizes.append(rb)
                    cmd = unquote(args.get("CommandLine", ""))
                    if "load_handoff.py" in cmd and "--boot" in cmd:
                        s_boot = True
                    is_oc = "oc.py" in cmd
                    if is_oc:
                        sh_ocpy += 1
                    if LABEL_RE.search(cmd):
                        sh_labelled += 1
                    elif shell_pieces(cmd) >= 2:
                        sh_multi += 1
                    elif LOOK_RE.match(cmd.strip()):
                        sh_single_look += 1
                    if "&&" in cmd:
                        sh_andand += 1
                    if SLEEP_RE.search(cmd):
                        sh_sleep += 1
                    if rb >= 10000 or TRUNC_RE.search(rc):
                        sh_overflows += 1
                        if is_oc:
                            oc_overflows += 1
                        else:
                            raw_overflows += 1
                    elif rb >= 8500:
                        sh_nearmiss += 1
                    if re.search(r"(?:^|[;\s|&])(?:rg|grep|select-string|sls)\b", cmd, re.I):
                        for tok in re.findall(r"""(?:[A-Za-z]:[\\/][^\s'"`|;&><]+|[\w./\\-]+)""", cmd):
                            d_tok = resolve_tok_dir(tok)
                            if d_tok:
                                s_dir_touches[d_tok] += 1
                    m_ec = EXIT_CODE_RE.search(rc)
                    if m_ec and m_ec.group(1) != "0":
                        sh_nonzero += 1
                        turn_err = True
                        s_errs += 1

                elif tn == "read_file":
                    rf_total += 1
                    rf_bytes.append(rb)
                    fp_raw = unquote(args.get("Path", "")).strip()
                    fp = fp_raw.lower().replace("\\", "/")
                    sl = unquote(args.get("StartLine", ""))
                    el = unquote(args.get("EndLine", ""))
                    key = (fp, sl, el)
                    if key in s_read_seen:
                        rf_dup += 1
                    s_read_seen.add(key)
                    if fp_raw:
                        d_norm = os.path.normcase(os.path.dirname(os.path.abspath(fp_raw)))
                        if os.path.basename(fp_raw).lower() == "__navi__.md":
                            s_navi_dirs.add(d_norm)
                        else:
                            s_dir_touches[d_norm] += 1
                    if "__navi__.md" in fp:
                        rf_navi += 1
                    if "onecall/skill.md" in fp:
                        rf_onecall_skill += 1
                    if not is_sub and "/src/" in fp:
                        main_src_reads += 1
                    if sl and el:
                        try:
                            s_slices[fp].append((idx, int(sl), int(el)))
                        except ValueError:
                            pass

                elif tn == "edit_file":
                    fp = unquote(args.get("Path", "")).strip().lower().replace("\\", "/")
                    if not is_sub and "/src/" in fp:
                        main_src_edits += 1

                elif tn == "invoke_subagent":
                    sub_models[unquote(args.get("Model", "OMITTED(inherit)"))] += 1
                    sub_ws[unquote(args.get("Workspace", "OMITTED(inherit)"))] += 1

                elif tn == "manage_task":
                    if unquote(args.get("Action", "")) in ("status", "list"):
                        mt_status += 1

                elif tn == "schedule":
                    pr = unquote(args.get("Prompt", "")).lower()
                    if any(w in pr for w in ("check", "poll", "status", "still running")):
                        sched_poll += 1

            prev_ctx, prev_model, prev_ts, prev_between, prev_err = ctx, model, ts, between, turn_err

        for fp, sls in s_slices.items():
            small = [t for t, s, e in sls if (e - s + 1) <= 250]
            if len(set(small)) >= 3:
                rf_blind_walks += 1

        for d_norm, cnt in s_dir_touches.items():
            if cnt >= 3 and d_norm not in s_navi_dirs and dir_has_navi(d_norm):
                missed_navi_opportunities += 1

        role_stats[role]["sessions"] += 1
        role_peaks[role].append(s_peak)
        peak_ctx.append(s_peak)
        if not is_sub:
            if s_peak > 150000:
                main_gt150k += 1
            if s_boot:
                main_boot += 1

        sessions.append(dict(
            cid=cid[:8], role=role, date=s_date, reqs=len(planners),
            total=s_in + s_cache + s_out, unc=s_in, peak=s_peak,
            errs=s_errs, model=s_models.most_common(1)[0][0],
        ))

    if not sessions:
        return None

    tot_proc = tot_in + tot_cache + tot_out
    tot_in_cache = tot_in + tot_cache
    act_turns = sum(act_per_turn.values())
    sub_tot = sum(sub_models.values())
    n_main = role_stats["MAIN"]["sessions"]

    return dict(
        sessions=len(sessions), main=n_main, sub=role_stats["SUB"]["sessions"],
        date_min=min(s["date"] for s in sessions), date_max=max(s["date"] for s in sessions),
        reqs=total_reqs, tot_m=round(tot_proc / 1e6, 2),
        unc_m=round(tot_in / 1e6, 2), cache_m=round(tot_cache / 1e6, 2), out_m=round(tot_out / 1e6, 2),
        hit_pct=round(100.0 * tot_cache / max(1, tot_in_cache), 1),
        hit_elig_pct=round(100.0 * elig_cache / max(1, elig_in + elig_cache), 1),
        prefix_p50=q(first_ctx, 0.5), ctx_p50=q(all_ctx, 0.5), ctx_p90=q(all_ctx, 0.9), ctx_max=max(all_ctx),
        reqs_gt150k_pct=round(100.0 * sum(1 for x in all_ctx if x > 150000) / max(1, total_reqs), 1),
        save_150k_pct=round(100.0 * (tot_in_cache - sim_150k) / max(1, tot_in_cache), 1),
        save_100k_pct=round(100.0 * (tot_in_cache - sim_100k) / max(1, tot_in_cache), 1),
        cache_busts={k: dict(n=v, unc_m=round(cache_bust_tok[k] / 1e6, 2)) for k, v in cache_busts.most_common()},
        batched_pct=round(100.0 * (sh_labelled + sh_multi) / max(1, sh_total), 1),
        ocpy_pct=round(100.0 * sh_ocpy / max(1, sh_total), 1),
        sh_total=sh_total, sh_overflows=sh_overflows,
        oc_overflows=oc_overflows, raw_overflows=raw_overflows,
        sh_overflow_pct=round(100.0 * sh_overflows / max(1, sh_total), 1),
        sh_nearmiss=sh_nearmiss, sh_single_look=sh_single_look, sh_andand=sh_andand,
        sh_nonzero=sh_nonzero, sh_sleep=sh_sleep,
        parallel_pct=round(100.0 * (act_turns - act_per_turn[1]) / max(1, act_turns), 1),
        rf_total=rf_total, rf_mb=round(sum(rf_bytes) / 1e6, 2), rf_dup=rf_dup,
        rf_navi=rf_navi, rf_blind_walks=rf_blind_walks, rf_onecall_skill=rf_onecall_skill,
        twin_navindex_maps=twin_navindex_maps,
        missed_navi_opportunities=missed_navi_opportunities,
        meta_only_turns=meta_only_turns, meta_only_m=round(meta_only_tok / 1e6, 2),
        sub_tot=sub_tot, sub_flash_pct=round(100.0 * sub_models["flash"] / max(1, sub_tot), 1),
        sub_models=dict(sub_models), sub_ws=dict(sub_ws),
        mt_status=mt_status, sched_poll=sched_poll,
        waste_pct=round(100.0 * waste_tok / max(1, tot_proc), 1), waste_m=round(waste_tok / 1e6, 2),
        main_gt150k=main_gt150k, main_boot=main_boot, main_src_reads=main_src_reads, main_src_edits=main_src_edits,
        role_peaks={r: dict(p50=q(role_peaks[r], 0.5), p90=q(role_peaks[r], 0.9), max=max(role_peaks[r]) if role_peaks[r] else 0) for r in ("MAIN", "SUB")},
        models={m: dict(reqs=v["reqs"], unc_m=round(v["in"] / 1e6, 2), cache_m=round(v["cache"] / 1e6, 2),
                        hit=round(100.0 * v["cache"] / max(1, v["in"] + v["cache"]), 1),
                        avg_ctx=v["ctx"] // max(1, v["reqs"]))
                for m, v in sorted(model_stats.items(), key=lambda kv: kv[1]["in"] + kv[1]["cache"], reverse=True)},
        top=sorted(sessions, key=lambda s: s["total"], reverse=True)[:top_n],
    )


def print_report(r):
    print(f"=== Antigravity Efficiency Audit ({r['date_min']} .. {r['date_max']}) ===")
    print(f"Sessions: {r['sessions']} (Main {r['main']}, Sub {r['sub']}) | Reqs: {r['reqs']:,} | Total: {r['tot_m']:.2f} M tok")
    print(f"Split   : uncached {r['unc_m']:.2f} M | cache {r['cache_m']:.2f} M ({r['hit_pct']}% hit, {r['hit_elig_pct']}% excl. step 1) | out {r['out_m']:.2f} M")
    print(f"Context : prefix p50={r['prefix_p50']:,} | req p50={r['ctx_p50']:,} p90={r['ctx_p90']:,} max={r['ctx_max']:,} | >150k={r['reqs_gt150k_pct']}%")
    print(f"Peaks   : MAIN p50={r['role_peaks']['MAIN']['p50']:,} p90={r['role_peaks']['MAIN']['p90']:,} | SUB p50={r['role_peaks']['SUB']['p50']:,} p90={r['role_peaks']['SUB']['p90']:,}")
    print(f"Handoff : cap@150k saves {r['save_150k_pct']}% | cap@100k saves {r['save_100k_pct']}%")
    busts = " | ".join(f"{k}:{v['n']}({v['unc_m']}M)" for k, v in r["cache_busts"].items())
    print(f"Busts   : {busts or 'none'}")
    print("\n--- Behavioral Scorecard ---")
    print(f"Shell   : {r['sh_total']} calls | batched {r['batched_pct']}% | oc.py {r['ocpy_pct']}% | ovfl {r['sh_overflows']} (raw={r['raw_overflows']}, oc={r['oc_overflows']}, {r['sh_overflow_pct']}%) | &&={r['sh_andand']} | sleep={r['sh_sleep']}")
    print(f"Reads   : {r['rf_total']} calls ({r['rf_mb']} MB) | dup={r['rf_dup']} | __navi__={r['rf_navi']} | blind_walks={r['rf_blind_walks']} | missed_navi={r['missed_navi_opportunities']} | onecall/SKILL={r['rf_onecall_skill']}")
    print(f"Twin navindex maps injected: {r['twin_navindex_maps']}")
    print(f"Turns   : parallel(2+)={r['parallel_pct']}% | meta_only={r['meta_only_turns']} ({r['meta_only_m']} M tok) | waste_post_err={r['waste_pct']}% ({r['waste_m']} M)")
    print(f"Agents  : {r['sub_tot']} spawns | flash={r['sub_flash_pct']}% | models={r['sub_models']} | ws={r['sub_ws']}")
    print(f"Main    : >150k={r['main_gt150k']}/{r['main']} | boot={r['main_boot']}/{r['main']} | src_reads={r['main_src_reads']} | src_edits={r['main_src_edits']} | poll(mt={r['mt_status']},sched={r['sched_poll']})")
    print("\n--- Top Models ---")
    for m, v in list(r["models"].items())[:7]:
        print(f"  {m:30s} reqs={v['reqs']:4d} unc={v['unc_m']:5.2f}M cache={v['cache_m']:6.2f}M hit={v['hit']:5.1f}% avgCtx={v['avg_ctx']:7,d}")
    print(f"\n--- Top {len(r['top'])} Heaviest Sessions ---")
    for s in r["top"]:
        print(f"  {s['cid']} {s['role']:4s} {s['date']} reqs={s['reqs']:3d} tot={s['total']/1e6:5.2f}M unc={s['unc']/1e6:4.2f}M peak={s['peak']:7,d} err={s['errs']:2d} {s['model'][:24]}")


def main():
    ap = argparse.ArgumentParser(description="Audit Antigravity conversation efficiency.")
    ap.add_argument("--since", default="", help="Only include sessions starting on/after YYYY-MM-DD")
    ap.add_argument("--brain", default=DEFAULT_BRAIN, help="Path to Antigravity brain directory")
    ap.add_argument("--top", type=int, default=8, help="Number of heaviest sessions to show")
    ap.add_argument("--json", action="store_true", help="Output JSON summary")
    args = ap.parse_args()

    res = audit(args.brain, since=args.since, top_n=args.top)
    if not res:
        print("No matching transcripts found.")
        return 1
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print_report(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
