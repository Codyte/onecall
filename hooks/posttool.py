#!/usr/bin/env python3
"""PostToolUse hook for Bash|PowerShell: a live meter that speaks only on anomalies.

Silent on a normal call (it costs nothing then). It adds one line of context when:
  - the result overflowed the tool cap (30 000 UTF-8 bytes): the model saw a ~2 KB preview only;
  - the result passed 25 000 bytes: one more piece would have lost the whole batch;
  - STREAK single-piece calls in a row came back small: they were one layer, not many.
    Parallel calls in one assistant message (same requestId) are one round-trip, so they
    count as a batch, not as a streak. Their tool_use entries reach the transcript one by one
    (the first sibling's hook may not see the rest yet), so a later sibling undoes the
    provisional streak step the first one took.

Per-session counters live in the temp dir; `--summary SESSION_ID` prints them.
`--selftest` runs the classification checks. Never blocks: any error exits 0 silently.
"""
# ====================== BEGIN NAV INDEX ======================
# NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex)
#   L65     469B  _SCRIPTS
#   L76      84B  SPILL_PATH_RE
#   L77     185B  POSIX_SEARCH_RE
#   L82     123B  ERR_OUT_RE
#   L83      69B  SLEEP_RE
#   L84     127B  PURE_POSIX_RE
#   L85     109B  PS_ONLY_RE
#   L86      27B  READ_MAP_MIN_LINES
#   L89     319B  _fastsh_available
#   L95      94B  LABEL
#   L96      86B  TOKEN
#   L97      90B  MARK
#   L98     312B  ACTION
#   L106    233B  result_text
#   L114    971B  _split_top_cmds
#   L149    298B  pieces
#   L156     82B  program
#   L160    742B  follows
#   L172    201B  SLICE
#   L179    724B  depends
#   L191    970B  siblings
#   L214    291B  _navi_hint
#   L222    351B  _cmd_navi_hint
#   L235    1.2K  _overflow_map
#   L261    5.2K  classify
#   L350    133B  state_path
#   L354    157B  load
#   L362    603B  save
#   L377     70B  _AGY_META_TOOLS
#   L380    1.6K  _pair_tool_calls
#   L421    2.8K  antigravity_recent_runs
#   L489    1.7K  _large_read_maps
#   L532    1.3K  _missed_navi_nudges
#   L564    1.0K  _context_nudge
#   L582    1.1K  _antigravity_latest_ctx
#   L613    1.1K  handle_antigravity
#   L643    445B  _rtk_grep_nudge
#   L654    417B  _handle_claude_read
#   L666    1.2K  _claude_latest_ctx
#   L699    1.6K  main
#   L743    877B  should_block
#   L759    544B  pre
#   L773     14K  selftest
# ======================= END NAV INDEX =======================

import json, os, re, sys, tempfile, time

_SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
try:
    import navbridge
except Exception:
    navbridge = None

CAP, NEAR, SMALL, STREAK = 30000, 25000, 2000, 3  # calibrated by scripts/calibrate.py
AGY_CAP, AGY_NEAR = 10240, 9000  # Antigravity run_command hard cap (10 KiB) / near-cap
HANDOFF_CAP, HANDOFF_IDLE_CTX, HANDOFF_IDLE_SEC = 150000, 100000, 300
SPILL_PATH_RE = re.compile(r"""([A-Za-z]:[\\/][^\s'"<>]+\.txt|/[^\s'"<>]+\.txt)""")
POSIX_SEARCH_RE = re.compile(
    r"(?:^|[;\s|&])(rg|grep|fd|find|cat|head|tail|sed|diff|git\s+(?:log|diff|show|status)|"
    r"Get-Content|Select-String|Get-ChildItem)\b",
    re.I,
)
ERR_OUT_RE = re.compile(r"(?:Command exited with code|Exit code:?)\s+[1-9]\d*|Traceback \(most recent call last\):", re.I)
SLEEP_RE = re.compile(r"(?:^|[;\s|&])(?:sleep|Start-Sleep)\b", re.I)
PURE_POSIX_RE = re.compile(r"^\s*(?:rg|grep|fd|find|cat|head|tail|wc|diff|jq|sed|awk|git\s+(?:status|log|diff|show))\b", re.I)
PS_ONLY_RE = re.compile(r"\b(?:Get-|Select-|Where-|ForEach-|Out-|Set-|New-|Remove-|pwsh|\.ps1|\$\w+)", re.I)
READ_MAP_MIN_LINES = 400


def _fastsh_available():
    """True when fastsh.exe is installed locally (never nudges on machines without fastsh)."""
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.isfile(os.path.join(local, "fastsh", "fastsh.exe")) or bool(
        os.environ.get("FASTSH_AVAILABLE")
    )
LABEL = re.compile(r"=== ?[\d.]+|\boc\.py\b")  # oc.py is a whole layer, never a single piece
TOKEN = re.compile(r"[\w./\\:-]{6,}|\b\d{3,}\b")  # candidate paths, identifiers, ids
MARK = re.compile(r"[/\\._]|\d")  # a candidate counts only with a path/identifier marker
ACTION = re.compile(
    r"\b(git (commit|push|add|checkout|reset|stash|merge|rebase)|sed -i|rebuild|build|install"
    r"|Set-Content|Out-File|Remove-Item|New-Item|Copy-Item|Move-Item|Rename-Item"
    r"|dotnet test|npm run|rm |mv |cp |taskkill|Stop-Process|\.write\(|open\([^)]*['\"][wa]['\"])",
    re.I,
)


def result_text(resp):
    if isinstance(resp, str):
        return resp
    if isinstance(resp, dict):
        return "".join(v for k, v in resp.items() if k in ("stdout", "stderr", "output") and isinstance(v, str))
    return ""


def _split_top_cmds(cmd):
    """Split command on ;, &&, ||, newline outside single/double quotes."""
    segs, buf = [], []
    in_sq = in_dq = False
    i, n = 0, len(cmd)
    while i < n:
        ch = cmd[i]
        if ch == "\\" and in_dq and i + 1 < n:
            buf.append(cmd[i:i + 2])
            i += 2
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
            buf.append(ch)
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
            buf.append(ch)
        elif not in_sq and not in_dq:
            if ch in ";\n":
                segs.append("".join(buf))
                buf = []
            elif cmd[i:i + 2] in ("&&", "||"):
                segs.append("".join(buf))
                buf = []
                i += 2
                continue
            else:
                buf.append(ch)
        else:
            buf.append(ch)
        i += 1
    segs.append("".join(buf))
    return segs


