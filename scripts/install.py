#!/usr/bin/env python3
"""Configure onecall across all detected agent hosts on this machine, idempotently.

Usage: python install.py [--check] [--doctor] [--no-twin] [--no-fastsh]
                         [--host all|claude|antigravity|codex] [--settings PATH]

Supported hosts (auto-detected when --host all, the default):
  - Claude Code (~/.claude): registers PostToolUse (Bash|PowerShell|Read) in settings.json and ensures
    the ~/.claude/skills/onecall link/junction.
  - Antigravity (~/.gemini/config or ~/.gemini/antigravity): registers PostInvocation in
    ~/.gemini/config/hooks.json under the "onecall" hook key and syncs ~/.gemini/config/rules/onecall.md.
  - Codex (~/.codex): ensures the ~/.codex/skills/onecall link/junction.
  - Windows fastsh MCP (unless --no-fastsh): ensures %LOCALAPPDATA%\\fastsh\\fastsh.exe (SHA-256 verified)
    and registers MCP-only (no --with-rules, no PreToolUse hooks) so fastsh accelerates read-only POSIX
    batches without blocking PowerShell/CLI workflows.

Writes this checkout's absolute hook path, so each machine registers a command valid for its own
home dir; rerunning after the skill folder moved repairs the stored path. `--check` only reports
(exit 1 when missing or stale). Unreadable JSON or an unexpected shape leaves the file untouched.
"""
# ====================== BEGIN NAV INDEX ======================
# NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex)
#   L54      33B  MATCHER
#   L55      59B  SKILL_DIR
#   L56      43B  HOOK
#   L57      40B  COMMAND
#   L58      57B  NAVINDEX_REPO
#   L59      34B  FASTSH_REPO
#   L60      76B  FASTSH_API
#   L62      56B  HYBRID_RULE_MARKER
#   L63     685B  HYBRID_RULE_BLOCK
#   L74     102B  ours
#   L78     704B  wire
#   L91     374B  wire_antigravity
#   L102    994B  ensure_skill_link
#   L130    1.0K  ensure_navindex_twin
#   L154    2.5K  render_antigravity_rule
#   L183    1.1K  ensure_antigravity_rule
#   L205    237B  _fastsh_asset_name
#   L210    595B  _verify_sha256
#   L227    512B  _fastsh_exe
#   L240    783B  _fastsh_mcp_wired
#   L262    1.6K  _download_fastsh_release
#   L290    1.3K  ensure_fastsh_mcp
#   L318    507B  _apply_json
#   L334    1.4K  init_hosts
#   L363    711B  doctor
#   L382    2.3K  main
#   L432    2.9K  selftest
# ======================= END NAV INDEX =======================

import hashlib, json, os, pathlib, platform, shutil, subprocess, sys, tempfile, urllib.request

MATCHER = "Bash|PowerShell|Read"
SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
HOOK = SKILL_DIR / "hooks" / "posttool.py"
COMMAND = f'python "{HOOK.as_posix()}"'
NAVINDEX_REPO = "https://github.com/Codyte/navindex.git"
FASTSH_REPO = "QwinkleTee/fastsh"
FASTSH_API = f"https://api.github.com/repos/{FASTSH_REPO}/releases/latest"

HYBRID_RULE_MARKER = "Hybrid routing with `fastsh` MCP"
HYBRID_RULE_BLOCK = (
    "- **Hybrid routing with `fastsh` MCP (when `fastsh` tools are loaded):**\n"
    "  - **Use `fastsh` (`run_batch` / `run` / `session`)** for parallel read-only POSIX discovery "
    "(`rg`, `fd`, `outline`, `slice`, `jq`, `awk`, `sed`, `diff`, `wc`), distilled web reads "
    "(`fetch <url>` < 8.8 KB), and persistent dev servers (`session`).\n"
    "  - **Use `run_command` (`pwsh` / `oc.py`)** for PowerShell cmdlets/loops (`if`/`for`/`foreach`), "
    "`.ps1` scripts, native Windows CLIs, and builds/tests. Never pass PowerShell syntax to `fastsh` "
    "(subset POSIX parser); if `fastsh` returns `shell parse error`, fall back to `run_command`.\n"
)


