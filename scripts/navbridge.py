#!/usr/bin/env python3
"""navbridge.py — twin-skill bridge from onecall to navindex (in-memory outline, zero disk mutation).

Locates the sibling/installed `navindex` skill (`scripts/navindex.py`) and calls its pure
in-memory `outline()` to generate compact line maps (<= 900 B) for:
  - cut/spilled pieces in `oc.py` (exact line numbers inside `<tmp>/oc/*.txt`),
  - overflowed shell results in `hooks/posttool.py`,
  - large unindexed `read_file` targets (> 400 lines without a NAV INDEX header).

If `navindex` is not installed yet, falls back to a minimal built-in outline (diff/grep/headings)
and exposes `MISSING_HINT` so the agent knows how to install the twin skill from git.
"""
# ====================== BEGIN NAV INDEX ======================
# NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex)
#   L41      57B  NAVINDEX_REPO
#   L42     105B  MISSING_HINT
#   L43      73B  MAX_SCAN_BYTES
#   L45      77B  _MOD_CACHE
#   L46      18B  _NAV_PATH
#   L48     130B  _EXT_RE
#   L49      51B  _DIFF_RE
#   L50      68B  _GREP_RE
#   L51      64B  _HEAD_RE
#   L52     115B  _READER_CMDS
#   L55     749B  find_navindex_script
#   L72     664B  load_navindex
#   L92      65B  navindex_present
#   L96     294B  has_nav_header
#   L106    326B  _is_reader_segment
#   L117    783B  guess_path_from_cmd
#   L139    1.4K  _fallback_outline
#   L184    658B  outline_text
#   L201    1.1K  outline_file
#   L229    577B  slice_file
#   L246    2.3K  selftest
# ======================= END NAV INDEX =======================


import importlib.util, os, pathlib, re, sys

NAVINDEX_REPO = "https://github.com/Codyte/navindex.git"
MISSING_HINT = f"navindex twin missing — install: git clone {NAVINDEX_REPO} ~/.agents/skills/navindex"
MAX_SCAN_BYTES = 2 * 1024 * 1024  # 2 MB cap keeps hook latency < 50 ms

_MOD_CACHE = False  # False = uninitialized, None = missing, module = loaded
_NAV_PATH = None

_EXT_RE = re.compile(r"""(?:^|[\s'"(=:])([^\s'"`|;&><]+\.(?:py|js|mjs|cjs|jsx|ts|tsx|go|ps1|psm1|cs|md|json|txt|log))\b""", re.I)
_DIFF_RE = re.compile(r"^diff --git a/.+ b/(.+)$")
_GREP_RE = re.compile(r"^((?:[A-Za-z]:)?[^\s:][^:]{0,160}):(\d+):")
_HEAD_RE = re.compile(r"^(?:===+\s*.+?\s*===+|#{1,2}\s+\S.+)$")
_READER_CMDS = {"cat", "get-content", "gc", "type", "sed", "head", "tail", "select-string", "sls", "rg", "grep"}


def find_navindex_script(home=None):
    """Locate navindex/scripts/navindex.py across sibling and standard skill roots."""
    here = pathlib.Path(__file__).resolve().parent.parent.parent  # parent of onecall/
    h = pathlib.Path(home) if home else pathlib.Path.home()
    candidates = [
        here / "navindex" / "scripts" / "navindex.py",
        h / ".agents" / "skills" / "navindex" / "scripts" / "navindex.py",
        h / ".claude" / "skills" / "navindex" / "scripts" / "navindex.py",
        h / ".gemini" / "config" / "skills" / "navindex" / "scripts" / "navindex.py",
        h / ".codex" / "skills" / "navindex" / "scripts" / "navindex.py",
    ]
    for p in candidates:
        if p.is_file():
            return p
    return None


def load_navindex(force_reload=False):
    """Soft-import navindex.py if installed; returns module or None."""
    global _MOD_CACHE, _NAV_PATH
    if not force_reload and _MOD_CACHE is not False:
        return _MOD_CACHE
    script = find_navindex_script()
    _NAV_PATH = script
    if not script:
        _MOD_CACHE = None
        return None
    try:
        spec = importlib.util.spec_from_file_location("_navindex_twin", str(script))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _MOD_CACHE = mod if hasattr(mod, "outline") else None
    except Exception:
        _MOD_CACHE = None
    return _MOD_CACHE