def pieces(cmd):
    """Top-level commands, not counting cd/echo/assignments; a heredoc body is one program."""
    cmd = re.split(r"<<-?\s*['\"]?\w+", cmd)[0]
    return sum(1 for s in _split_top_cmds(cmd)
               if s.strip() and not re.match(r"(cd|echo|set|export|\w+=)\b", s.strip()))


def program(cmd):
    return re.sub(r"^cd [^;&]+[;&]+\s*", "", cmd).split()[:2]


def follows(prev_cmd, prev_out, cmd):
    """cmd depends on the previous call: a retry after an empty/tiny result, reuses a path or
    identifier its output produced, or slices near a line number it printed (90,116 after 94).
    Running the same program again is NOT a dependency (grep, grep, grep on new targets is one layer;
    measure.py 2026-12-06: that shortcut hid the most common missed batch)."""
    if len(prev_out.strip()) < 80:
        return True
    return depends(prev_cmd, prev_out, cmd)


# numbers that locate a slice (sed -n '90,116p', offset/--line/-L N, Select-Object -Skip/-Index): the only numbers
# that can follow a line number a previous output printed. Bounding flags (head -40, cut -c1-200, -A 3) do not count.
SLICE = re.compile(
    r"sed\s+-n\s+['\"]?(\d+)(?:,(\d+))?|(?:offset|--lines?|-L)[= ]\s*(\d+)"
    r"|(?:Select-Object|select)\b[^|;\n]*?(?:-Skip\s+(\d+)|-Index\s+(\d+)(?:\.\.(\d+))?)",
    re.I,
)


def depends(prev_cmd, prev_out, cmd):
    """Strict: cmd reuses a path/identifier or a nearby line number that the previous output produced.
    Words and flags (`--file`, `python`, `workspace`) do not count: only tokens with a path or
    identifier marker (/ \\ . _ or a digit), and line numbers only inside a slice (sed -n 'A,Bp', offset)."""
    toks = [t for t in TOKEN.findall(cmd) if not t.startswith("-") and MARK.search(t)]
    if any(t in prev_out and t not in prev_cmd for t in toks):
        return True
    lines = {int(n) for n in re.findall(r"\d+", prev_out) if n not in prev_cmd}
    nums = [g for m in SLICE.findall(cmd) for g in m if g]
    return any(abs(int(n) - s) <= 20 for n in nums for s in lines)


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


def _navi_hint(path_or_dir):
    if not path_or_dir:
        return ""
    d = path_or_dir if os.path.isdir(path_or_dir) else os.path.dirname(os.path.abspath(path_or_dir))
    navi = os.path.join(d, "__navi__.md")
    return f"Folder map available: {navi}" if os.path.isfile(navi) else ""


def _cmd_navi_hint(cmd):
    if not cmd:
        return ""
    for tok in re.findall(r"""(?:[A-Za-z]:[\\/][^\s'"`|;&><]+|[\w./\\-]+)""", cmd):
        if tok.startswith(("\\\\", "//", "-")) or "://" in tok:
            continue
        if os.path.exists(tok):
            h = _navi_hint(tok)
            if h:
                return h
    return ""


def _overflow_map(state, cmd, out, spill_path=None, max_bytes=850):
    """Build a compact navindex map for an overflowed shell call (<= max_bytes, never mutates disk)."""
    if navbridge is None:
        return ""
    omap = ""
    candidates = []
    if spill_path and os.path.isfile(spill_path):
        candidates.append(spill_path)
    for m in SPILL_PATH_RE.findall(out or ""):
        if os.path.isfile(m) and m not in candidates:
            candidates.append(m)
    hint = navbridge.guess_path_from_cmd(cmd)
    for p in candidates:
        _, omap = navbridge.outline_file(p, max_bytes=max_bytes, max_entries=20, min_lines=20, skip_if_headered=True)
        if omap:
            break
    if not omap and hint and os.path.isfile(hint):
        _, omap = navbridge.outline_file(hint, max_bytes=max_bytes, max_entries=20, min_lines=30, skip_if_headered=True)
    if not omap and out:
        omap = navbridge.outline_text(out, path_hint=hint, max_bytes=max_bytes, max_entries=20, skip_if_headered=True)
    if not navbridge.navindex_present() and not state.get("twin_hinted"):
        state["twin_hinted"] = True
        return (omap + "\n" if omap else "") + navbridge.MISSING_HINT
    return omap


