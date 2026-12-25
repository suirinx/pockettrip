# AI Agent Compatibility Guide

PocketTrip is designed to work smoothly both from the terminal (`pockettrip` CLI) and inside AI coding / planning agents.

## Supported Agent Harnesses

| Agent / Tool | Auto-Discovered Entry File | Skill Discovery | Notes |
|---|---|---|---|
| **Google Antigravity** | `AGENTS.md` | `.agents/skills/travel-planner/SKILL.md` | Native first-class support |
| **OpenAI Codex CLI** | `AGENTS.md` | `.agents/skills/travel-planner/SKILL.md` | Native `AGENTS.md` + `.agents/skills/` discovery |
| **Claude Code** | `CLAUDE.md` → `AGENTS.md` | `.agents/skills/travel-planner/SKILL.md` | Thin `CLAUDE.md` pointer avoids duplicated rules |
| **Cursor / Windsurf / Generic CLI Agents** | `AGENTS.md` (or point agent to `SKILL.md`) | Manual / workspace rules | Full support via `uv run --frozen pockettrip ...` |

## Low-Token Agent Workflow

Instead of loading giant `trip.json` files (with embedded basemap blobs) or rendered HTML into context, agents should use PocketTrip's structured read-only inspection commands:

```bash
# 1. Check exact workflow state & next command (read-only, zero disk writes)
uv run --frozen pockettrip status trips/<slug>/trip.json --brief

# 2. Slice only what you need (strips heavy basemap geometry automatically)
uv run --frozen pockettrip inspect trips/<slug>/trip.json --summary --brief
uv run --frozen pockettrip inspect trips/<slug>/trip.json --day d2 --brief
uv run --frozen pockettrip inspect trips/<slug>/trip.json --stop d2-s03 --brief
uv run --frozen pockettrip inspect trips/<slug>/trip.json --pending --brief

# 3. Scaffold a fresh schema-valid trip in seconds
uv run --frozen pockettrip init 2027-06-kyoto --template standard --lang en --layout portable --apply

# 4. Pure-Python fast HTML-only final rebuild (after an existing confirmed V1 draft receipt)
uv run --frozen pockettrip final trips/<slug>/trip.json --confirmed --html-only
```

## Environment & Sandbox Notes

- **Workspace isolation**: Set `POCKETTRIP_HOME=/path/to/my-trips` or pass `pockettrip --workspace /path/to/my-trips <cmd>` to keep personal trips completely outside the PocketTrip git clone.
- **No browser in sandbox?**: `pockettrip doctor` reports separate `planner_ok` (Python core + offline assets) and `renderer_ok` (Node + Playwright + Chrome/Edge). When only `planner_ok` is true, agents can still run `init`, `validate`, `status`, `inspect`, `final --html-only` (when a valid V1 draft receipt already exists), `export-extras`, `recheck`, `late`, `offers`, and `home`. Generating new V1 `draft` PDF/PNG packs and running Playwright `verify` still require `renderer_ok=true`.
- **Safe preview by default**: Mutating commands (`init`, `migrate-ids`, `import-booking`, `watch`, `sync-calendar`, `merge-ledger`, `flight-status`, `flight-delay`, `intake`, `city-cards`, `archive`, `home`, `cache-prune`) default to `--dry-run` and require explicit `--apply`.
