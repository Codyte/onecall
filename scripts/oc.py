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
#   L42      74B  RESERVE
#   L45     367B  waterfill
#   L55     469B  allocate
#   L68     112B  clip
#   L72     759B  fit
#   L95     1.6K  assemble
#   L123    440B  parse
#   L139    508B  shell_argv
#   L148    458B  run
#   L159    352B  spiller
#   L172    436B  default_budget
#   L183    2.7K  selftest
#   L223    1.1K  main
# ======================= END NAV INDEX =======================

import argparse, os, shutil, subprocess, sys, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import navbridge
except Exception:
    navbridge = None

RESERVE = 256  # bytes kept per piece for its label line and cut marker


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


def fit(lines, a):
    """(head, tail, omitted) whose UTF-8 size (newline included) is <= a bytes."""
    size = lambda l: len(l.encode()) + 1
    if sum(map(size, lines)) <= a:
        return lines, [], 0
    tail, t = [], 0
    if a >= 400:
        for l in reversed(lines[-3:]):
            if t + size(l) > a // 5:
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


def assemble(results, budget, width, spill, nav_map=True):
    """results: dicts n,label,spec,exit,text[,cmd]. Returns the printed text (UTF-8 bytes <= budget when feasible)."""
    pre = [[clip(l, width) for l in r["text"].splitlines()] for r in results]
    needs = [sum(len(l.encode()) + 1 for l in ls) for ls in pre]
    shares = allocate(needs, [r["spec"] for r in results], max(0, budget - RESERVE * len(results)))
    out = []
    for r, ls, need, a in zip(results, pre, needs, shares):
        raw = len(r["text"].encode())
        head, tail, omitted = fit(ls, a)
        omap_lines = []
        if omitted and nav_map and navbridge is not None and a >= 600:
            hint = navbridge.guess_path_from_cmd(r.get("cmd") or r["label"])
            omap = navbridge.outline_text(r["text"], path_hint=hint, max_bytes=min(900, a // 3), max_entries=20)
            if omap:
                omap_bytes = len(omap.encode("utf-8")) + 1
                if omap_bytes < a - 120:
                    omap_lines = omap.splitlines()
                    head, tail, omitted = fit(ls, a - omap_bytes)
        body = omap_lines + head + ([f"…[{omitted} lines cut]"] if omitted else []) + tail
        cut = omitted or any(len(l) > width for l in r["text"].splitlines())
        shown = sum(len(l.encode()) + 1 for l in omap_lines + head + tail)
        lab = r["label"][:40]
        path = spill(r["n"], r["text"]) if cut else None
        out.append(f"=== {r['n']} {lab} · exit {r['exit']} · {shown}/{raw} B" + (f" · full: {path}" if path else "") + " ===")
        out += body
    return "\n".join(out) + "\n"


def parse(text):
    ps = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        spec = line.startswith("?")
        if spec:
            line = line[1:].strip()
        label, sep, cmd = line.partition(" :: ")
        if not sep:
            label, cmd = line[:30], line
        ps.append((len(ps) + 1, label.strip(), cmd.strip(), spec))
    return ps


def shell_argv(shell, cmd):
    if shell == "pwsh":
        return [shutil.which("pwsh") or "powershell", "-NoProfile", "-NonInteractive", "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + cmd]
    git = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Git", "bin", "bash.exe")
    # ponytail: System32 bash.exe is WSL, so prefer Git Bash by path; no other bash search
    return [git if os.path.exists(git) else shutil.which("bash") or "bash", "-c", cmd]


def run(cmd, shell, timeout):
    try:
        p = subprocess.run(shell_argv(shell, cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL, timeout=timeout)
        return p.returncode, p.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as e:
        return f"timeout{timeout}s", (e.stdout or b"").decode("utf-8", "replace")
    except OSError as e:
        return "spawn", str(e)


def spiller():
    d = os.path.join(tempfile.gettempdir(), "oc")
    os.makedirs(d, exist_ok=True)
    stamp = time.strftime("%H%M%S") + f"-{os.getpid()}"

    def spill(n, text):
        p = os.path.join(d, f"{stamp}-{n}.txt")
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return p
    return spill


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
          dict(n=2, label="big", spec=False, exit=0, text="\n".join("é" * 200 for _ in range(500))),
          dict(n=3, label="maybe", spec=True, exit=1, text="\n".join("y" * 100 for _ in range(500))),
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
    print("oc selftest ok")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-f", "--file")
    ap.add_argument("--budget", type=int, default=default_budget())
    ap.add_argument("--width", type=int, default=240)
    ap.add_argument("--shell", choices=("bash", "pwsh"), default="bash")
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--no-map", action="store_true", help="disable inline navindex map on cut pieces")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    text = open(a.file, encoding="utf-8").read() if a.file else sys.stdin.buffer.read().decode("utf-8", "replace")
    results = []
    for n, label, cmd, spec in parse(text):
        code, out = run(cmd, a.shell, a.timeout)
        results.append(dict(n=n, label=label, cmd=cmd, spec=spec, exit=code, text=out))
    sys.stdout.buffer.write(assemble(results, a.budget, a.width, spiller(), nav_map=not a.no_map).encode("utf-8"))


if __name__ == "__main__":
    main()