def classify(state, cmd, out, batch=1, rid=None, prompt=None, size=None, cap=CAP, near=NEAR, spill_path=None):
    """Update state in place; return a message or None.

    batch = shell calls seen in request rid; prompt = id of the user turn (a new one resets the
    streak, as does a call that follows from the previous result). size = full result in UTF-8
    bytes when known (the cap counts bytes: 15.5k accented chars overflow like 31k ASCII)."""
    # U+FFFD stands for one undecodable raw byte (e.g. cp1252 output), not its 3-byte UTF-8 form
    size = size or len(out.encode("utf-8", "replace")) - 2 * out.count("�")
    sibling = rid is not None and rid == state.get("rid")
    state["rid"] = rid
    if not sibling:
        iso = state.get("prompt") == prompt and "prev_cmd" in state and not depends(state["prev_cmd"], state["prev_out"], cmd)
        quiet = batch == 1 and pieces(cmd) <= 1 and not LABEL.search(cmd) and not ACTION.search(cmd) and size < SMALL
        state["iso"] = state.get("iso", 0) + 1 if (iso and quiet) else 0
        chained = state.get("prompt") != prompt or (
            "prev_cmd" in state and follows(state["prev_cmd"], state["prev_out"], cmd))
        state["prompt"], state["prev_cmd"], state["prev_out"] = prompt, cmd, out[:near]
        if chained:
            state["streak"] = 0
    state["calls"] = state.get("calls", 0) + 1
    state["chars"] = state.get("chars", 0) + size
    # Identical failing command retry guard (silent on success or changed command shape)
    cmd_norm = " ".join((cmd or "").split())
    is_err = bool(ERR_OUT_RE.search(out or ""))
    retry_msg = None
    if is_err and cmd_norm:
        if not sibling and state.get("last_err_cmd") == cmd_norm:
            state["last_err_cmd"] = None
            state["err_retries"] = state.get("err_retries", 0) + 1
            retry_msg = "onecall: identical failing command retried. Change the command shape, quoting, or arguments before running it again."
        else:
            state["last_err_cmd"] = cmd_norm
    elif not is_err:
        state["last_err_cmd"] = None
    if size > cap:
        state["overflows"] = state.get("overflows", 0) + 1
        state["streak"] = state["posix_shell_streak"] = 0
        base = (f"onecall: this result overflowed ({size:,} bytes > ~{cap:,}); output was truncated. "
                f"Re-run as bounded pieces (sum under {near:,} B) or split into parallel calls instead of reading the saved file whole.")
        if cap == AGY_CAP and "oc.py" not in (cmd or "") and POSIX_SEARCH_RE.search(cmd or ""):
            base += " Tip: route POSIX searches via fastsh (run_batch/run) or oc.py to avoid 10 KiB overflows."
        omap = _overflow_map(state, cmd, out, spill_path=spill_path)
        return f"{base}\n{omap}" if omap else base
    if size > near:
        state["near"] = state.get("near", 0) + 1
        state["streak"] = state["posix_shell_streak"] = 0
        return (f"onecall: {size:,} bytes, close to the ~{cap:,}-byte cap where output gets truncated. "
                "Bound each piece by construction next time.")
    if sibling:
        if state.pop("counted", False):
            state["streak"] = max(0, state.get("streak", 0) - 1)
        return None
    if retry_msg:
        state["streak"] = 0
        return retry_msg
    if cmd and any(SLEEP_RE.match(s.strip()) for s in _split_top_cmds(cmd)):
        state["sleeps"] = state.get("sleeps", 0) + 1
        return "onecall: shell sleep/Start-Sleep detected — never poll with sleep; let background tasks notify reactively."
    if cmd and "&&" in cmd and not ACTION.search(cmd) and not re.match(r"^\s*cd\s+[^;&]+&&\s*[^&]+$", cmd):
        state["and_streak"] = state.get("and_streak", 0) + 1
        if LABEL.search(cmd) or state["and_streak"] >= 2:
            state["and_streak"] = 0
            return "onecall: use `;` instead of `&&` between independent checks so one failure never cancels the rest."
    else:
        state["and_streak"] = 0
    state["counted"] = False
    if size < SMALL and batch == 1 and pieces(cmd) <= 1 and not LABEL.search(cmd) and not ACTION.search(cmd):
        state["streak"] = state.get("streak", 0) + 1
        state["counted"] = True
        if state["streak"] >= STREAK:
            state["streak"] = state["counted"] = state["posix_shell_streak"] = 0
            state["nudges"] = state.get("nudges", 0) + 1
            msg = (f"onecall: {STREAK} small single-piece calls in a row. If they did not depend on each other, "
                   "they were one layer: one call with `=== N ===` labels. Each round-trip re-reads the whole window.")
            nh = _cmd_navi_hint(cmd)
            return f"{msg}\n{nh}" if nh else msg
        return None
    state["streak"] = 0
    if (cmd and not ACTION.search(cmd) and not PS_ONLY_RE.search(cmd) and "oc.py" not in cmd
            and PURE_POSIX_RE.match(cmd) and _fastsh_available()):
        state["posix_shell_streak"] = state.get("posix_shell_streak", 0) + 1
        if state["posix_shell_streak"] >= 2:
            state["posix_shell_streak"] = 0
            return "onecall: 2+ pure POSIX reads in shell — route rg/fd/outline/slice/git-read via fastsh run_batch (in-process, bounded)."
    else:
        state["posix_shell_streak"] = 0
    return None


def state_path(sid):
    return os.path.join(tempfile.gettempdir(), f"onecall-{re.sub(r'[^A-Za-z0-9-]', '', sid or 'none')}.json")


