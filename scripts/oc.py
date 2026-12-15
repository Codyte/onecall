#!/usr/bin/env python3
"""oc.py - run one onecall layer and fit it under the shell cap automatically.

Pieces come from stdin or -f FILE, one per line: `command`, `label :: command`, a leading `?`
marks a speculative piece (it only gets the budget the required pieces leave). Blank lines and
`# comments` are skipped. Pieces run one after another (never in parallel), stdout+stderr merged.

Output per piece: `=== N label · exit E · shown/total B ===` then the text. The budget (bytes of the
whole printed result, default 25000; auto-detected 9000 under Antigravity where the shell truncates
at 10240 B, or `OC_BUDGET`) is shared by max-min fairness (water-filling): a piece that needs
less than its share gives the rest to bigger ones. A cut piece keeps its head plus a few tail lines and
its full output is spilled to <tmp>/oc/..., path in the label line (Read it with offset/limit).

  python scripts/oc.py [-f FILE] [--budget 25000] [--width 240] [--shell bash|pwsh] [--timeout 60]
  python scripts/oc.py --selftest
"""
# ====================== BEGIN NAV INDEX ======================
# NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex)
#   L56      76B  RESERVE
#   L57      48B  ANSI_RE
#   L58     241B  SENSITIVE_CMD_RE
#   L65      75B  strip_ansi
#   L69      83B  is_sensitive_cmd
#   L73     495B  dedup_lines
#   L90     1.0K  infer_ext
#   L116    214B  _call_spill
#   L122    367B  waterfill
#   L132    469B  allocate
#   L145    112B  clip
#   L149    900B  fit
#   L174    257B  _piece_header
#   L180    529B  _append_shown_range
#   L199    1.1K  _build_piece
#   L218    3.1K  assemble
#   L284   1011B  parse_items
#   L308    101B  parse
#   L312    524B  shell_argv
#   L321    137B  _resolve_path
#   L326    145B  _split_directive
#   L333    1.6K  run
#   L366    839B  spiller
#   L394    427B  default_shell
#   L403    436B  default_budget
#   L414    6.6K  selftest
#   L510    1.7K  main
# ======================= END NAV INDEX =======================

import argparse, json, os, re, shlex, shutil, subprocess, sys, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import navbridge
except Exception:
    navbridge = None

RESERVE = 256  # legacy constant; assemble() uses dynamic per-piece reserve
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
SENSITIVE_CMD_RE = re.compile(
    r"(?:^|[;\s|&])(?:cat|get-content|gc|type|head|tail|more|less|sed|awk)\s+[^\n]*\.env\b"
    r"|(?:^|[;\s|&])(?:env|printenv|export\s+-p|(?:get-childitem|gci|dir|ls)\s+env:\S*)(?:\s|$|[;|&])",
    re.I,
)


def strip_ansi(text):
    return ANSI_RE.sub("", text) if text else text


def is_sensitive_cmd(cmd):
    return bool(cmd and SENSITIVE_CMD_RE.search(cmd))


def dedup_lines(lines, min_run=5):
    """Collapse >= min_run consecutive identical lines into <line> + …[repeated Nx]."""
    out, i, n = [], 0, len(lines)
    while i < n:
        j = i + 1
        while j < n and lines[j] == lines[i]:
            j += 1
        run_len = j - i
        out.append(lines[i])
        if run_len >= min_run:
            out.append(f"…[repeated {run_len - 1}x]")
        elif run_len > 1:
            out.extend(lines[i + 1:j])
        i = j
    return out


