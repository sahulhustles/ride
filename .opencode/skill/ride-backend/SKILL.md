---
name: ride-backend
description: Use when building or extending the Convoy FastAPI backend. Provides the layered recipe for adding endpoints/models/realtime features, the phase-gate checklist, and quality requirements. Pairs with AGENTS.md.
---

# Convoy Backend Builder

Read `AGENTS.md` first for stack, layout, and the active phase. This skill is the
step-by-step procedure for doing backend work correctly.

## Before any change
1. Confirm the **active phase** in AGENTS.md. Stay within it unless told otherwise.
2. Identify which layers are touched: schema → service → repository → endpoint → test.
3. If the change is ambiguous or architectural, ask first.

## Recipe A — Add a REST endpoint
1. **Schema first.** Define Pydantic v2 request/response models in `app/schemas/`.
2. **Model** (if new entity) in `app/models/`; add to Alembic and generate a migration.
3. **Repository** in `app/repositories/` — all SQLAlchemy queries here.
4. **Service** in `app/services/` — business logic; call the repository.
5. **Endpoint** in `app/api/v1/endpoints/` — thin; wire via `Depends`; set `response_model`.
6. Register the router in `app/api/v1/router.py`.
7. **Tests** in `tests/` — one success, one failure/edge, via `AsyncClient`.
8. Run the quality gate (below).

## Recipe B — Add/modify the database
1. Change the SQLAlchemy model in `app/models/`.
2. `uv run alembic revision --autogenerate -m "describe change"`.
3. **Open the generated migration and verify it** (autogenerate misses some ops).
4. `uv run alembic upgrade head`, then confirm downgrade works if non-trivial.

## Recipe C — Add a realtime/WebSocket feature (Phase 3)
1. Define the message contract as Pydantic models (typed inbound/outbound messages).
2. Implement/extend `app/realtime/connection_manager.py` (per-room socket registry).
3. Fan out via Redis pub/sub (`app/realtime/pubsub.py`), not direct socket loops across workers.
4. Authenticate the socket (token) before joining the room.
5. Handle disconnects and mark presence/stale state.
6. Add a WebSocket integration test with two connected clients.

## Recipe D — Domain/intelligence logic (Phase 4)
1. Put pure logic in `app/domain/` — **no FastAPI or DB imports**.
2. Make it deterministic and unit-testable (e.g., feed a GPS trace, assert alerts).
3. Wire it into a service; keep thresholds in `core/config.py`.
4. Unit-test against recorded/replayed traces, not live randomness.

## Quality gate (run before marking anything done)
```bash
uv run ruff check .
uv run ruff format .
uv run mypy app
uv run pytest -q
uv run python scripts/export_openapi.py   # ensure API contract still valid
```
All must pass. If one fails, fix it — do not move on.

## Commit discipline
- Small, focused commits: `feat(rooms): add join endpoint`, `test(auth): cover expired token`.
- Never commit `.env` or generated artifacts.
- After finishing a phase, update the phase checkbox in `AGENTS.md`.