def ours(h):
    return "onecall" in h.get("command", "") and "posttool.py" in h.get("command", "")


def wire(data):
    """Bring Claude Code settings.json data to the wanted state in place; return ok|repaired|added."""
    groups = data.setdefault("hooks", {}).setdefault("PostToolUse", [])
    found = [(g, h) for g in groups for h in g.get("hooks", []) if ours(h)]
    if len(found) == 1 and found[0][1].get("command") == COMMAND and found[0][0].get("matcher") == MATCHER:
        return "ok"
    for g, h in found:  # stale path, wrong matcher or duplicates: drop and re-add once
        g["hooks"].remove(h)
    groups[:] = [g for g in groups if g.get("hooks")]
    groups.append({"matcher": MATCHER, "hooks": [{"type": "command", "command": COMMAND}]})
    return "repaired" if found else "added"


def wire_antigravity(data):
    """Bring Antigravity hooks.json data to the wanted state in place; return ok|repaired|added."""
    wanted = {"PostInvocation": [{"type": "command", "command": COMMAND}]}
    cur = data.get("onecall")
    if cur == wanted:
        return "ok"
    had = cur is not None
    data["onecall"] = wanted
    return "repaired" if had else "added"


def ensure_skill_link(skills_dir, check=False, name="onecall", source_dir=None):
    """Ensure <skills_dir>/<name> points to source_dir (junction on Windows, symlink elsewhere)."""
    src = pathlib.Path(source_dir) if source_dir else SKILL_DIR
    target = skills_dir / name
    if target.exists():
        try:
            if target.resolve() == src.resolve():
                return "ok"
        except OSError:
            pass
        return "present"
    if check:
        return "missing"
    skills_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        r = subprocess.run(
            ["pwsh", "-NoProfile", "-Command",
             f'New-Item -ItemType Junction -Path "{target}" -Target "{src}" | Out-Null'],
            capture_output=True, text=True
        )
        return "linked" if r.returncode == 0 else "link-failed"
    try:
        os.symlink(src, target, target_is_directory=True)
        return "linked"
    except OSError:
        return "link-failed"


def ensure_navindex_twin(home=None, check=False):
    """Ensure twin skill `navindex` exists under ~/.agents/skills/navindex (or sibling dir).
    Returns (status, path): ok | cloned | missing | clone-failed."""
    h = pathlib.Path(home) if home else pathlib.Path.home()
    sibling = SKILL_DIR.parent / "navindex"
    default_dst = h / ".agents" / "skills" / "navindex"
    for cand in (sibling, default_dst, h / ".claude" / "skills" / "navindex"):
        if (cand / "scripts" / "navindex.py").is_file():
            return "ok", cand
    if check:
        return "missing", default_dst
    default_dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        r = subprocess.run(
            ["git", "clone", "--depth", "1", NAVINDEX_REPO, str(default_dst)],
            capture_output=True, text=True, timeout=60
        )
        if r.returncode == 0 and (default_dst / "scripts" / "navindex.py").is_file():
            return "cloned", default_dst
    except Exception:
        pass
    return "clone-failed", default_dst


