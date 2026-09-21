# Handoff · onecall · 2026-09-21 (7)

## Goal
Cut the context each turn re-reads. Measure whether disabling the unused claude.ai-synced plugins
lowers the first-request context.

## State
- HEAD: 80b6724 (onecall).
- Live state: `~/.claude/settings.json` `enabledPlugins` now has `false` for
  `pdf-viewer`, `apollo`, `engineering`, `cowork-plugin-management`, `common-room`, `data`
  (all `@knowledge-work-plugins`). Backup: `~/.claude/settings.json.bak-plugins`.
  `~/.claude/plugins/synced/<bucket>/` still holds those 6 plugins (manifest lastUpdated
  2026-09-21 16:36, all `installationPreference: available`), so the claude.ai-side disable did not
  reach the sync.
- Done: baseline measured. First-request ctx: onecall 54 992 / 54 759 (before), 53 650 / 53 752
  (20:36, 20:39, plugins still loaded); tia 61 598 / 62 155.
- Not disableable locally: `anthropic-skills:*` copies (no local plugin; account skills) and the
  Gmail/Drive connectors (claude.ai connectors).

## Decisions (and why)
- Disabled via `enabledPlugins` instead of deleting `synced/` — the sync would recreate the folder;
  a settings flag is reversible.
- Unverified: whether Claude Code honors `enabledPlugins` for synced plugins. Next session decides.

## Next steps (ordered)
1. In this fresh session: check that the six plugins' skills (`apollo:*`, `engineering:*`, `data:*`,
   `pdf-viewer:*`, `common-room:*`, `cowork-plugin-management:*`) are gone from the skill list, then
   compare first-request ctx of the newest onecall transcript with ~53.7k. If they are still
   listed, `enabledPlugins` is ignored for synced plugins; restore nothing, tell the user the only
   path is claude.ai (and possibly a restart after the server-side change).
2. After 2026-09-28: `audit.py --since 2026-09-21` on tia (peak ctx vs p50 186k); A/B
   `scripts/ab/run.sh` with a non-tia task.

## Key files
- `~/.claude/settings.json` `enabledPlugins`
- `~/.claude/plugins/synced/d77571ca-*/manifest.json`

## First call
`echo "=== 1 ==="; grep -o '"[a-z-]*@knowledge-work-plugins": *[a-z]*' ~/.claude/settings.json; echo "=== 2 ==="; python - <<'EOF'
import json, glob, os
for f in sorted(glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl")), key=os.path.getmtime)[-4:]:
    for line in open(f, encoding="utf-8", errors="replace"):
        if '"usage"' not in line: continue
        d = json.loads(line); u = d["message"]["usage"]
        print(d.get("timestamp","")[:16], os.path.basename(os.path.dirname(f))[-24:], u.get("input_tokens",0)+u.get("cache_read_input_tokens",0)+u.get("cache_creation_input_tokens",0)); break
EOF`

## Open / blockers
- None.

## Skills
- onecall

## Effort
low for step 1 — one measurement and one comparison. Raise to medium if the skills are gone but ctx
did not drop.