def infer_ext(text, cmd=""):
    """Infer spill file extension (.json, .diff, .py, .log, or .txt) from command/content."""
    if navbridge is not None and cmd:
        hint = navbridge.guess_path_from_cmd(cmd)
        _, ext = os.path.splitext(hint)
        if ext and 1 < len(ext) <= 8 and ext[1:].isalnum():
            return ext.lower()
    if cmd and re.search(r"\bgit\s+diff\b", cmd):
        return ".diff"
    stripped = (text or "").lstrip()
    if stripped.startswith(("{", "[")) and len(stripped) < 2_000_000:
        try:
            json.loads(stripped)
            return ".json"
        except Exception:
            pass
    head = stripped[:2000]
    if stripped.startswith(("diff --git ", "--- a/", "Index: ")) or "\ndiff --git " in head:
        return ".diff"
    if stripped.startswith("#!/usr/bin/env python") or re.search(r"^(?:def |class |import |from \S+ import )", head, re.M):
        return ".py"
    if re.search(r"^(?:\d{4}-\d{2}-\d{2}[T ]|\[(?:INFO|WARN|ERROR|DEBUG)\])", head, re.M):
        return ".log"
    return ".txt"


def _call_spill(spill, n, text, ext):
    if getattr(spill, "accepts_ext", False) or getattr(getattr(spill, "__code__", None), "co_argcount", 2) >= 3:
        return spill(n, text, ext)
    return spill(n, text)