def load(sid):
    try:
        with open(state_path(sid), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save(sid, state, max_age_days=7):
    """Write session state and opportunistically purge stale onecall-*.json files older than 7 days."""
    with open(state_path(sid), "w", encoding="utf-8") as f:
        json.dump(state, f)
    cutoff = time.time() - max_age_days * 86400
    try:
        with os.scandir(tempfile.gettempdir()) as it:
            for ent in it:
                if (ent.name.startswith("onecall-") and ent.name.endswith(".json")
                        and ent.is_file() and ent.stat().st_mtime < cutoff):
                    os.remove(ent.path)
    except OSError:
        pass


_AGY_META_TOOLS = {"update_focus", "update_steps", "task_boundary"}


def _pair_tool_calls(tcs, generics):
    """Pair PLANNER_RESPONSE tool_calls with GENERIC result steps safely even when mixed/meta tools appear."""
    by_id = {}
    for g in generics:
        gid = g.get("tool_call_id") or g.get("id")
        if gid:
            by_id[gid] = g
    if by_id:
        return [(tc, by_id.get(tc.get("tool_call_id") or tc.get("id"), {})) for tc in tcs]
    if len(generics) == len(tcs):
        return list(zip(tcs, generics))
    non_meta = [tc for tc in tcs if tc.get("name") not in _AGY_META_TOOLS]
    if len(generics) == len(non_meta):
        it = iter(generics)
        return [(tc, {} if tc.get("name") in _AGY_META_TOOLS else next(it)) for tc in tcs]
    # Fallback: align run_command/read_file sequentially by result signature without mis-pairing
    paired, g_idx = [], 0
    for tc in tcs:
        name = tc.get("name")
        if name in _AGY_META_TOOLS:
            paired.append((tc, {}))
            continue
        if name == "run_command":
            match = {}
            for k in range(g_idx, len(generics)):
                g = generics[k]
                gc = g.get("content") if isinstance(g.get("content"), str) else ""
                if ("exit_code" in g or "Command exited" in gc or "Command output:" in gc
                        or ".system_generated/steps/" in gc):
                    match = g
                    g_idx = k + 1
                    break
            paired.append((tc, match))
        elif g_idx < len(generics):
            paired.append((tc, generics[g_idx]))
            g_idx += 1
        else:
            paired.append((tc, {}))
    return paired


def antigravity_recent_runs(transcript, after_step=-1, tail=524288):
    """Extract (planner_step, prompt_step, runs, reads) for the latest Antigravity
    PLANNER_RESPONSE with step_index > after_step.
    runs: [(cmd, out, size_override, spill_path)], reads: [(path, start_line, span)]."""
    if not transcript or not os.path.isfile(transcript):
        return None, None, [], []
    with open(transcript, "rb") as f:
        f.seek(max(0, os.path.getsize(transcript) - tail))
        raw = f.read().decode("utf-8", "replace").splitlines()
    entries = []
    for line in raw:
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    prompt = None
    last_idx = None
    for i, e in enumerate(entries):
        t = e.get("type")
        if t == "USER_INPUT":
            prompt = e.get("step_index")
        elif t == "PLANNER_RESPONSE" and isinstance(e.get("tool_calls"), list):
            if (e.get("step_index") or 0) > after_step:
                last_idx = i
    if last_idx is None:
        return None, prompt, [], []
    planner = entries[last_idx]
    pstep = planner.get("step_index") or 0
    tcs = planner.get("tool_calls") or []
    generics = []
    for e in entries[last_idx + 1:]:
        if e.get("type") in ("PLANNER_RESPONSE", "USER_INPUT"):
            break
        if e.get("type") == "GENERIC":
            generics.append(e)
    sys_gen = os.path.dirname(os.path.dirname(os.path.abspath(transcript)))
    runs, reads = [], []
    for tc, g in _pair_tool_calls(tcs, generics):
        name = tc.get("name")
        args = tc.get("args") or {}
        if name == "run_command":
            cmd = args.get("CommandLine") or ""
            out = g.get("content") if isinstance(g.get("content"), str) else ""
            truncated = bool(g.get("truncated_fields")) or ".system_generated/steps/" in out
            spill_path = None
            if truncated and g.get("step_index") is not None:
                cand = os.path.join(sys_gen, "steps", str(g["step_index"]), "output.txt")
                if os.path.isfile(cand):
                    spill_path = cand
            sz = None
            if truncated:
                sz = max(len(out.encode("utf-8", "replace")),
                         os.path.getsize(spill_path) if spill_path else 0, AGY_CAP + 1)
            runs.append((cmd, out, sz, spill_path))
        elif name == "read_file":
            rpath = args.get("Path") or ""
            if rpath:
                sl, el = args.get("StartLine"), args.get("EndLine")
                span = None
                if sl is not None and el is not None:
                    try:
                        span = int(el) - int(sl) + 1
                    except (TypeError, ValueError):
                        span = None
                reads.append((rpath, sl, span))
    return pstep, prompt, runs, reads


def _large_read_maps(state, reads, max_bytes=850):
    """Return compact navindex maps for large unindexed files (on top read or >=2 small slices) + __navi__.md pointer."""
    if navbridge is None or not reads:
        return []
    seen = state.setdefault("mapped_reads", [])
    slices = state.setdefault("read_slices", {})
    msgs = []
    for item in reads:
        rpath, start_line = item[0], item[1]
        span = item[2] if len(item) > 2 else None
        if not rpath or not os.path.isfile(rpath):
            continue
        norm = os.path.normcase(os.path.abspath(rpath))
        if norm in seen:
            continue
        is_top = start_line is None or int(start_line) <= 1
        blind_walk = False
        if not is_top:
            if span is not None and 1 <= int(span) <= 250:
                slices[norm] = slices.get(norm, 0) + 1
                if len(slices) > 50:
                    del slices[next(iter(slices))]
                blind_walk = slices[norm] >= 2
            if not blind_walk:
                continue
        n_lines, omap = navbridge.outline_file(rpath, max_bytes=max_bytes, max_entries=20,
                                               min_lines=READ_MAP_MIN_LINES, skip_if_headered=True)
        if not omap:
            continue
        seen.append(norm)
        if len(seen) > 50:
            del seen[:-50]
        nh = _navi_hint(rpath)
        hdr = (f"onecall+navindex (blind walk on {os.path.basename(rpath)}, {n_lines} lines, no NAV INDEX header)."
               if blind_walk else
               f"onecall+navindex: {os.path.basename(rpath)} ({n_lines} lines, no NAV INDEX header).")
        msg = f"{hdr} Jump directly:\n{omap}"
        if nh:
            msg = f"{msg}\n{nh}"
        msgs.append(msg)
    return msgs


def _missed_navi_nudges(state, reads):
    """Fire once per folder per session when 2+ files are read in a directory that has an unread __navi__.md."""
    if not reads:
        return []
    read_dirs = set(state.get("navi_read_dirs") or [])
    nudged = state.setdefault("navi_nudged_dirs", [])
    counts = state.setdefault("dir_read_counts", {})
    msgs = []
    for item in reads:
        rpath = item[0]
        if not rpath:
            continue
        abs_p = os.path.abspath(rpath)
        d_raw = os.path.dirname(abs_p)
        d_norm = os.path.normcase(d_raw)
        if os.path.basename(abs_p).lower() == "__navi__.md":
            read_dirs.add(d_norm)
            continue
        counts[d_norm] = counts.get(d_norm, 0) + 1
        if len(counts) > 80:
            del counts[next(iter(counts))]
        if counts[d_norm] >= 2 and d_norm not in read_dirs and d_norm not in nudged:
            navi = os.path.join(d_raw, "__navi__.md")
            if os.path.isfile(navi):
                nudged.append(d_norm)
                if len(nudged) > 50:
                    del nudged[:-50]
                msgs.append(f"navindex: {navi} exists (2+ files read here without opening it). Read the folder map first.")
    state["navi_read_dirs"] = list(read_dirs)[-50:]
    return msgs


def _context_nudge(state, ctx, now_ts=None, cap_tok=HANDOFF_CAP, idle_ctx=HANDOFF_IDLE_CTX, idle_sec=HANDOFF_IDLE_SEC):
    """Fire at most once per session when context crosses 150k, or once after >5 min idle at >=100k."""
    msg = None
    prev_ts = state.get("last_ts")
    if ctx >= cap_tok and not state.get("handoff_150k_nudged"):
        state["handoff_150k_nudged"] = True
        msg = (f"handoff: context reached {ctx:,} tokens (>= {cap_tok:,}). "
               "Finish the current step cleanly and run /compact <next step> (same host/model) or /handoff to avoid high re-read cost.")
    elif (ctx >= idle_ctx and prev_ts is not None and now_ts is not None
          and (now_ts - prev_ts) > idle_sec and not state.get("handoff_idle_nudged")):
        state["handoff_idle_nudged"] = True
        msg = (f"handoff: >5 min idle at {ctx:,} tokens (prompt cache likely expired). "
               "Consider /compact <next step> or /handoff before heavy new work.")
    if now_ts is not None:
        state["last_ts"] = now_ts
    return msg


def _antigravity_latest_ctx(transcript, tail=65536):
    """Read latest PLANNER_RESPONSE (ctx_tokens, epoch_seconds) from transcript tail."""
    if not transcript or not os.path.isfile(transcript):
        return 0, None
    try:
        with open(transcript, "rb") as f:
            f.seek(max(0, os.path.getsize(transcript) - tail))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return 0, None
    for line in reversed(lines):
        if '"PLANNER_RESPONSE"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "PLANNER_RESPONSE":
            ctx = (e.get("input_tokens") or 0) + (e.get("cache_read_tokens") or 0)
            ts_s = e.get("created_at") or ""
            ep = None
            if ts_s:
                try:
                    from datetime import datetime
                    ep = datetime.fromisoformat(ts_s.replace("Z", "+00:00")).timestamp()
                except Exception:
                    ep = None
            return ctx, ep
    return 0, None


def handle_antigravity(ev):
    """Antigravity PostInvocation hook: inspect latest run_command, read_file, and context ceiling."""
    sid = ev.get("conversationId") or "antigravity"
    tr = ev.get("transcriptPath")
    state = load(sid)
    pstep, prompt, runs, reads = antigravity_recent_runs(tr, state.get("agy_step", -1))
    if pstep is None:
        print("{}")
        return
    msgs = []
    batch = len(runs)
    for cmd, out, sz, spill_path in runs:
        m = classify(state, cmd, out, batch=batch, rid=f"agy-{pstep}", prompt=prompt,
                     size=sz, cap=AGY_CAP, near=AGY_NEAR, spill_path=spill_path)
        if m:
            msgs.append(m)
    msgs.extend(_large_read_maps(state, reads))
    msgs.extend(_missed_navi_nudges(state, reads))
    ctx, ep = _antigravity_latest_ctx(tr)
    cn = _context_nudge(state, ctx, ep)
    if cn:
        msgs.append(cn)
    state["agy_step"] = pstep
    save(sid, state)
    if msgs:
        print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": "\n".join(msgs)}}]}))
    else:
        print("{}")


def _rtk_grep_nudge(cmd, out):
    """Claude Code only: warn when `grep` with `"` returns empty (RTK drops double quotes)."""
    if not cmd or len((out or "").strip()) > 0 or '"' not in cmd:
        return None
    if "/usr/bin/grep" in cmd:
        return None
    if re.search(r"(?:^|[;\s|&])grep\b", cmd):
        return 'onecall: empty `grep` with `"` in pattern — RTK `grep` drops quotes; use `rg` or `/usr/bin/grep`.'
    return None


def _handle_claude_read(state, inp):
    fpath = inp.get("file_path") or ""
    offset = inp.get("offset")
    limit = inp.get("limit")
    start = int(offset) if offset is not None else None
    span = int(limit) if limit is not None else None
    item = [(fpath, start, span)]
    msgs = _large_read_maps(state, item)
    msgs.extend(_missed_navi_nudges(state, item))
    return "\n".join(msgs) if msgs else None


def _claude_latest_ctx(transcript, tail=65536):
    """Read latest assistant usage (ctx_tokens, epoch_seconds) from Claude Code transcript tail."""
    if not transcript or not os.path.isfile(transcript):
        return 0, None
    try:
        with open(transcript, "rb") as f:
            f.seek(max(0, os.path.getsize(transcript) - tail))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return 0, None
    for line in reversed(lines):
        if '"usage"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        m = e.get("message") or {}
        u = m.get("usage") if e.get("type") == "assistant" else None
        if isinstance(u, dict):
            ctx = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
            ts_s = e.get("timestamp") or ""
            ep = None
            if ts_s:
                try:
                    from datetime import datetime
                    ep = datetime.fromisoformat(ts_s.replace("Z", "+00:00")).timestamp()
                except Exception:
                    ep = None
            return ctx, ep
    return 0, None


def main():
    ev = json.load(sys.stdin)
    if "hookEventName" in ev:
        handle_antigravity(ev)
        return
    tool = ev.get("tool_name")
    tr_path = ev.get("transcript_path")
    if tool == "Read":
        sid = ev.get("session_id")
        state = load(sid)
        msg = _handle_claude_read(state, ev.get("tool_input") or {})
        ctx, ep = _claude_latest_ctx(tr_path)
        cn = _context_nudge(state, ctx, ep)
        if cn:
            msg = f"{msg}\n{cn}" if msg else cn
        save(sid, state)
        if msg:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))
        return
    if tool not in ("Bash", "PowerShell"):
        return
    sid = ev.get("session_id")
    state = load(sid)
    try:
        rid, batch = siblings(tr_path, ev.get("tool_use_id"))
    except Exception:
        rid, batch = None, 1
    resp = ev.get("tool_response")
    persisted = resp.get("persistedOutputSize") if isinstance(resp, dict) else None  # set only on overflow
    cmd = (ev.get("tool_input") or {}).get("command", "")
    out = result_text(resp)
    msg = classify(state, cmd, out, batch, rid, ev.get("prompt_id"), persisted)
    rtk_msg = _rtk_grep_nudge(cmd, out)
    if rtk_msg:
        msg = f"{msg}\n{rtk_msg}" if msg else rtk_msg
    ctx, ep = _claude_latest_ctx(tr_path)
    cn = _context_nudge(state, ctx, ep)
    if cn:
        msg = f"{msg}\n{cn}" if msg else cn
    save(sid, state)
    if msg:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))


