# PocketTrip — Claude Code Instructions

This repository uses [`AGENTS.md`](AGENTS.md) as the single source of truth for workspace rules, write boundaries, and privacy guardrails, and [`.agents/skills/travel-planner/SKILL.md`](.agents/skills/travel-planner/SKILL.md) for the full planning & rendering workflow.

Before planning, editing, or rendering any trip:

1. Read [`AGENTS.md`](AGENTS.md) (4-tier routing, write boundaries, privacy redlines, and mandatory pre-edit route check).
2. Read [`.agents/skills/travel-planner/SKILL.md`](.agents/skills/travel-planner/SKILL.md) for the exact workflow pipeline.
3. Use `uv run --frozen pockettrip status <trip> --brief` and `uv run --frozen pockettrip inspect <trip> --summary --brief` instead of reading full rendered HTML or derived `itinerary.md` files.
4. Never commit or publish personal files (`preferences.md`, `wishlist.md`, `library/`, `trips/*/private/`).
5. Always finish delivery with `uv run --frozen pockettrip verify <trip>`.

See [`docs/AGENT_COMPATIBILITY.md`](docs/AGENT_COMPATIBILITY.md) for the full cross-agent command and discovery guide.
