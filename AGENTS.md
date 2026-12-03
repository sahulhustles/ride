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
│   ├── realtime/               # Phase 3: connection_manager.py, pubsub.py, presence.py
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

- [x] **Phase 1 — Foundation & Skeleton** *(complete 2026-11-29)*
      uv project, app factory, config, DB session, Alembic, `/health`, test scaffolding.
- [x] **Phase 2 — Core Domain & API Contract** *(complete 2026-11-29)*
      JWT auth, User/Room/Member/StatusEvent models, rooms/members/statuses endpoints,
      migrations, OpenAPI export + Dart SDK script, tests.
- [x] **Phase 3 — Realtime Layer** *(complete 2026-11-29)*
      Redis pub/sub, WebSocket `/ws/rooms/{id}`, ConnectionManager, location streaming,
      presence + stale marking, status broadcast, WS tests.
- [x] **Phase 4 — Intelligence & Delivery** *(complete 2026-11-30)*
      Offline store-and-forward, idle-detection engine + alerts, GPX/PostGIS route gaps,
      leader/sweeper roles, room TTL expiry task, Dockerfile/compose, README.
- [x] **Phase 5 — Server Readiness for Real Phones** *(complete 2026-11-30)*
      Real-time alert broadcasts (AD-6), last-known-positions endpoint (AD-8), device
      token registration (AD-9), FCM push dispatch (AD-7), HTTPS/production config
      and middleware (AD-10), tests, migration, docs.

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

## Architecture Decisions (resolved)

### AD-1: Auth — JWT everywhere; members are guests
- JWT is the auth mechanism for all principals.
- **Organizers** sign up / log in → standard user JWT (`type: "user"`, `sub: user_id`).
- **Members** join via invite link with NO signup: `POST /rooms/{code}/join` issues a
  **room-scoped guest JWT** (`type: "guest"`, `sub: guest_id`, `room_id`, `role: "member"`).
- `Member` model: `user_id` NULLABLE (null for guests) + `guest_id` + `display_name`.
- Creating a room also inserts the organizer's own `Member` row (`user_id` set,
  `role: "organizer"`), so organizers are first-class room members and can send statuses
  without a separate guest flow.
- `get_current_principal` dependency returns a principal abstraction (`User` | `GuestMember`).
- Guest tokens authorize only that room and expire with it.

### AD-2: Maps = Google Maps; web demo is a separate static page
- Mobile uses `google_maps_flutter` (Google Maps SDK). API keys live in env/secrets, NEVER committed.
- The recruiter demo is a **separate lightweight static page** (plain HTML/JS + Google Maps
  JavaScript SDK), served via FastAPI `StaticFiles`, subscribing to a read-only spectator
  WebSocket (or polling endpoint). It is **not** Flutter Web.

### AD-3: Room lifetime = TTL, not presence
- `Room.expires_at` (default TTL, organizer-configurable) governs room lifetime.
- A Phase 4 scheduled task closes expired rooms and wipes location data.
- Room expiry is NEVER driven by member socket presence (riders pass through dead zones).
- Phase 3 **stale-marking** is separate: per-member `last_seen_at` threshold → stale/grey dot.
  Awareness only; does not affect room lifetime.

### AD-4: PostGIS path — image now, geo columns in Phase 4
- Use the `postgis/postgis` Docker image from Phase 1 (drop-in superset; avoids a later swap).
- Phase 2 `LocationSample`: plain `latitude`/`longitude` DOUBLE PRECISION.
- Phase 4 migration: `CREATE EXTENSION IF NOT EXISTS postgis;`, then add a derived
  `geom geography(Point,4326)` column backfilled from lat/lng (+ trigger to keep in sync).
  Add `geoalchemy2` to deps in Phase 4 only. Phase 2 code stays unaffected.

### AD-5: motion_state in the location payload from Phase 3
- Add `motion_state` enum (`still | in_vehicle | moving | unknown`) to the Phase 3 WebSocket
  location message AND `LocationSample.motion_state`.