def render_antigravity_rule(skill_dir=None, include_fastsh=True):
    """Render the canonical Antigravity always_on rule for onecall."""
    skill_md = str((pathlib.Path(skill_dir) if skill_dir else SKILL_DIR) / "SKILL.md")
    lines = [
        "---",
        "trigger: always_on",
        'description: "Mandatory default use of /onecall for every agent and subagent in Antigravity: one bounded shell call per dependency layer, calibrated to the 10 KiB run_command cap and 45 KiB read_file cap."',
        "---",
        "",
        "# Mandatory Default: `/onecall` (All Agents & Subagents)",
        "",
        f"- **Mandatory by default, without fail:** Every agent and every spawned subagent/worker MUST follow the `onecall` skill (`{skill_md}`) on every multi-piece discovery, inspection, git, grep, or status task — never run one shell command per question.",
        "- **One bounded command per dependency layer:** Combine all independent checks and reads in a single command chained with `;` (labelled `=== N ===`) or via `oc.py` so the full layer returns in one round-trip.",
        "- **Never use `&&` between independent pieces:** One failing piece must never cancel the remaining pieces.",
        "- **Calibrated to Antigravity's measured caps:**",
        "  - `run_command` hard ceiling: **10 240 UTF-8 bytes (10 KiB)** including the ~123-byte tool header (**~10 117 B net stdout**). `oc.py` auto-detects Antigravity (`ANTIGRAVITY_*`) and defaults to `--budget 9000`.",
        "  - `read_file` ceiling: **46 080 bytes (45 KiB) / 800 lines** (4.5× larger than `run_command`).",
        "  - **Sizing recipe:** Layer ≤ 9.5 KB → 1 `run_command` (or `oc.py`); 10–40 KB independent → 2–4 parallel `run_command` calls; continuous > 10 KB → redirect to file + `read_file`.",
        "- **Do NOT re-read `onecall/SKILL.md` just to follow `/onecall`:** this rule is already loaded.",
        "- **Zero shell overflows:** Bound large pieces via `oc.py` or `Select-Object -First/-Last N`. Never conclude \"not found\" or \"passed\" from truncated output.",
        "- **`read_file` + `navindex` hygiene:** Read `__navi__.md` or `NAV INDEX` (lines 1–40) first, or read 400–800 lines in one call; batch independent `read_file` calls in parallel.",
        "- **Zero wasted round-trips:** Never call `update_steps`/`update_focus` alone once context > 50k; never use `sleep` or polling loops on background tasks.",
    ]
    body = "\n".join(lines) + "\n"
    if include_fastsh:
        body += HYBRID_RULE_BLOCK
    return body


def ensure_antigravity_rule(home=None, check=False, include_fastsh=True, skill_dir=None):
    """Ensure ~/.gemini/config/rules/onecall.md exists (and has fastsh hybrid routing when enabled).
    Returns (status, path): ok | added | updated | missing | stale."""
    h = pathlib.Path(home) if home else pathlib.Path.home()
    rule_path = h / ".gemini" / "config" / "rules" / "onecall.md"
    if rule_path.exists():
        txt = rule_path.read_text(encoding="utf-8", errors="replace")
        has_hybrid = HYBRID_RULE_MARKER in txt
        if not include_fastsh or has_hybrid:
            return "ok", rule_path
        if check:
            return "stale", rule_path
        sep = "" if txt.endswith("\n") else "\n"
        rule_path.write_text(txt + sep + HYBRID_RULE_BLOCK, encoding="utf-8")
        return "updated", rule_path
    if check:
        return "missing", rule_path
    rule_path.parent.mkdir(parents=True, exist_ok=True)
    rule_path.write_text(render_antigravity_rule(skill_dir=skill_dir, include_fastsh=include_fastsh), encoding="utf-8")
    return "added", rule_path


def _fastsh_asset_name(arch=None):
    a = (arch or os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine() or "").upper()
    return "fastsh-windows-arm64.exe" if "ARM64" in a or "AARCH64" in a else "fastsh-windows-x86_64.exe"


def _verify_sha256(file_path, sums_text, asset_name):
    """Verify file_path SHA-256 against a SHA256SUMS.txt payload for asset_name."""
    expected = None
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == asset_name:
            expected = parts[0].lower()
            break
    if not expected:
        return False
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower() == expected


def _fastsh_exe(home=None):
    h = pathlib.Path(home) if home else pathlib.Path.home()
    local_app = pathlib.Path(os.environ["LOCALAPPDATA"]) if (home is None and "LOCALAPPDATA" in os.environ) else (h / "AppData" / "Local")
    default_exe = local_app / "fastsh" / "fastsh.exe"
    if default_exe.is_file():
        return default_exe, default_exe
    if home is None:
        found = shutil.which("fastsh")
        if found:
            return pathlib.Path(found), default_exe
    return None, default_exe


