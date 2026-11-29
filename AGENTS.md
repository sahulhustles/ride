# Convoy Backend — Agent Instructions

## What this project is
Convoy is a real-time group-travel backend. Organizers create an ephemeral **room**,
members join and stream their live GPS position; the system detects when a rider goes
idle/stuck, broadcasts one-tap statuses (`stuck`, `wait`, `coffee`, `restroom`), and
keeps working through network dead zones. Rooms auto-expire; no persistent tracking.

**This is a resume-grade engineering project.** Prioritize clean architecture, tests,
and measured correctness over speed. Do not cut corners on typing or tests.

## Current focus
We are building the backend in four phases. Check the **Phase Roadmap** below for the
active phase. **Only work on the active phase unless explicitly told otherwise.**

## Tech stack (approved — do not deviate without asking)
- **Python 3.12**, managed with **uv**
- **FastAPI** + **uvicorn** (async)
- **SQLAlchemy 2.0** (async) + **asyncpg**
- **Alembic** (async migrations)
- **PostgreSQL** with **PostGIS** (image `postgis/postgis`) — use plain columns until Phase 4, geoalchemy2 in Phase 4
- **Redis** (`redis[hiredis]`, use `redis.asyncio`) — realtime fan-out
- **Pydantic v2** + **pydantic-settings**
- Auth: **PyJWT** for tokens, **argon2-cffi** for password hashing
- Testing: **pytest**, **pytest-asyncio**, **httpx** (AsyncClient), **anyio**
- Quality: **ruff** (lint+format), **mypy** (strict-ish)

If you need a package not listed here, **stop and ask** before adding it.

## Repository layout (follow this exactly)
```
backend/
├── app/
│   ├── __init__.py
│   ├── main.py                 # create_app() factory, mount routers, lifespan
│   ├── core/
│   │   ├── config.py           # pydantic-settings, reads .env
│   │   ├── security.py         # JWT encode/decode, argon2 hashing
│   │   └── deps.py             # get_db, get_current_user, get_current_active_user
│   ├── api/
│   │   └── v1/
│   │       ├── router.py       # aggregates endpoint routers
│   │       └── endpoints/
│   │           ├── health.py
│   │           ├── auth.py
│   │           ├── rooms.py
│   │           ├── statuses.py
│   │           └── ws.py       # Phase 3
│   ├── db/
│   │   ├── base.py             # DeclarativeBase
│   │   └── session.py          # async engine, sessionmaker
│   ├── models/                 # SQLAlchemy ORM (User, Room, Member, StatusEvent, LocationSample)
│   ├── schemas/                # Pydantic v2 (request/response DTOs)
│   ├── services/               # business logic (no DB session leaks, pure-ish)
│   ├── repositories/           # data access (takes AsyncSession, returns models)
│   ├── realtime/               # Phase 3: connection_manager.py, pubsub.py
│   └── domain/                 # Phase 4: idle_detection.py, alerts.py, routes.py
├── alembic/
├── alembic.ini
├── tests/
│   ├── conftest.py             # async fixtures, test DB, AsyncClient
│   └── ...
├── scripts/
│   ├── export_openapi.py       # dump openapi.json
│   └── gen_sdk.sh              # openapi-generator -> Dart SDK
├── pyproject.toml
├── .env.example
├── docker-compose.yml          # postgis + redis (+ api in Phase 4)
└── README.md
```

## Architecture rules (strict)
- **Dependency direction:** `api` → `services` → `repositories` → `db`. Never import upward.
- **Endpoints are thin.** No business logic or raw SQL in `endpoints/`; call a service.
- **Services contain business logic** and are DB-agnostic where possible.
- **Repositories own all SQLAlchemy queries.** Services never write raw queries.
- **Async everywhere** for DB and Redis. No blocking calls in the event loop.
- One concern per file. Small, focused modules.

## Coding conventions
- Full type hints on every function; `mypy` must pass.
- Pydantic v2 for all request/response models; never return ORM objects directly.
- Use `response_model=` on every endpoint.
- Raise typed HTTP errors via a shared exception handler; consistent error schema:
  `{"detail": {"code": str, "message": str}}`.
- Use dependency injection for sessions and current user; never open sessions manually in endpoints.
- Config only via `core/config.py` (pydantic-settings). No `os.environ` reads elsewhere.
- No secrets in code or git. Secrets live in `.env` (gitignored); keep `.env.example` updated.
- Log with the stdlib `logging` module, structured where useful; no `print`.

## Commands (use uv)
```bash
uv sync                                   # install deps
uv run uvicorn app.main:app --reload      # run dev server
uv run pytest -q                          # tests
uv run ruff check . && uv run ruff format .
uv run mypy app
uv run alembic upgrade head               # apply migrations
uv run alembic revision --autogenerate -m "msg"
uv run python scripts/export_openapi.py   # Phase 2
docker compose up -d                      # postgres + redis
```

## Testing requirements (non-negotiable)
- Every new endpoint gets at least one success test and one failure/edge test.
- Use an isolated **test database** (override `DATABASE_URL` in `tests/conftest.py`);
  create schema per test session, drop after.
- Use `httpx.AsyncClient` with the app for endpoint tests; `pytest-asyncio` mode `auto`.
- Business logic (services, domain) gets direct unit tests with no HTTP.
- Realtime (Phase 3) gets WebSocket integration tests.
- **`uv run pytest` must be green before a phase is considered done.**

## Phase Roadmap
Update the checkbox when a phase is fully complete (tests green, quality checks pass).

- [ ] **Phase 1 — Foundation & Skeleton** *(ACTIVE)*
      uv project, app factory, config, DB session, Alembic, `/health`, test scaffolding.
- [ ] **Phase 2 — Core Domain & API Contract**
      JWT auth, User/Room/Member/StatusEvent models, rooms/members/statuses endpoints,
      migrations, OpenAPI export + Dart SDK script, tests.
- [ ] **Phase 3 — Realtime Layer**
      Redis pub/sub, WebSocket `/ws/rooms/{id}`, ConnectionManager, location streaming,
      presence + stale marking, status broadcast, WS tests.
- [ ] **Phase 4 — Intelligence & Delivery**
      Offline store-and-forward, idle-detection engine + alerts, GPX/PostGIS route gaps,
      leader/sweeper roles, room TTL expiry task, Dockerfile/compose, README.

## Definition of Done (every phase)
1. Feature implemented per the layering rules.
2. Alembic migration generated and applied (if schema changed).
3. Tests added and `uv run pytest` green.
4. `uv run ruff check .` and `uv run mypy app` clean.
5. OpenAPI still exports cleanly (`/docs` loads).
6. README/this file updated to reflect status.

## Guardrails
- Do not add unapproved dependencies, frameworks, or ORMs.
- Do not hand-edit the database schema; always use Alembic migrations.
- Do not introduce sync DB drivers or blocking I/O in request paths.
- Do not commit `.env`, `__pycache__`, `.venv`, or generated SDK output.
- If a task is ambiguous or requires an architectural decision, **ask before coding**.