- Populated on-device from activity recognition (Android Activity Recognition API / iOS CoreMotion).
- Phase 4 idle engine combines dwell-time hysteresis + `motion_state == still`.

### AD-6: Alert delivery — commit first, broadcast second, push last
- An idle alert is only broadcast and pushed when a **new** `Alert` row is created
  (`AlertDispatchResult.created == True`). Dedupe-window hits and spatial merges
  are persisted updates only — no duplicate WS frames or pushes.
- The commit happens inside `evaluate_idle_for_member` before `_publish_alert` and
  `_schedule_dispatch` run, so no observer ever sees an alert the database rolled back.
- Both the WebSocket location path (`RealtimeService.record_location`) and the batch
  ingestion path (`LocationService.ingest_batch`) call the same service and receive the
  same `AlertDispatchResult`, ensuring identical delivery semantics.
- Push dispatch runs as a background `asyncio.create_task` so the originating location
  request (WS or HTTP) never waits for FCM.

### AD-7: FCM is optional; no credentials required for local/test
- `FCM_ENABLED` (default `False`) gates the entire push path. When disabled or when
  credentials are missing, `build_dispatcher` returns the `LoggingNotificationDispatcher`
  only, so the app boots and tests pass with zero Firebase configuration.
- When enabled with credentials (`FCM_SERVICE_ACCOUNT_JSON` or `FCM_CREDENTIALS_PATH`),
  a `CompositeNotificationDispatcher` fans the notification to logging + FCM.
- `firebase-admin` is synchronous; every call is offloaded via `asyncio.to_thread`.
- Failed sends with `UNREGISTERED`/`INVALID_ARGUMENT` delete the offending
  `DeviceToken` row; all other failures are logged and swallowed. The alert row is
  already committed, so a push failure must not break the location request.

### AD-8: Last-known-positions is pure location; presence is separate
- `GET /api/v1/rooms/{room_id}/locations/latest` returns one newest sample per member.
  Members with zero samples are **omitted**; the client calls `GET .../presence` in
  parallel for awareness (no merge).
- The query uses `DISTINCT ON (member_id) ORDER BY recorded_at DESC, id DESC` backed by
  the composite index `(member_id, recorded_at DESC)`. Out-of-order batch uploads still
  resolve to the true newest device position.
- No presence merging or `last_seen_at` logic in this endpoint (AD-3: stale marking is
  separate and belongs in `/presence`).

### AD-9: Device tokens die with the room
- `DeviceToken` is scoped to a `Member` (guests and organizers both register).
* `DELETE /rooms/{id}` (organizer close) and the Phase 4 expiry task both call
  `RoomRepository.wipe_device_tokens(room_id)` — tokens are deleted when the room
  closes or expires. No push identifier survives a room.
- Tokens are registered per member; `POST /rooms/{id}/devices` upserts on
  `(member_id, token)` and refreshes `last_seen_at`. Idempotent re-registration
  updates the platform.

### AD-10: HTTPS enforcement and baseline security headers
- `PUBLIC_BASE_URL` must be `https://` in `staging`/`production` (boot guard in
  `Settings` validator); `http://` is only allowed in `local`/`test`.
- `TrustedHostMiddleware` with `ALLOWED_HOSTS` rejects requests with unknown `Host`
  headers (400). Defaults include `testserver` for the test client.
- Every response receives:
  * `X-Content-Type-Options: nosniff`
  * `Referrer-Policy: no-referrer`
  * `Strict-Transport-Security: max-age=31536000; includeSubDomains` (only when
    `environment != "local"`; the test environment still sends HSTS unless explicitly
    local, but the validator requires HTTPS for staging/production `PUBLIC_BASE_URL`).
- Deployment (not done by this repo): run uvicorn with `--proxy-headers
  --forwarded-allow-ips="*"` behind a TLS-terminating reverse proxy so the app sees the
  original `Host`/`X-Forwarded-*` headers. WebSocket clients connect via `wss://`.
  The invite links built by `Settings.invite_url(code)` use `PUBLIC_BASE_URL`.