def _fastsh_mcp_wired(home=None):
    """Return True if fastsh is registered in at least one detected MCP config (Antigravity or Claude)."""
    h = pathlib.Path(home) if home else pathlib.Path.home()
    candidates = [
        h / ".gemini" / "config" / "mcp_config.json",
        h / ".gemini" / "antigravity" / "mcp_config.json",
        h / ".claude.json",
    ]
    checked = 0
    for p in candidates:
        if not p.is_file():
            continue
        checked += 1
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("mcpServers"), dict) and "fastsh" in data["mcpServers"]:
                return True
        except Exception:
            pass
    return False if checked else False


def _download_fastsh_release(tmp_dir, asset_name):
    """Download asset_name + SHA256SUMS.txt into tmp_dir via gh CLI or GitHub API. Return (exe_path, sums_text) or (None, None)."""
    tmp = pathlib.Path(tmp_dir)
    if shutil.which("gh"):
        r = subprocess.run(
            ["gh", "release", "download", "--repo", FASTSH_REPO, "-p", asset_name, "-p", "SHA256SUMS.txt", "-D", str(tmp), "--clobber"],
            capture_output=True, text=True, timeout=120
        )
        exe_p, sums_p = tmp / asset_name, tmp / "SHA256SUMS.txt"
        if r.returncode == 0 and exe_p.is_file() and sums_p.is_file():
            return exe_p, sums_p.read_text(encoding="utf-8", errors="replace")
    try:
        req = urllib.request.Request(FASTSH_API, headers={"Accept": "application/vnd.github+json", "User-Agent": "onecall-installer"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            rel = json.loads(resp.read().decode("utf-8"))
        urls = {a.get("name"): a.get("browser_download_url") for a in rel.get("assets", []) if isinstance(a, dict)}
        if asset_name not in urls or "SHA256SUMS.txt" not in urls:
            return None, None
        exe_p, sums_p = tmp / asset_name, tmp / "SHA256SUMS.txt"
        for name, dst in ((asset_name, exe_p), ("SHA256SUMS.txt", sums_p)):
            req_d = urllib.request.Request(urls[name], headers={"User-Agent": "onecall-installer"})
            with urllib.request.urlopen(req_d, timeout=120) as resp, open(dst, "wb") as out:
                shutil.copyfileobj(resp, out)
        return exe_p, sums_p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None, None


def ensure_fastsh_mcp(home=None, check=False):
    """Windows-only: ensure fastsh.exe is installed (SHA-256 verified) and wired MCP-only (no --with-rules, no hooks).
    Returns (status, detail)."""
    if os.name != "nt":
        return "skipped", "windows-only"
    exe, default_exe = _fastsh_exe(home=home)
    wired = _fastsh_mcp_wired(home=home)
    if exe and wired:
        return "ok", str(exe)
    if check:
        return ("unwired", str(exe)) if exe else ("missing", str(default_exe))
    if exe:
        r = subprocess.run([str(exe), "install"], capture_output=True, text=True, timeout=60)
        return ("wired", str(exe)) if r.returncode == 0 else ("install-failed", str(exe))
    asset = _fastsh_asset_name()
    with tempfile.TemporaryDirectory(prefix="onecall-fastsh-") as td:
        dl_exe, sums_txt = _download_fastsh_release(td, asset)
        if not dl_exe or not sums_txt:
            return "download-failed", asset
        if not _verify_sha256(dl_exe, sums_txt, asset):
            return "sha256-failed", asset
        # Strictly MCP-only: NEVER pass --with-rules so onecall stays single owner of rules & hooks
        r = subprocess.run([str(dl_exe), "install"], capture_output=True, text=True, timeout=60)
        if r.returncode == 0 and default_exe.is_file():
            return "installed", str(default_exe)
        return "install-failed", asset


def _apply_json(path, wirer, check=False):
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        state = wirer(data)
    except Exception:
        return "error"
    if check:
        return state
    if state != "ok":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return state


def init_hosts(host="all", check=False, claude_settings=None, home=None):
    home = pathlib.Path(home) if home else pathlib.Path.home()
    want = {"claude", "antigravity", "codex"} if host == "all" else {host}
    results = []
    # Claude Code
    if "claude" in want:
        c_dir = home / ".claude"
        c_path = pathlib.Path(claude_settings) if claude_settings else c_dir / "settings.json"
        if claude_settings or host == "claude" or c_dir.exists():
            st = _apply_json(c_path, wire, check=check)
            lnk = ensure_skill_link(c_dir / "skills", check=check) if not claude_settings else "skipped"
            results.append(("claude", st, str(c_path), lnk))
    # Antigravity
    if "antigravity" in want:
        g_cfg = home / ".gemini" / "config"
        g_agy = home / ".gemini" / "antigravity"
        if host == "antigravity" or g_cfg.exists() or g_agy.exists():
            h_path = g_cfg / "hooks.json"
            st = _apply_json(h_path, wire_antigravity, check=check)
            results.append(("antigravity", st, str(h_path), "native(.agents/skills)"))
    # Codex
    if "codex" in want:
        x_dir = home / ".codex"
        if host == "codex" or x_dir.exists():
            lnk = ensure_skill_link(x_dir / "skills", check=check)
            results.append(("codex", "ok" if lnk in ("ok", "present", "linked") else lnk, str(x_dir / "skills"), lnk))
    return results


def doctor():
    """Run --check across detected hosts plus all 4 onecall selftests."""
    rc = main(["--check"])
    tests = [
        SKILL_DIR / "scripts" / "navbridge.py",
        SKILL_DIR / "scripts" / "oc.py",
        SKILL_DIR / "hooks" / "posttool.py",
        SKILL_DIR / "scripts" / "install.py",
    ]
    for t in tests:
        r = subprocess.run([sys.executable, str(t), "--selftest"], capture_output=True, text=True)
        out = (r.stdout or r.stderr or "").strip().splitlines()
        msg = out[-1] if out else f"exit {r.returncode}"
        print(f"onecall [test:{t.name}]: {'ok' if r.returncode == 0 else 'FAIL'} ({msg})")
        if r.returncode != 0:
            rc = 1
    return rc


def main(args):
    if "--doctor" in args:
        return doctor()
    check = "--check" in args
    no_twin = "--no-twin" in args
    no_fastsh = "--no-fastsh" in args
    host = args[args.index("--host") + 1] if "--host" in args else "all"
    settings = args[args.index("--settings") + 1] if "--settings" in args else None
    if settings and "--host" not in args:
        host = "claude"
    results = init_hosts(host=host, check=check, claude_settings=settings)
    if not results:
        print("onecall init: no supported agent hosts detected")
        return 0
    bad = False
    for name, st, path, lnk in results:
        if st == "error":
            print(f"onecall [{name}]: unreadable JSON left untouched ({path}); add manually: {COMMAND}")
            bad = True
        elif check:
            ok = st == "ok" and lnk not in ("missing", "link-failed")
            print(f"onecall [{name}]: {'ok' if ok else 'missing or stale'} (hook={st}, skill={lnk}, {path})")
            if not ok:
                bad = True
        else:
            print(f"onecall [{name}]: hook={st}, skill={lnk} ({path})")
        if name == "antigravity" and not settings:
            rst, rpath = ensure_antigravity_rule(check=check, include_fastsh=not no_fastsh)
            print(f"onecall [rule:antigravity]: {rst} ({rpath})")
            if check and rst != "ok":
                bad = True
    if not no_twin and not settings:
        tst, tpath = ensure_navindex_twin(check=check)
        if tst in ("ok", "cloned"):
            h = pathlib.Path.home()
            for host_dir in (h / ".claude" / "skills", h / ".codex" / "skills"):
                if host_dir.parent.exists():
                    ensure_skill_link(host_dir, check=check, name="navindex", source_dir=tpath)
            print(f"onecall [twin:navindex]: {tst} ({tpath})")
        else:
            print(f"onecall [twin:navindex]: {tst} — install manually: git clone {NAVINDEX_REPO} \"{tpath}\"")
    if not no_fastsh and not settings:
        fst, fdetail = ensure_fastsh_mcp(check=check)
        if fst in ("ok", "installed", "wired", "skipped"):
            print(f"onecall [fastsh:mcp]: {fst} ({fdetail})")
        else:
            print(f"onecall [fastsh:mcp]: {fst} ({fdetail}) — optional; run without --check or install from https://github.com/{FASTSH_REPO}/releases")
    return 1 if bad else 0


def selftest():
    d = {}
    assert wire(d) == "added" and wire(d) == "ok"
    d["hooks"]["PostToolUse"][0]["hooks"][0]["command"] = 'python "/old/onecall/hooks/posttool.py"'
    d["hooks"]["PostToolUse"].insert(0, {"matcher": "Edit", "hooks": [{"type": "command", "command": "x"}]})
    assert wire(d) == "repaired" and wire(d) == "ok"
    assert [g["matcher"] for g in d["hooks"]["PostToolUse"]] == ["Edit", MATCHER]
    # Antigravity hooks.json wiring preserves unrelated hooks and repairs stale paths
    ag = {"handoff": {"SessionStart": [{"type": "command", "command": "python h.py"}]}}
    assert wire_antigravity(ag) == "added" and wire_antigravity(ag) == "ok"
    assert "handoff" in ag and ag["onecall"]["PostInvocation"][0]["command"] == COMMAND
    ag["onecall"]["PostInvocation"][0]["command"] = 'python "/old/posttool.py"'
    assert wire_antigravity(ag) == "repaired" and wire_antigravity(ag) == "ok"
    assert MATCHER == "Bash|PowerShell|Read"
    # fastsh helpers & Antigravity hybrid rule sync (offline, temp dir)
    assert _fastsh_asset_name("AMD64") == "fastsh-windows-x86_64.exe"
    assert _fastsh_asset_name("ARM64") == "fastsh-windows-arm64.exe"
    with tempfile.TemporaryDirectory(prefix="onecall-selftest-") as td:
        tmp = pathlib.Path(td)
        sample = tmp / "fastsh-windows-x86_64.exe"
        sample.write_bytes(b"hello-fastsh")
        digest = hashlib.sha256(b"hello-fastsh").hexdigest()
        sums = f"{digest}  fastsh-windows-x86_64.exe\n"
        assert _verify_sha256(sample, sums, "fastsh-windows-x86_64.exe")
        assert not _verify_sha256(sample, "0" * 64 + "  fastsh-windows-x86_64.exe\n", "fastsh-windows-x86_64.exe")
        # Rule sync: missing -> added -> ok; legacy without hybrid -> stale -> updated -> ok
        assert ensure_antigravity_rule(home=tmp, check=True)[0] == "missing"
        assert ensure_antigravity_rule(home=tmp, check=False)[0] == "added"
        assert ensure_antigravity_rule(home=tmp, check=True)[0] == "ok"
        rule_p = tmp / ".gemini" / "config" / "rules" / "onecall.md"
        rule_p.write_text("# Mandatory Default: `/onecall`\n- custom line\n", encoding="utf-8")
        assert ensure_antigravity_rule(home=tmp, check=True, include_fastsh=True)[0] == "stale"
        assert ensure_antigravity_rule(home=tmp, check=False, include_fastsh=True)[0] == "updated"
        assert "custom line" in rule_p.read_text(encoding="utf-8")
        assert ensure_antigravity_rule(home=tmp, check=True, include_fastsh=True)[0] == "ok"
        # MCP wiring detector
        assert not _fastsh_mcp_wired(home=tmp)
        mc = tmp / ".gemini" / "config" / "mcp_config.json"
        mc.parent.mkdir(parents=True, exist_ok=True)
        mc.write_text(json.dumps({"mcpServers": {"fastsh": {"command": "fastsh.exe"}}}), encoding="utf-8")
        assert _fastsh_mcp_wired(home=tmp)
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        sys.exit(main(sys.argv[1:]))
