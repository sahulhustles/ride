# Convoy Backend

Real-time group-travel backend for **Convoy**: ephemeral rooms, live locations, awareness
alerts, and a resilience layer for dead zones. See `../readme.md` for the product story and
`../AGENTS.md` for the engineering contract.

**Status: Phase 2 complete** — core domain, JWT auth, rooms/members/statuses API, and the
generated Dart SDK. Phase 3 (realtime) is next.

---

## Prerequisites

| Tool | Version | Notes |
|---|---|---|
| `uv` | 0.13+ | manages Python 3.12 and dependencies |
| Python | 3.12 | installed by `uv python install 3.12` |
| Podman + compose | 6.x / v2+ | Docker is not required; `podman compose` is used here |
| PostgreSQL + PostGIS | 17.5 / 3.5 | provided by the `postgres` container |
| Redis | 7 | provided by the `redis` container |
| openapi-generator-cli | 7.x | `npm install -g @openapitools/openapi-generator-cli` |

## Quickstart

```bash
cd backend

cp .env.example .env                                  # then set a real JWT_SECRET
sed -i "s/^JWT_SECRET=.*/JWT_SECRET=$(openssl rand -hex 32)/" .env

podman compose up -d                                  # postgres:5433, redis:6379
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

Then:

| URL | Purpose |
|---|---|
| `http://127.0.0.1:8000/api/v1/health` | liveness |
| `http://127.0.0.1:8000/api/v1/health/ready` | readiness (PostgreSQL + Redis) |
| `http://127.0.0.1:8000/docs` | OpenAPI UI |
| `http://127.0.0.1:8000/openapi.json` | contract consumed by the Dart SDK |

PostgreSQL listens on **5433** because the host already runs a system PostgreSQL on 5432
that is not available to this user. Both are configurable through `.env`.

## API

All endpoints are under `/api/v1`. Errors always use
`{"detail": {"code": str, "message": str}}`.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/auth/register` | — | Create an organizer account → user JWT |
| POST | `/auth/login` | — | Email + password → user JWT |
| POST | `/rooms/{code}/join` | — | Join by invite code → guest JWT + member |
| POST | `/rooms` | user | Create a TTL-scoped room (organizer becomes first member) |
| GET | `/rooms/{id}` | user/guest | Read a room |
| GET | `/rooms/{id}/members` | user/guest | List riders |
| DELETE | `/rooms/{id}` | organizer | Close the room and wipe location data |
| POST | `/rooms/{id}/statuses` | user/guest member | Broadcast `stuck`/`wait`/`coffee`/`restroom` |
| GET | `/rooms/{id}/statuses` | user/guest | Active (non-expired) statuses |

### Authentication (AD-1)

* **Organizers** register/log in and receive a user JWT (`type: "user"`, `sub: <user_id>`).
* **Riders** join through the invite link with no signup and receive a room-scoped guest JWT
  (`type: "guest"`, `sub: <guest_id>`, `room_id`, `role`). The JWT is returned **in the JSON
  response body** of `POST /rooms/{code}/join` (`access_token` + `token_type: "bearer"` +
  `member` + `room`), so a mobile client can persist it directly — no cookie, no header.
  Guest tokens are rejected outside their room and are capped by the room's `expires_at`.
* **The organizer is a member too**: creating a room inserts a `Member` row with
  `user_id = <organizer>` and `role = "organizer"`, so the organizer shows up in
  `GET /rooms/{id}/members` and broadcasts statuses through the same member path.
* `get_current_principal` resolves either token into a single `Principal`
  (`UserPrincipal | GuestPrincipal`), so endpoints never branch on token internals.

## Data model

| Table | Notes |
|---|---|
| `users` | UUID PK, unique email, argon2id `password_hash`, timestamps |
| `rooms` | UUID PK, unique 8-char invite `code`, `organizer_id`, `expires_at` (TTL), `closed_at` |
| `members` | user members (`user_id`, nullable) and guests (`guest_id`); the room creator gets a `role="organizer"` row, guests `role="member"`; partial unique index per room/user, unique per room/guest |
| `status_events` | type check constraint, `sent_at`/`expires_at` |
| `location_samples` | BIGSERIAL PK, plain lat/lng doubles (AD-4), `recorded_at`/`received_at` |

`motion_state` and geo columns are deliberately deferred (AD-4, AD-5).

## Migrations

```bash
uv run alembic upgrade head
uv run alembic revision --autogenerate -m "describe change"   # then review the file
uv run alembic check                                          # must report no changes
```

Alembic ignores PostgreSQL extension tables (PostGIS/tiger/topology), so autogenerate never
proposes dropping them.

## Generated Dart SDK

```bash
./scripts/gen_sdk.sh
```

Exports `openapi.json` and runs `openapi-generator` (dart) into
`../flutter/packages/convoy_api` (gitignored, scaffolding only — Flutter integration is a
later step).

## Layout

```
backend/
├── app/
│   ├── main.py              # create_app() factory, lifespan, middleware
│   ├── core/                # config, deps, errors, security, principal, logging
│   ├── api/v1/              # thin endpoints; router.py aggregates them
│   ├── db/                  # Base + async engine/session factory
│   ├── models/              # User, Room, Member, StatusEvent, LocationSample
│   ├── schemas/             # Pydantic v2 DTOs
│   ├── services/            # auth, rooms, statuses, access rules
│   ├── repositories/        # all SQLAlchemy queries
│   ├── realtime/            # Phase 3
│   └── domain/              # Phase 4 (pure, deterministic logic)
├── alembic/                 # async migrations; 0001 baseline, 118d5aa78a92 core domain
├── scripts/                 # export_openapi.py, gen_sdk.sh
├── tests/                   # 51 tests, isolated convoy_test database
├── docker-compose.yml       # postgis + redis
└── pyproject.toml
```

Dependency direction is strictly `api → services → repositories → db`; endpoints contain no
business logic or SQL.

## Quality gate

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy app
uv run pytest -q
uv run python scripts/export_openapi.py
```

Tests need the containers running. The suite creates the `convoy_test` database and its
schema automatically, truncates tables before every test, and uses Redis logical database 15.

## Architecture decisions

| AD | Status in Phase 2 |
|---|---|
| AD-1 JWT everywhere; guests are room-scoped | Implemented: user/guest JWTs, unified `Principal`, nullable `Member.user_id`, guest tokens capped by room expiry. |
| AD-2 Google Maps + static demo | `GOOGLE_MAPS_API_KEY` / CORS settings ready; demo page is a later delivery step. |
| AD-3 Room lifetime is TTL-driven | `Room.expires_at` from configurable TTL; close sets `closed_at` and wipes locations. Stale-marking is Phase 3. |
| AD-4 PostGIS image now, geo columns later | `postgis/postgis:17-3.5`; `LocationSample` uses plain doubles. |
| AD-5 `motion_state` from Phase 3 | Not modelled yet. |

## Phase roadmap

- [x] Phase 1 — Foundation & Skeleton
- [x] Phase 2 — Core Domain & API Contract
- [ ] Phase 3 — Realtime Layer
- [ ] Phase 4 — Intelligence & Delivery
