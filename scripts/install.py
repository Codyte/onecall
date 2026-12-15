#!/usr/bin/env python3
"""Configure onecall across all detected agent hosts on this machine, idempotently.

Usage: python install.py [--check] [--doctor] [--host all|claude|antigravity|codex] [--settings PATH]

Supported hosts (auto-detected when --host all, the default):
  - Claude Code (~/.claude): registers PostToolUse (Bash|PowerShell|Read) in settings.json and ensures
    the ~/.claude/skills/onecall link/junction.
  - Antigravity (~/.gemini/config or ~/.gemini/antigravity): registers PostInvocation in
    ~/.gemini/config/hooks.json under the "onecall" hook key.
  - Codex (~/.codex): ensures the ~/.codex/skills/onecall link/junction.

Writes this checkout's absolute hook path, so each machine registers a command valid for its own
home dir; rerunning after the skill folder moved repairs the stored path. `--check` only reports
(exit 1 when missing or stale). Unreadable JSON or an unexpected shape leaves the file untouched.
"""
# ====================== BEGIN NAV INDEX ======================
# NAV INDEX — auto-generated symbol map (refresh via the navindex skill: https://github.com/Codyte/navindex)
#   L38      33B  MATCHER
#   L39      59B  SKILL_DIR
#   L40      43B  HOOK
#   L41      40B  COMMAND
#   L42      59B  NAVINDEX_REPO
#   L45     102B  ours
#   L49     704B  wire
#   L62     374B  wire_antigravity
#   L73     994B  ensure_skill_link
#   L101    1.0K  ensure_navindex_twin
#   L125    507B  _apply_json
#   L141    1.4K  init_hosts
#   L170    711B  doctor
#   L189    1.6K  main
#   L227    1.1K  selftest
# ======================= END NAV INDEX =======================

import json, os, pathlib, subprocess, sys

MATCHER = "Bash|PowerShell|Read"
SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
HOOK = SKILL_DIR / "hooks" / "posttool.py"
COMMAND = f'python "{HOOK.as_posix()}"'
NAVINDEX_REPO = "https://github.com/Codyte/navindex.git"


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
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        sys.exit(main(sys.argv[1:]))