def should_block(state, cmd):
    """PreToolUse gate: refuse the 3rd isolated read-only single-piece call that does not follow from
    the previous result. Retrying the identical command goes through (a false positive costs one call)."""
    if state.get("denied") == cmd:
        state["denied"] = None
        return None
    if state.get("iso", 0) < STREAK - 1 or pieces(cmd) > 1 or LABEL.search(cmd) or ACTION.search(cmd):
        return None
    if "prev_cmd" in state and depends(state["prev_cmd"], state["prev_out"], cmd):
        return None
    state["denied"] = cmd
    state["blocks"] = state.get("blocks", 0) + 1
    return (f"onecall: {state['iso']} isolated read-only calls already ran. Group this with the next questions into ONE call "
            "(`=== N ===` labels, bound each piece with head -N | cut -c1-M). Resend the identical command to override.")


def pre():
    ev = json.load(sys.stdin)
    if ev.get("tool_name") not in ("Bash", "PowerShell"):
        return
    sid = ev.get("session_id")
    state = load(sid)
    msg = should_block(state, (ev.get("tool_input") or {}).get("command", ""))
    with open(state_path(sid), "w", encoding="utf-8") as f:
        json.dump(state, f)
    if msg:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                  "permissionDecisionReason": msg}}))


def selftest():
    o = lambda n: "x" * n
    g = {"iso": 2, "prev_cmd": "ls", "prev_out": "x" * 100}  # the block gate
    assert "ONE call" in should_block(g, "pwd") and should_block(g, "pwd") is None  # retry passes
    g = {"iso": 2, "prev_cmd": "ls", "prev_out": "x" * 100}
    assert should_block(g, "echo '=== 1 ==='; pwd") is None and should_block(g, "git commit -m x") is None
    assert should_block({"iso": 1}, "pwd") is None
    assert should_block({"iso": 2, "prev_cmd": "grep -n a b", "prev_out": "b:244: a"}, "sed -n '244,250p' b") is None
    o = lambda n: "x" * n
    s = {}
    assert classify(s, "echo '=== 1 ==='; ls", o(500)) is None
    z = {}; [classify(z, "python scripts/oc.py -f p.txt", o(99)) for _ in range(4)]; assert z["streak"] == 0 and not z.get("nudges")
    assert classify(s, "ls", o(100)) is None and classify(s, "pwd", o(100)) is None
    assert "single-piece" in classify(s, "git status", o(100))
    assert s["streak"] == 0 and s["nudges"] == 1
    assert "overflowed" in classify(s, "cat big", o(45000))
    assert "close to" in classify(s, "sed -n 1,900p x", o(26000))
    assert classify(s, "grep -c x y", o(15000)) is None
    assert s["calls"] == 7 and s["overflows"] == 1 and s["near"] == 1
    assert result_text({"stdout": "abc", "stderr": "de", "interrupted": False}) == "abcde"
    b = {}  # the cap counts UTF-8 bytes; persistedOutputSize wins; U+FFFD was one raw byte
    assert "close to" in classify(b, "x", "é" * 13000) and "overflowed" in classify(b, "y", o(9), size=31002)
    assert classify(b, "z", "�" * 15500) is None
    # what counts as one piece, an action, a dependent call
    assert pieces("cd x; git log -1; ls") == 2 and pieces("cd x; grep y z | head") == 1
    assert pieces("python - <<'EOF'\na; b\nEOF") == 1
    assert ACTION.search("git commit -m x") and not ACTION.search("git log -3")
    assert follows("grep -n foo a.py", "a.py:244: foo", "sed -n '244,250p' a.py")  # line number from output
    assert follows("pwsh t.ps1 open", "err", "pwsh t.ps1 open --retry")  # retry
    assert follows("grep -nE 'a|b' p.py", "", "python - <<'EOF'")  # empty result: a retry
    big = "x" * 100
    assert follows("python find.py", big + " lines 94/99/112", "sed -n '90,116p' posttool.py")  # near, no shared token
    assert not follows("ls", big, "pwd") and not follows("ls", big + " 94", "sed -n '300,320p' y")
    # measure.py 2026-12-06: flags, bounds and same-program reruns were read as dependencies
    assert not depends("python a.py --file x", big + " --file python import workspace", "python b.py --file y")
    assert not depends("grep -n foo a.py", "a.py:44: foo\\n" + big, "grep -n bar c.py | head -40 | cut -c1-200")
    assert not follows("grep -rn foo src", big, "grep -rn bar docs")  # same program, new target: one layer
    assert depends("ls src", big + "\\nsrc/app/main.py", "cat src/app/main.py")  # a path the output produced
    u = {}  # a new user turn and a dependent call both reset the streak
    classify(u, "ls", o(99), prompt="p1"); classify(u, "pwd", o(99), prompt="p1"); assert u["streak"] == 2
    classify(u, "whoami", o(99), prompt="p2"); assert u["streak"] == 1
    classify(u, "grep -n foo a.py", "a.py:244: foo", prompt="p2"); assert u["streak"] == 2
    assert classify(u, "sed -n '244,250p' a.py", o(9), prompt="p2") is None and u["streak"] == 1
    p = {}  # parallel calls in one request never build a streak
    assert all(classify(p, f"ls {i}", o(100), batch=3) is None for i in range(5)) and p["streak"] == 0
    r = {}  # siblings flushed late: the first sees batch=1, the later ones undo its step
    assert classify(r, "ls", o(99), 1, "q1") is None and classify(r, "pwd", o(99), 1, "q2") is None
    assert classify(r, "id", o(99), 1, "q3") is not None  # 3rd distinct request: nudge
    r = {"streak": 1}
    classify(r, "i", o(99), 1, "p"); assert r["streak"] == 2
    assert classify(r, "j", o(99), 1, "p") is None and r["streak"] == 1
    assert classify(r, "k", o(99), 3, "p") is None and r["streak"] == 1
    assert classify(r, "z", o(99), 1, None) is None and r["streak"] == 2  # unknown rid never merges
    import tempfile as tf
    rows = [{"requestId": "r1", "message": {"content": [{"type": "tool_use", "id": i, "name": "Bash"}]}}
            for i in ("a", "b")] + [{"requestId": "r2", "message": {"content": [{"type": "tool_use", "id": "c", "name": "Bash"}]}}]
    with tf.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in rows))
    assert siblings(f.name, "a") == ("r1", 2) and siblings(f.name, "c") == ("r2", 1) and siblings(f.name, "zz") == (None, 1)
    os.remove(f.name)
    i = {}  # iso counts calls with no token reuse, even when the output is tiny; a dependent call resets it
    classify(i, "wc -l a.py", "276", prompt="p"); classify(i, "wc -l b.py", "30", prompt="p"); classify(i, "git branch", "main", prompt="p")
    assert i["iso"] == 2 and should_block(i, "ls scripts") is not None
    classify(i, "grep -n foo a.py", "a.py:244: foo", prompt="p"); classify(i, "sed -n '244,250p' a.py", "x", prompt="p"); assert i["iso"] == 0
    # Antigravity PostInvocation transcript parsing + 10 KiB cap
    agy_rows = [
        {"step_index": 1, "type": "USER_INPUT", "content": "hi"},
        {"step_index": 2, "type": "PLANNER_RESPONSE", "tool_calls": [
            {"name": "read_file", "args": {"Path": "a.py"}},
            {"name": "run_command", "args": {"CommandLine": "cat huge.txt"}},
        ]},
        {"step_index": 3, "type": "GENERIC", "content": "file body"},
        {"step_index": 4, "type": "GENERIC", "content": "x" * 9500, "truncated_fields": ["content"]},
    ]
    with tf.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in agy_rows))
    pstep, pr, runs, reads = antigravity_recent_runs(f.name, after_step=-1)
    assert pstep == 2 and pr == 1 and len(runs) == 1 and runs[0][0] == "cat huge.txt" and runs[0][2] == AGY_CAP + 1
    assert reads == [("a.py", None, None)]
    assert antigravity_recent_runs(f.name, after_step=2)[0] is None
    as_ = {}
    assert "overflowed" in classify(as_, runs[0][0], runs[0][1], size=runs[0][2], cap=AGY_CAP, near=AGY_NEAR)
    assert "close to" in classify(as_, "ls", "x" * 9500, cap=AGY_CAP, near=AGY_NEAR)
    os.remove(f.name)
    # F12 + F13: mixed meta/read/run pairing (meta skipped) + steps/<idx>/output.txt spill resolution
    agy_dir = tf.mkdtemp()
    logs_d = os.path.join(agy_dir, ".system_generated", "logs")
    step_d = os.path.join(agy_dir, ".system_generated", "steps", "14")
    os.makedirs(logs_d); os.makedirs(step_d)
    big_py_txt = "\n".join(f"def fn_{k}():\n    return {k}\n" for k in range(250))
    step_out = os.path.join(step_d, "output.txt")
    with open(step_out, "w", encoding="utf-8") as sf:
        sf.write(big_py_txt)
    tr_path = os.path.join(logs_d, "transcript.jsonl")
    mixed_rows = [
        {"step_index": 10, "type": "USER_INPUT", "content": "go"},
        {"step_index": 11, "type": "PLANNER_RESPONSE", "tool_calls": [
            {"name": "update_focus", "args": {"focus": "working"}},
            {"name": "read_file", "args": {"Path": "b.py", "StartLine": 10, "EndLine": 80}},
            {"name": "run_command", "args": {"CommandLine": "python tool.py"}},
        ]},
        {"step_index": 13, "type": "GENERIC", "content": "Showing lines 10-80"},
        {"step_index": 14, "type": "GENERIC", "exit_code": 0, "content": "short preview", "truncated_fields": ["content"]},
    ]
    with open(tr_path, "w", encoding="utf-8") as tfp:
        tfp.write("\n".join(json.dumps(r) for r in mixed_rows))
    _, _, mruns, mreads = antigravity_recent_runs(tr_path, after_step=-1)
    assert len(mruns) == 1 and mruns[0][0] == "python tool.py" and mruns[0][3] == step_out, mruns
    assert mreads == [("b.py", 10, 71)], mreads
    # overflow with spilled code file + large unindexed read_file map injection + F11 + F14 + F15
    tmp_sub = tf.mkdtemp()
    with open(os.path.join(tmp_sub, "__navi__.md"), "w", encoding="utf-8") as nf:
        nf.write("# navi\n")
    py_tmp = os.path.join(tmp_sub, "sample_mod.py")
    with open(py_tmp, "w", encoding="utf-8") as pf:
        pf.write(big_py_txt)
    if navbridge and navbridge.navindex_present():
        ov = classify({}, f"cat {py_tmp}", f"full output at {py_tmp}", size=AGY_CAP + 50, cap=AGY_CAP, near=AGY_NEAR, spill_path=mruns[0][3])
        assert "[navindex map" in ov and "fn_0" in ov, ov
        st_r = {}
        rm = _large_read_maps(st_r, [(py_tmp, None)])
        assert len(rm) == 1 and "onecall+navindex:" in rm[0] and "fn_0" in rm[0] and "Folder map available:" in rm[0], rm
        assert _large_read_maps(st_r, [(py_tmp, None)]) == []  # once per file per session
        assert _large_read_maps({}, [(py_tmp, 50)]) == []      # single sliced read skipped
        # F14: >=2 small slices on same unindexed file triggers blind-walk map
        bw_st = {}
        assert _large_read_maps(bw_st, [(py_tmp, 20, 80)]) == []
        bw = _large_read_maps(bw_st, [(py_tmp, 90, 80)])
        assert len(bw) == 1 and "blind walk" in bw[0] and "fn_0" in bw[0] and "Folder map available:" in bw[0], bw
        # F11: Claude Code Read hook helper
        cr = _handle_claude_read({}, {"file_path": py_tmp, "offset": 1, "limit": 100})
        assert cr and "onecall+navindex:" in cr and "fn_0" in cr, cr
        assert _handle_claude_read({}, {"file_path": py_tmp, "offset": 50, "limit": 50}) is None
    import shutil
    shutil.rmtree(tmp_sub, ignore_errors=True)
    shutil.rmtree(agy_dir, ignore_errors=True)
    # Wave 3: F64 quotes, F65 ACTION, F66 SLICE PS, F68 RTK grep, F18 stale state cleanup
    assert pieces("""pwsh -c "Write-Output 'a; b'" """) == 1
    assert pieces("""grep -n "a||b" x.py; ls""") == 2
    for act in ("New-Item foo", "Copy-Item a b", "Move-Item a b", "Rename-Item a b",
                "git merge main", "git rebase main", "dotnet test", "npm run build"):
        assert ACTION.search(act), act
    assert follows("grep -n foo a.py", "a.py:244: foo", "Get-Content a.py | Select-Object -Skip 240 -First 20")
    assert follows("grep -n foo a.py", "a.py:244: foo", "Get-Content a.py | Select-Object -Index 240..250")
    assert "RTK" in (_rtk_grep_nudge('grep -n "foo" a.py', "") or "")
    assert _rtk_grep_nudge('/usr/bin/grep -n "foo" a.py', "") is None
    assert _rtk_grep_nudge('rg "foo" a.py', "") is None
    assert _rtk_grep_nudge('grep -n "foo" a.py', "a.py:1:foo") is None
    stale_s = state_path("selftest-stale-000")
    with open(stale_s, "w", encoding="utf-8") as sf:
        sf.write("{}")
    old_ts = time.time() - 8 * 86400
    os.utime(stale_s, (old_ts, old_ts))
    save("selftest-fresh-000", {"ok": 1})
    assert not os.path.exists(stale_s) and os.path.exists(state_path("selftest-fresh-000"))
    os.remove(state_path("selftest-fresh-000"))
    # Wave 4: missed_navi nudge, 150k/idle handoff sensor, and fastsh/oc.py overflow routing hint
    mn_dir = tf.mkdtemp()
    with open(os.path.join(mn_dir, "__navi__.md"), "w", encoding="utf-8") as nf:
        nf.write("# map\n")
    fa, fb = os.path.join(mn_dir, "a.py"), os.path.join(mn_dir, "b.py")
    mn_st = {}
    assert _missed_navi_nudges(mn_st, [(fa, 1, 20)]) == []
    m2 = _missed_navi_nudges(mn_st, [(fb, 1, 20)])
    assert len(m2) == 1 and "__navi__.md" in m2[0], m2
    assert _missed_navi_nudges(mn_st, [(fa, 1, 20)]) == []  # once per folder
    mn_ok = {}
    assert _missed_navi_nudges(mn_ok, [(os.path.join(mn_dir, "__navi__.md"), 1, 20)]) == []
    assert _missed_navi_nudges(mn_ok, [(fa, 1, 20), (fb, 1, 20)]) == []  # already read __navi__.md
    shutil.rmtree(mn_dir, ignore_errors=True)
    hc_st = {}
    assert _context_nudge(hc_st, 90000, now_ts=1000.0) is None
    assert _context_nudge(hc_st, 110000, now_ts=1100.0) is None
    idle_m = _context_nudge(hc_st, 110000, now_ts=1500.0)
    assert idle_m and ">5 min idle" in idle_m, idle_m
    assert _context_nudge(hc_st, 115000, now_ts=2000.0) is None  # once per session
    cap_m = _context_nudge(hc_st, 155000, now_ts=2010.0)
    assert cap_m and "150,000" in cap_m, cap_m
    assert _context_nudge(hc_st, 180000, now_ts=2020.0) is None  # once per session
    ov_hint = classify({}, "rg pattern src/", "x" * 12000, size=12000, cap=AGY_CAP, near=AGY_NEAR)
    assert "fastsh" in ov_hint and "oc.py" in ov_hint, ov_hint
    # Wave 4b: identical failing command retry guard + Claude Code _claude_latest_ctx
    er_st = {}
    assert classify(er_st, "python bad.py", "Command exited with code 1\nSyntaxError") is None
    rm_err = classify(er_st, "python bad.py", "Command exited with code 1\nSyntaxError")
    assert rm_err and "identical failing command" in rm_err, rm_err
    assert classify(er_st, "python bad.py", "Command exited with code 0\nok") is None
    cc_rows = [
        {"type": "assistant", "timestamp": "2026-12-20T10:00:00Z",
         "message": {"usage": {"input_tokens": 500, "cache_read_input_tokens": 160000, "cache_creation_input_tokens": 1000}}}
    ]
    with tf.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as cf:
        cf.write("\n".join(json.dumps(r) for r in cc_rows))
    c_ctx, c_ep = _claude_latest_ctx(cf.name)
    assert c_ctx == 161500 and c_ep is not None
    os.remove(cf.name)
    # Wave 4c: sleep/Start-Sleep guard + && guard on independent read-only checks
    sl_m = classify({}, "sleep 5; echo ok", "ok")
    assert sl_m and "sleep" in sl_m.lower(), sl_m
    assert classify({}, 'git commit -m "warn on sleep"', "ok") is None
    and_lbl = classify({}, "echo === 1 === && ls && echo === 2 === && pwd", "ok")
    assert and_lbl and "`;`" in and_lbl, and_lbl
    assert classify({}, "git add a.py && git commit -m x", "ok") is None
    assert classify({}, "cd foo && ls", "ok") is None
    and_st = {}
    assert classify(and_st, "ls && pwd", "a" * 3000) is None
    and_m2 = classify(and_st, "rg a && rg b", "a" * 3000)
    assert and_m2 and "`;`" in and_m2, and_m2
    # Wave 4d: pure POSIX read-only streak -> fastsh nudge (zero false positives on PS/ACTION)
    os.environ["FASTSH_AVAILABLE"] = "1"
    fs_st = {}
    assert classify(fs_st, "rg foo src/", "x" * 2500) is None
    fs_m2 = classify(fs_st, "fd .py src/", "x" * 2500)
    assert fs_m2 and "fastsh run_batch" in fs_m2, fs_m2
    assert classify(fs_st, "Get-ChildItem src/ | Select-Object -First 5", "x" * 2500) is None
    assert classify(fs_st, "git commit -m ok", "ok") is None
    os.environ.pop("FASTSH_AVAILABLE", None)
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif "--pre" in sys.argv:
        try:
            pre()
        except Exception:
            pass
    elif "--summary" in sys.argv:
        print(json.dumps(load(sys.argv[-1]), indent=1))
    else:
        try:
            main()
        except Exception:
            pass