def navindex_present():
    return load_navindex() is not None


def has_nav_header(text, head_lines=45):
    """True when `text` already carries a BEGIN NAV INDEX block near the top."""
    for i, ln in enumerate(text.splitlines()):
        if i >= head_lines:
            break
        if "BEGIN NAV INDEX" in ln:
            return True
    return False


def _is_reader_segment(seg):
    s = re.sub(r"^(?:\s*\w+=\S+)+\s*", "", seg.strip())
    toks = s.split()
    if not toks:
        return False
    cmd0 = os.path.basename(toks[0].strip("\"'")).lower()
    if cmd0 in _READER_CMDS:
        return True
    return cmd0 == "git" and len(toks) > 1 and toks[1].lower() == "show"


def guess_path_from_cmd(cmd):
    """Extract a target file path only when the command reads/displays a file (not script execution)."""
    if not cmd:
        return ""
    for seg in reversed(re.split(r"[;\n|]+|&&|\|\|", cmd)):
        if not _is_reader_segment(seg):
            continue
        matches = _EXT_RE.findall(seg)
        if not matches:
            continue
        for m in reversed(matches):
            if ":" in m and not re.match(r"^[A-Za-z]:[\\/]", m):
                m = m.split(":", 1)[1]
            if os.path.basename(m).lower() not in ("oc.py", "navindex.py", "posttool.py"):
                return m
        m = matches[-1]
        if ":" in m and not re.match(r"^[A-Za-z]:[\\/]", m):
            m = m.split(":", 1)[1]
        return m
    return ""


def _fallback_outline(text, max_entries=20, max_bytes=900):
    """Minimal built-in outline when navindex twin is not installed."""
    lines = text.splitlines()
    if len(lines) < 10:
        return ""
    entries = []
    for i, ln in enumerate(lines, 1):
        m = _DIFF_RE.match(ln)
        if m:
            entries.append((f"L{i}", m.group(1)))
        elif _HEAD_RE.match(ln):
            entries.append((f"L{i}", ln.strip()[:72]))
    if len(entries) < 2:
        groups = []
        for i, ln in enumerate(lines, 1):
            m = _GREP_RE.match(ln)
            if not m:
                continue
            f = m.group(1)
            if groups and groups[-1][0] == f:
                groups[-1][2] = i
                groups[-1][3] += 1
            else:
                groups.append([f, i, i, 1])
        entries = [(f"L{s}-L{e}" if e > s else f"L{s}", f"{c}x {f}") for f, s, e, c in groups]
    if len(entries) < 2:
        return ""
    out = [f"[outline · {len(lines)} lines · {len(entries)} items]"]
    used = len(out[0].encode("utf-8")) + 1
    shown = 0
    for rng, lbl in entries[:max_entries]:
        row = f"  {rng:<9} {lbl[:72]}"
        b = len(row.encode("utf-8")) + 1
        if used + b + 24 > max_bytes:
            break
        out.append(row)
        used += b
        shown += 1
    if shown == 0:
        return ""
    if len(entries) > shown:
        out.append(f"  …[+{len(entries) - shown} more]")
    return "\n".join(out)


def outline_text(text, path_hint="", max_bytes=900, max_entries=20, skip_if_headered=True):
    """Return a compact in-memory line map of `text` (<= max_bytes), or ''."""
    if not text or max_bytes < 140:
        return ""
    if len(text) > MAX_SCAN_BYTES:
        text = text[:MAX_SCAN_BYTES]
    if skip_if_headered and has_nav_header(text):
        return ""
    mod = load_navindex()
    if mod is not None:
        try:
            return mod.outline(text, path_hint=path_hint, max_entries=max_entries, max_bytes=max_bytes)
        except Exception:
            pass
    return _fallback_outline(text, max_entries=max_entries, max_bytes=max_bytes)