def waterfill(needs, budget):
    """Max-min fair split of budget over needs: nobody gets more than asked; leftover flows up."""
    out, left = [0] * len(needs), budget
    todo = sorted(range(len(needs)), key=lambda i: needs[i])
    for k, i in enumerate(todo):
        a = min(needs[i], left // (len(todo) - k))
        out[i], left = a, left - a
    return out


def allocate(needs, spec, budget):
    """Required pieces water-fill the whole budget; speculative ones fill only what is left."""
    req = [i for i, s in enumerate(spec) if not s]
    opt = [i for i, s in enumerate(spec) if s]
    out = [0] * len(needs)
    for grp, b in ((req, budget), (opt, None)):
        if b is None:
            b = budget - sum(out)
        for i, a in zip(grp, waterfill([needs[i] for i in grp], b)):
            out[i] = a
    return out


def clip(line, width):
    return line if len(line) <= width else line[:width] + f"…[+{len(line) - width}]"


def fit(lines, a, nonzero=False):
    """(head, tail, omitted) whose UTF-8 size (newline included) is <= a bytes."""
    size = lambda l: len(l.encode()) + 1
    if sum(map(size, lines)) <= a:
        return lines, [], 0
    tail, t = [], 0
    max_tail = 15 if nonzero else 3
    max_tail_b = (a * 2) // 5 if nonzero else a // 5
    if (nonzero and a >= 250) or a >= 400:
        for l in reversed(lines[-max_tail:]):
            if t + size(l) > max_tail_b:
                break
            tail.insert(0, l)
            t += size(l)
    head, h = [], 0
    for l in lines[:len(lines) - len(tail)]:
        if h + size(l) > a - t:
            break
        head.append(l)
        h += size(l)
    if not head and a > 1:  # one line wider than the share: cut it by bytes
        head = [lines[0].encode()[:a - 1].decode(errors="ignore")]
    return head, tail, len(lines) - len(head) - len(tail)


def _piece_header(r, shown, raw, path, spill_note=None):
    lab = r["label"][:40]
    extra = f" · full: {path}" if path else (f" · {spill_note}" if spill_note else "")
    return f"=== {r['n']} {lab} · exit {r['exit']} · {shown}/{raw} B{extra} ==="


def _append_shown_range(omap_lines, head_len, tail_len, total_lines):
    if not omap_lines:
        return omap_lines
    parts = []
    if head_len > 0:
        parts.append(f"L1-L{head_len}")
    if tail_len > 0:
        parts.append(f"L{total_lines - tail_len + 1}-L{total_lines}")
    if not parts:
        return omap_lines
    note = f" · shown {', '.join(parts)}"
    out = list(omap_lines)
    if out[0].endswith("]"):
        out[0] = out[0][:-1] + note + "]"
    else:
        out[0] = out[0] + note
    return out


def _build_piece(r, txt, ls, a, width, spill_path, nav_map, spill_note=None):
    raw = len(txt.encode("utf-8"))
    nonzero = r.get("exit") not in (0, None)
    head, tail, omitted = fit(ls, a, nonzero=nonzero)
    omap_lines = []
    if omitted and nav_map and navbridge is not None and a >= 600:
        hint = navbridge.guess_path_from_cmd(r.get("cmd") or r["label"])
        omap = navbridge.outline_text(txt, path_hint=hint, max_bytes=min(900, a // 3), max_entries=20)
        if omap:
            omap_bytes = len(omap.encode("utf-8")) + 1
            if omap_bytes + 32 < a - 120:
                head, tail, omitted = fit(ls, a - omap_bytes - 32, nonzero=nonzero)
                omap_lines = _append_shown_range(omap.splitlines(), len(head), len(tail), len(ls))
    body = omap_lines + head + ([f"…[{omitted} lines cut]"] if omitted else []) + tail
    cut = bool(omitted or any(len(l) > width for l in txt.splitlines()))
    shown = sum(len(l.encode("utf-8")) + 1 for l in omap_lines + head + tail)
    return cut, body, _piece_header(r, shown, raw, spill_path if cut else None, spill_note if cut else None)


def assemble(results, budget, width, spill, nav_map=True, keep_ansi=False, dedup=True):
    """results: dicts n,label,spec,exit,text[,cmd]. Returns printed text strictly <= budget UTF-8 bytes when feasible."""
    texts = [r["text"] if keep_ansi else strip_ansi(r["text"]) for r in results]
    pre = []
    for t in texts:
        lines = t.splitlines()
        if dedup:
            lines = dedup_lines(lines)
        pre.append([clip(l, width) for l in lines])
    needs = [sum(len(l.encode("utf-8")) + 1 for l in ls) for ls in pre]
    spill_overhead = len(tempfile.gettempdir().encode("utf-8")) + 80
    reserves = []
    for r, t, need in zip(results, texts, needs):
        raw = len(t.encode("utf-8"))
        hdr_b = len(_piece_header(r, raw, raw, None).encode("utf-8")) + 1
        reserves.append(hdr_b + (spill_overhead if need > 120 else 32))
    shares = allocate(needs, [r["spec"] for r in results], max(0, budget - sum(reserves)))

    spill_paths = [None] * len(results)
    spill_notes = [None] * len(results)
    built = []
    for i, (r, txt, ls, a) in enumerate(zip(results, texts, pre, shares)):
        cut_hint = any(len(l) > width for l in txt.splitlines()) or sum(len(l.encode("utf-8")) + 1 for l in ls) > a
        if cut_hint:
            if is_sensitive_cmd(r.get("cmd") or ""):
                spill_notes[i] = "spill skipped: sensitive cmd"
            else:
                spill_paths[i] = _call_spill(spill, r["n"], txt, infer_ext(txt, r.get("cmd") or ""))
        built.append(_build_piece(r, txt, ls, a, width, spill_paths[i], nav_map, spill_notes[i]))

    def _render(items):
        lines = []
        for _, body, hdr in items:
            lines.append(hdr)
            lines.extend(body)
        return "\n".join(lines) + "\n"

    rendered = _render(built)
    cur_bytes = len(rendered.encode("utf-8"))
    if cur_bytes > budget:
        # Shrink the largest piece shares by exact excess so output stays <= budget
        eff = list(shares)
        for _ in range(4):
            excess = cur_bytes - budget
            if excess <= 0:
                break
            order = sorted(range(len(results)), key=lambda idx: eff[idx], reverse=True)
            for idx in order:
                if eff[idx] <= 0 or excess <= 0:
                    continue
                cut_by = min(eff[idx], excess + 16)
                eff[idx] -= cut_by
                excess -= cut_by
                if spill_paths[idx] is None and spill_notes[idx] is None and needs[idx] > eff[idx]:
                    if is_sensitive_cmd(results[idx].get("cmd") or ""):
                        spill_notes[idx] = "spill skipped: sensitive cmd"
                    else:
                        spill_paths[idx] = _call_spill(spill, results[idx]["n"], texts[idx],
                                                       infer_ext(texts[idx], results[idx].get("cmd") or ""))
                built[idx] = _build_piece(results[idx], texts[idx], pre[idx], eff[idx], width,
                                          spill_paths[idx], nav_map, spill_notes[idx])
            rendered = _render(built)
            cur_bytes = len(rendered.encode("utf-8"))
    return rendered


def parse_items(text, initial_cwd=None):
    """Parse oc lines including @cwd directives, returning dicts(n, label, cmd, spec, cwd)."""
    items = []
    cur_cwd = os.path.expanduser(initial_cwd) if initial_cwd else None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("@cwd ") or line.lower() == "@cwd":
            raw_d = line[4:].strip().strip("\"'")
            if raw_d:
                cand = os.path.expanduser(raw_d)
                cur_cwd = cand if (os.path.isabs(cand) or not cur_cwd) else os.path.normpath(os.path.join(cur_cwd, cand))
            continue
        spec = line.startswith("?")
        if spec:
            line = line[1:].strip()
        label, sep, cmd = line.partition(" :: ")
        if not sep:
            label, cmd = line[:30], line
        items.append(dict(n=len(items) + 1, label=label.strip(), cmd=cmd.strip(), spec=spec, cwd=cur_cwd))
    return items


def parse(text):
    return [(p["n"], p["label"], p["cmd"], p["spec"]) for p in parse_items(text)]


def shell_argv(shell, cmd):
    if shell == "pwsh":
        return [shutil.which("pwsh") or "powershell", "-NoProfile", "-NonInteractive", "-Command",
                "[Console]::OutputEncoding=$OutputEncoding=[Text.Encoding]::UTF8; " + cmd]
    git = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Git", "bin", "bash.exe")
    # ponytail: System32 bash.exe is WSL, so prefer Git Bash by path; no other bash search
    return [git if os.path.exists(git) else shutil.which("bash") or "bash", "-c", cmd]


def _resolve_path(path, cwd):
    p = os.path.expanduser(path)
    return p if (os.path.isabs(p) or not cwd) else os.path.join(cwd, p)


def _split_directive(cmd):
    try:
        return shlex.split(cmd, posix=(os.name != "nt"))
    except ValueError:
        return cmd.split()


def run(cmd, shell, timeout, cwd=None):
    low = cmd.strip().lower()
    if low.startswith("@nav ") or low == "@nav":
        parts = _split_directive(cmd)
        if len(parts) < 2:
            return 1, "nav: path required\n"
        if navbridge is None:
            return 1, "nav: navbridge unavailable\n"
        target = _resolve_path(parts[1].strip("\"'"), cwd)
        _, omap = navbridge.outline_file(target, min_lines=1, skip_if_headered=False)
        return (0, omap + "\n") if omap else (1, f"nav: no outline for {parts[1]}\n")
    if low.startswith("@slice ") or low == "@slice":
        parts = _split_directive(cmd)
        if len(parts) < 3:
            return 1, "slice: usage @slice <path> <sym1,sym2>\n"
        if navbridge is None:
            return 1, "slice: navbridge unavailable\n"
        target = _resolve_path(parts[1].strip("\"'"), cwd)
        syms = [s.strip() for p in parts[2:] for s in p.split(",") if s.strip()]
        out = navbridge.slice_file(target, syms, max_bytes=9000)
        if out and not out.startswith("navindex: --slice"):
            return 0, out if out.endswith("\n") else out + "\n"
        return 1, (out + "\n") if out else f"slice: no match for {','.join(syms)} in {parts[1]}\n"
    try:
        p = subprocess.run(shell_argv(shell, cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL, timeout=timeout, cwd=cwd or None)
        return p.returncode, p.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as e:
        return f"timeout{timeout}s", (e.stdout or b"").decode("utf-8", "replace")
    except OSError as e:
        return "spawn", str(e)


def spiller(max_age_hours=48):
    d = os.path.join(tempfile.gettempdir(), "oc")
    os.makedirs(d, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    cutoff = time.time() - max_age_hours * 3600
    try:
        for name in os.listdir(d):
            fp = os.path.join(d, name)
            if os.path.isfile(fp) and os.stat(fp).st_mtime < cutoff:
                os.remove(fp)
    except OSError:
        pass
    stamp = time.strftime("%H%M%S") + f"-{os.getpid()}"

    def spill(n, text, ext=".txt"):
        if not ext or not ext.startswith(".") or not ext[1:].isalnum():
            ext = ".txt"
        p = os.path.join(d, f"{stamp}-{n}{ext}")
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return p
    spill.accepts_ext = True
    return spill


def default_shell(env=None, is_windows=None):
    """Default to pwsh on Windows when Antigravity or PowerShell env is active."""
    e = os.environ if env is None else env
    win = (os.name == "nt") if is_windows is None else is_windows
    if win and (e.get("PSModulePath") or any(e.get(k) for k in ("ANTIGRAVITY_AGENT", "ANTIGRAVITY_CONVERSATION_ID", "ANTIGRAVITY_APP_DATA_DIR"))):
        return "pwsh"
    return "bash"


def default_budget(env=None):
    """Auto-select a safe byte budget for the host shell (OC_BUDGET > Antigravity 9000 > default 25000)."""
    e = os.environ if env is None else env
    raw = e.get("OC_BUDGET", "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    if any(e.get(k) for k in ("ANTIGRAVITY_AGENT", "ANTIGRAVITY_CONVERSATION_ID", "ANTIGRAVITY_APP_DATA_DIR")):
        return 9000
    return 25000


def selftest():
    assert default_budget({}) == 25000
    assert default_budget({"ANTIGRAVITY_AGENT": "1"}) == 9000
    assert default_budget({"ANTIGRAVITY_AGENT": "1", "OC_BUDGET": "12000"}) == 12000
    assert waterfill([10, 20, 1000], 100) == [10, 20, 70]            # leftover flows to the big one
    assert waterfill([500, 500], 100) == [50, 50] and waterfill([5, 5], 100) == [5, 5]
    assert sum(waterfill([300, 900, 40, 7000], 1000)) <= 1000
    a = allocate([50, 5000, 5000], [False, False, True], 1000)        # speculative only from leftover
    assert a[0] == 50 and a[1] == 950 and a[2] == 0
    a = allocate([50, 100, 5000], [False, False, True], 1000)
    assert a == [50, 100, 850]
    assert fit(["é" * 100] * 10, 450)[0] == ["é" * 100] * 2          # multibyte counted in bytes (201 each)
    h, t, o = fit([f"line{i:03d}" * 3 for i in range(100)], 1000)
    assert t and o and h[0] == "line000" * 3 and t[-1].startswith("line099")
    h, t, o = fit(["x" * 500], 100)
    assert len(h[0].encode()) < 100 and o == 0
    rs = [dict(n=1, label="small", spec=False, exit=0, text="ok\n"),
          dict(n=2, label="big", spec=False, exit=0, text="\n".join(f"{i:03d}" + "é" * 197 for i in range(500))),
          dict(n=3, label="maybe", spec=True, exit=1, text="\n".join(f"{i:03d}" + "y" * 97 for i in range(500))),
          dict(n=4, label="wide", spec=False, exit=0, text="w" * 1000)]
    for budget in (25000, 3000):
        s = assemble(rs, budget, 240, lambda n, t: f"/tmp/oc-{n}")
        assert len(s.encode()) <= budget, (budget, len(s.encode()))
        assert "=== 1 small · exit 0 · 3/3 B ===\nok\n" in s
    s = assemble(rs, 25000, 240, lambda n, t: f"/tmp/oc-{n}")
    assert "=== 3 maybe · exit 1 · 0/" in s                              # speculative got nothing: required ate it
    assert "full: /tmp/oc-2" in s and "full: /tmp/oc-4" in s and "…[+760]" in s and "lines cut" in s
    assert "full:" not in s.split("=== 2")[0]                          # the small piece is whole, no spill
    assert [p[3] for p in parse("a :: b\n?c\n# x\n\nd")] == [False, True, False]
    assert parse("lab :: ls -l")[0][1:3] == ("lab", "ls -l") and parse("ls")[0][1] == "ls"
    # cut code piece receives an inline navindex map and stays strictly <= budget
    big_py = "\n".join(f"def func_{i}():\n    return '{'x' * 40}'\n" for i in range(250))
    ms = assemble([dict(n=1, label="code", cmd="cat demo.py", spec=False, exit=0, text=big_py)],
                  3000, 240, lambda n, t: "/tmp/oc-py")
    assert len(ms.encode("utf-8")) <= 3000, len(ms.encode("utf-8"))
    if navbridge and navbridge.navindex_present():
        assert "[navindex map" in ms and "func_0" in ms and "full: /tmp/oc-py" in ms, ms[:400]
    # F02/F54/F56/F61/F70/F51 checks
    assert infer_ext('{"a": [1, 2]}', "python audit.py --json") == ".json"
    assert infer_ext("diff --git a/x.py b/x.py\n+1", "git diff") == ".diff"
    assert infer_ext("2026-12-15 INFO started", "") == ".log"
    assert infer_ext("plain text", "cat app.py") == ".py"
    assert default_shell({"PSModulePath": "C:\\PS"}, is_windows=True) == "pwsh"
    assert default_shell({"ANTIGRAVITY_AGENT": "1"}, is_windows=True) == "pwsh"
    assert default_shell({}, is_windows=False) == "bash"
    assert "$OutputEncoding=[Text.Encoding]::UTF8" in shell_argv("pwsh", "echo hi")[4]
    ansi_rs = [dict(n=1, label="color", cmd="ls", spec=False, exit=0, text="\x1b[31mred\x1b[0m\n")]
    assert "\x1b[" not in assemble(ansi_rs, 2000, 240, lambda n, t: "/tmp/a")
    assert "\x1b[31m" in assemble(ansi_rs, 2000, 240, lambda n, t: "/tmp/a", keep_ansi=True)
    # F51 dynamic reserve: 10 tiny pieces fit under 1000 B (flat 256*10 would leave <0) + long spill path stays <= budget
    tiny = [dict(n=i, label=f"t{i}", spec=False, exit=0, text="ok\n") for i in range(1, 11)]
    ts = assemble(tiny, 1000, 240, lambda n, t: "/tmp/t")
    assert len(ts.encode("utf-8")) <= 1000 and ts.count("ok\n") == 10, ts
    long_sp = assemble([dict(n=1, label="big", spec=False, exit=0, text="\n".join(f"z{i}" for i in range(500)))],
                       900, 240, lambda n, t, ext=".txt": ("C:\\very\\long\\spill\\dir\\" * 4) + f"1{ext}")
    assert len(long_sp.encode("utf-8")) <= 900, len(long_sp.encode("utf-8"))
    # F54 spill cleanup (>48h) + F02 spill ext
    sp_dir = os.path.join(tempfile.gettempdir(), "oc")
    os.makedirs(sp_dir, exist_ok=True)
    old_f = os.path.join(sp_dir, "selftest-old-spill.txt")
    with open(old_f, "w", encoding="utf-8") as f:
        f.write("old")
    old_t = time.time() - 49 * 3600
    os.utime(old_f, (old_t, old_t))
    sp_fn = spiller()
    assert not os.path.exists(old_f)
    new_f = sp_fn(99, '{"ok":true}', ".json")
    assert new_f.endswith(".json") and os.path.isfile(new_f)
    os.remove(new_f)
    # Wave 3: F53 nonzero tail, F55 dedup, F92 shown range, F94 spill guard, F05/F57 directives
    err_lines = [f"line_{i:03d}" for i in range(60)] + [f"TRACE_{j}" for j in range(12)]
    _, err_tail, _ = fit(err_lines, 600, nonzero=True)
    assert len(err_tail) >= 10 and err_tail[-1] == "TRACE_11", err_tail
    dl = dedup_lines(["same"] * 7 + ["a", "a", "b"])
    assert dl == ["same", "…[repeated 6x]", "a", "a", "b"], dl
    dup_s = assemble([dict(n=1, label="dup", spec=False, exit=0, text="dup_line\n" * 20)], 2000, 240, lambda n, t: "/tmp/d")
    assert "…[repeated 19x]" in dup_s, dup_s
    nodup_s = assemble([dict(n=1, label="dup", spec=False, exit=0, text="dup_line\n" * 20)], 2000, 240, lambda n, t: "/tmp/d", dedup=False)
    assert "…[repeated" not in nodup_s and nodup_s.count("dup_line") == 20, nodup_s
    if navbridge and navbridge.navindex_present():
        assert "· shown L1-L" in ms, ms[:200]
    sec_s = assemble([dict(n=1, label="env", cmd="cat .env", spec=False, exit=0,
                           text="\n".join(f"SECRET_{i}=1" for i in range(200)))],
                     300, 240, lambda n, t, ext=".txt": "/tmp/should-not-spill")
    assert "spill skipped: sensitive cmd" in sec_s and "/tmp/should-not-spill" not in sec_s, sec_s
    assert is_sensitive_cmd("Get-ChildItem Env:") and not is_sensitive_cmd("cat environment.md")
    pit = parse_items("@cwd C:\\work\nnav :: @nav oc.py\nsl :: @slice oc.py waterfill\n@cwd sub\ncmd :: dir", initial_cwd=".")
    assert len(pit) == 3 and pit[0]["cwd"] == "C:\\work" and pit[2]["cwd"].endswith("sub"), pit
    rc_nav, out_nav = run(f"@nav {os.path.abspath(__file__)}", "pwsh", 10)
    assert rc_nav == 0 and "waterfill" in out_nav, (rc_nav, out_nav)
    if navbridge and navbridge.navindex_present():
        rc_sl, out_sl = run(f"@slice {os.path.abspath(__file__)} waterfill", "pwsh", 10)
        assert rc_sl == 0 and "def waterfill" in out_sl, (rc_sl, out_sl)
    print("oc selftest ok")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-f", "--file")
    ap.add_argument("-c", "--cmd", action="append", default=[], help="inline piece (`cmd` or `label :: cmd`); repeatable")
    ap.add_argument("--cwd", default=None, help="working directory for pieces (overridable via @cwd)")
    ap.add_argument("--budget", type=int, default=default_budget())
    ap.add_argument("--width", type=int, default=240)
    ap.add_argument("--shell", choices=("bash", "pwsh"), default=default_shell())
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--no-map", action="store_true", help="disable inline navindex map on cut pieces")
    ap.add_argument("--keep-ansi", action="store_true", help="preserve ANSI color/CSI escape sequences")
    ap.add_argument("--no-dedup", action="store_true", help="disable collapsing >=5 repeated consecutive lines")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.cmd:
        text = "\n".join(a.cmd)
    elif a.file:
        text = open(a.file, encoding="utf-8").read()
    else:
        text = sys.stdin.buffer.read().decode("utf-8", "replace")
    results = []
    for p in parse_items(text, initial_cwd=a.cwd):
        code, out = run(p["cmd"], a.shell, a.timeout, cwd=p["cwd"])
        results.append(dict(n=p["n"], label=p["label"], cmd=p["cmd"], spec=p["spec"], exit=code, text=out))
    sys.stdout.buffer.write(
        assemble(results, a.budget, a.width, spiller(), nav_map=not a.no_map,
                 keep_ansi=a.keep_ansi, dedup=not a.no_dedup).encode("utf-8")
    )


if __name__ == "__main__":
    main()