def outline_file(path, max_bytes=900, max_entries=20, min_lines=400, skip_if_headered=True):
    """Read up to 2 MB of `path` and return (line_count, outline_str) without modifying disk."""
    if not path or not os.path.isfile(path):
        return 0, ""
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_SCAN_BYTES)
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16", "replace")
            if "\x00" in text[:2048]:
                return 0, ""
        elif raw.startswith(b"\xef\xbb\xbf"):
            if b"\x00" in raw[:4096]:
                return 0, ""
            text = raw.decode("utf-8-sig", "replace")
        else:
            if b"\x00" in raw[:4096]:  # binary file
                return 0, ""
            text = raw.decode("utf-8", "replace")
    except OSError:
        return 0, ""
    n_lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    if n_lines < min_lines:
        return n_lines, ""
    return n_lines, outline_text(text, path_hint=path, max_bytes=max_bytes,
                                 max_entries=max_entries, skip_if_headered=skip_if_headered)


def slice_file(path, sym_names, max_bytes=9000):
    """Extract exact symbol line ranges in-memory via navindex twin (0 subprocess)."""
    if not path or not sym_names:
        return ""
    mod = load_navindex()
    if mod is None or not hasattr(mod, "slice_symbols"):
        return ""
    if isinstance(sym_names, str):
        sym_names = [s.strip() for s in sym_names.split(",") if s.strip()]
    try:
        return mod.slice_symbols(path, sym_names, max_bytes=max_bytes) or ""
    except SystemExit as e:
        return str(e)
    except Exception:
        return ""


def selftest():
    import tempfile as tf
    assert guess_path_from_cmd("cat src/app.py") == "src/app.py"
    assert guess_path_from_cmd("python oc.py -f foo.txt; Get-Content Big.cs") == "Big.cs"
    assert guess_path_from_cmd("python audit.py --json") == ""
    assert guess_path_from_cmd("pwsh test.ps1") == ""
    assert guess_path_from_cmd("node app.js") == ""
    assert guess_path_from_cmd("git show HEAD:src/app.py") == "src/app.py"
    assert guess_path_from_cmd(r"rg foo C:\repo\Big.cs") == r"C:\repo\Big.cs"
    assert has_nav_header("# === BEGIN NAV INDEX ===\n# L10 foo\n")
    assert not has_nav_header("def a():\n    pass\n")
    sample_py = "\n".join(f"def fn_{i}():\n    return {i}\n" for i in range(40))
    m = outline_text(sample_py, path_hint="demo.py", max_bytes=700)
    if navindex_present():
        assert "[navindex map" in m and "fn_0" in m and len(m.encode("utf-8")) <= 700, m
    diff = "diff --git a/a.py b/a.py\n+x\n" + (" context\n" * 6) + "diff --git a/b.py b/b.py\n-y\n" + (" context\n" * 6)
    dm = _fallback_outline(diff, max_bytes=500)
    assert "a.py" in dm and "b.py" in dm, dm
    win_grep = "C:\\repo\\a.py:10:x\nC:\\repo\\a.py:20:y\n" + "\n".join(f"C:\\repo\\b.py:{i}:z" for i in range(1, 12))
    wm = _fallback_outline(win_grep, max_bytes=500)
    assert r"C:\repo\a.py" in wm and r"C:\repo\b.py" in wm, wm
    # UTF-16 LE BOM & UTF-8 BOM handling in outline_file
    for enc, suf in (("utf-16", ".py"), ("utf-8-sig", ".py")):
        with tf.NamedTemporaryFile("wb", suffix=suf, delete=False) as fp:
            fp.write(sample_py.encode(enc))
            tp = fp.name
        try:
            nl, om = outline_file(tp, max_bytes=700, min_lines=10)
            assert nl >= 70 and (not navindex_present() or "fn_0" in om), (enc, nl, om)
        finally:
            os.remove(tp)
    if navindex_present():
        with tf.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as sf:
            sf.write("def alpha():\n    return 1\n\ndef beta():\n    return 2\n")
            sp = sf.name
        try:
            sl = slice_file(sp, ["beta"])
            assert "def beta" in sl and "return 2" in sl and "alpha" not in sl, sl
        finally:
            os.remove(sp)
    print(f"navbridge selftest ok (navindex_present={navindex_present()})")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
