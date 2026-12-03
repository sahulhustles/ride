# Convoy Backend

Real-time group-travel backend for **Convoy**: ephemeral rooms, live locations, awareness
alerts, and a resilience layer for dead zones. See `../readme.md` for the product story and
`../AGENTS.md` for the engineering contract.

**Status: Phase 5 complete** — core domain, JWT auth, rooms/members/statuses API, the
realtime layer (WebSocket + Redis pub/sub + presence), the intelligence layer:
offline batch upload, idle detection + alerts, GPX/PostGIS route gaps, leader/sweeper
roles, TTL room expiry, and **Phase 5: real-time alert broadcasts, last-known-positions
endpoint, device token registration, FCM push dispatch, and HTTPS/production
config/middleware**. Docker delivery and docs are included.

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

To run the whole stack (API included) in containers instead:

```bash
podman compose up -d --build
podman compose run --rm api alembic upgrade head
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
| GET | `/rooms/{id}/presence` | user/guest | Online/offline/stale presence for each member |
| DELETE | `/rooms/{id}` | organizer | Close the room and wipe location data |
| POST | `/rooms/{id}/statuses` | user/guest member | Broadcast `stuck`/`wait`/`coffee`/`restroom` |
| GET | `/rooms/{id}/statuses` | user/guest | Active (non-expired) statuses |
| POST | `/rooms/{id}/locations/batch` | user/guest member | Upload queued GPS samples after a dead zone |
| GET | `/rooms/{id}/locations/latest` | user/guest member | Last known position per member (no samples → omitted) |
| POST | `/rooms/{id}/devices` | user/guest member | Register or refresh a push token |
| DELETE | `/rooms/{id}/devices/{device_id}` | user/guest member | Delete a push token |
| PATCH | `/rooms/{id}/members/{member_id}/role` | organizer | Assign `leader`/`sweeper`/`member` |
| POST | `/rooms/{id}/routes` | user/guest member | Import a GPX track as a PostGIS `LineString` |
| GET | `/rooms/{id}/routes` | user/guest | List room routes |
| GET | `/rooms/{id}/routes/{route_id}/progress` | user/guest | Per-member fraction along the route |
| GET | `/rooms/{id}/routes/{route_id}/gaps` | user/guest | Distance along the route between consecutive members |
| WS | `/ws/rooms/{id}` | user/guest member | Real-time location, status, presence, **alert** over WebSocket |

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

## WebSocket — Realtime Layer (Phase 3)

### Connection

```
WS /api/v1/ws/rooms/{room_id}?token=<jwt>
```

Pass a valid user or guest JWT as the `token` query parameter. The server validates
the token and verifies the principal is a member of the room before accepting the
connection. Guest tokens are scoped to their room — connecting to a different room
is rejected.

### Message formats (JSON)

All messages are JSON objects with a `type` and `payload`:

**Client → Server:**

| type | payload | Description |
|---|---|---|
| `location` | `WebSocketLocationMessage` | Send a GPS sample |
| `status` | `WebSocketStatusMessage` | Broadcast a one-tap status |
| `ping` | — | Client heartbeat |

**Server → Client:**

| type | payload | Description |
|---|---|---|
| `location` | `WebSocketLocationMessage` | Location broadcast from another member |
| `status` | `WebSocketStatusMessage` | Status broadcast from another member |
| `presence` | `WebSocketPresenceMessage` | Member online/offline |
| `error` | `{code, message}` | Validation or protocol error |
| `pong` | — | Response to client ping |

### Location message

```json
{
  "type": "location",
  "payload": {
    "member_id": "550e8400-e29b-41d4-a716-446655440000",
    "latitude": 15.2993,
    "longitude": 74.1240,
    "motion_state": "moving",
    "accuracy_m": 5.0,
    "heading": 90.0,
    "recorded_at": "2026-11-29T10:00:00+00:00"
  }
}
```

`motion_state` is one of `still`, `in_vehicle`, `moving`, `unknown` (AD-5). It defaults to
`unknown` when omitted; any other value is rejected with a `validation_error` frame.

Each accepted sample is persisted and the member's history is trimmed to the newest
`LOCATION_HISTORY_LIMIT` rows (default `100`), so a long ride cannot grow unbounded.

### Heartbeat

The server sends `{"type": "ping"}` every 30 seconds and expects any frame back within
10 seconds; clients should reply with `{"type": "pong"}`. Clients may also send `ping`
at any time and receive an immediate `pong`.

### Presence

Members are marked online on connect and offline on disconnect. Presence is tracked
via Redis keys with TTL (`MEMBER_STALE_AFTER_SECONDS * 2`), so a member who drops
without a clean disconnect becomes stale after the threshold. The server sends an
initial presence snapshot on connect and publishes `presence` events for later
joins/leaves.

### Presence endpoint

`GET /api/v1/rooms/{room_id}/presence` returns one entry per room member, joining
durable membership with the Redis presence data:

```json
[
  {
    "member_id": "550e8400-e29b-41d4-a716-446655440000",
    "display_name": "Asha",
    "online": true,
    "last_seen_at": "2026-11-29T10:00:00+00:00",
    "is_stale": false
  }
]
```

`online` means last activity is within `MEMBER_STALE_AFTER_SECONDS`; `is_stale` is true
when a last-seen exists but is older than that threshold (the member dropped silently).
A member with no Redis key (never connected or cleanly disconnected) is `online=false`,
`is_stale=false`, `last_seen_at=null`. Access uses the same room-membership guard as
`GET /rooms/{id}/members`.

### Cross-worker fan-out

All location/status/presence events are published to Redis (channel
`room:{room_id}:updates`). Every worker subscribes to its rooms' channels and
broadcasts to local WebSocket connections, so fan-out works across multiple backend
instances.

## Offline store-and-forward (Phase 4)

A rider who passes through a dead zone buffers GPS samples on-device and flushes them
in one request when connectivity returns:

```http
POST /api/v1/rooms/{room_id}/locations/batch
Authorization: Bearer <user-or-guest-jwt>
Content-Type: application/json

[
  {"latitude": 15.2993, "longitude": 74.1240, "motion_state": "moving",
   "accuracy_m": 5.0, "heading": 90.0, "recorded_at": "2026-11-29T10:00:00+00:00"}
]
```

* Only room members may upload; the token must match the room.
* At most `LOCATION_BATCH_MAX_SIZE` samples per request (default `500`); an empty
  payload is rejected with `empty_batch`.
* `recorded_at` must be timezone-aware and **not in the future** (`future_timestamp`).
* Samples are stored with `received_at = now()`, so the client timestamp and the
  server receive time are both preserved.
* After ingestion the idle engine re-evaluates the member over their recent history,
  so a long stop that happened inside the dead zone still produces an alert.

Response: `{"accepted": <count>, "received_at": "<server time>"}`.

## Idle detection and alerts (Phase 4)

`app/domain/idle_detection.py` is pure logic (no FastAPI, DB, or Redis imports) and is
unit-tested with synthetic traces. It walks a member's samples in `recorded_at` order
and maintains a **still cluster**:

* a sample whose `motion_state` is not `still` breaks the cluster;
* a `still` sample farther than `DWELL_RADIUS_METERS` (default `50`) from the cluster
  anchor starts a new cluster;
* a `still` sample inside the radius extends the cluster, and once the cluster has
  lasted `IDLE_THRESHOLD_SECONDS` (default `300`) an `IdleAlert` is emitted.

The anchor rule is the hysteresis: a rider must stay inside one small circle for the
whole threshold, so passing a junction or waiting at a short red light never alerts.
Only `motion_state == "still"` can trigger an alert (AD-5).

`app/domain/alerts.py` then applies delivery rules through injected protocols:

* **Dedupe** — the same member inside `ALERT_DEDUPE_WINDOW_SECONDS` (default `600`)
  is ignored while the alert is unresolved.
* **Spatial aggregation** — a second idle member within `DWELL_RADIUS_METERS` of an
  existing alert is merged into it, so a group breakdown is one alert with a
  `member_ids` array rather than N alerts.
* **Dispatch** — `NotificationDispatcher` is the push seam; the default
  `LoggingNotificationDispatcher` writes a structured log line (FCM/APNs arrives
  later). Persistence goes through `AlertStore`; the SQLAlchemy adapter is
  `app/repositories/alert.py`.

Detection runs after every accepted WebSocket location and after each batch upload via
`app/services/alerts.py::evaluate_idle_for_member`.

## Routes and PostGIS gaps (Phase 4, AD-4)

Routes are imported as GPX in a JSON body (`{"name": ..., "gpx": "<xml>"}`) to avoid a
multipart dependency. `app/domain/routes.py` parses the first track segment into an
ordered list of points (capped by `GPX_MAX_POINTS`, default `10000`), and
`RouteRepository` stores it as a `geography(LineString, 4326)`.

```bash
curl -X POST http://127.0.0.1:8000/api/v1/rooms/$ROOM/routes \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"Ghats loop","gpx":"<gpx>...</gpx>"}'
```

* `GET .../progress` uses `ST_LineLocatePoint` to map each member's latest location to
  a fraction `0.0`–`1.0` along the line.
* `GET .../gaps` orders members by progress and uses `ST_LineSubstring` to measure the
  route distance between each consecutive pair, returning `ahead_member_id`,
  `behind_member_id`, both fractions, and `gap_meters`.

`LocationSample.geom` is a derived `geography(Point, 4326)` kept in sync from
`latitude`/`longitude` by a database trigger, with a GIST index on both tables.

## Leader and sweeper roles (Phase 4)

`Member.role` is one of `organizer | leader | sweeper | member`. The organizer keeps a
`leader` at the front and a `sweeper` at the back of the group:

```http
PATCH /api/v1/rooms/{room_id}/members/{member_id}/role
Authorization: Bearer <organizer-jwt>

{"role": "sweeper"}
```

Only the organizer may assign roles (`organizer_required`), the organizer's own role
cannot be demoted (`organizer_role_immutable`), and `organizer` is not an assignable
value. The role is included in presence snapshots and in `location`/`status` WebSocket
broadcasts so clients can style leader/sweeper markers.

## Room expiry task (Phase 4, AD-3)

The app lifespan starts `room_expiry_loop`, which scans every
`ROOM_EXPIRY_SCAN_INTERVAL_SECONDS` (default `60`). For each room past `expires_at` it:

1. sets `closed_at`;
2. wipes the room's `location_samples` (privacy);
3. publishes a `room_expired` event on the room channel for connected clients.

Expiry is driven only by the TTL clock, never by socket presence, because riders may be
in a dead zone when the room ends.

## Phase 5 — Server Readiness for Real Phones

### Real-time alert broadcasts (AD-6)

When the idle engine creates a **new** alert row (not a dedupe hit or spatial merge),
the system:

1. Commits the transaction so the alert is durable.
2. Publishes a `WebSocketAlertMessage` (`type: "alert"`) to the room channel so every
   connected WebSocket client receives it immediately. The envelope includes
   `room_id`, `alert_id`, `alert_type`, `member_ids` (the affected member UUIDs),
   `triggering_member_id`, `latitude`, `longitude`, and `created_at`. The triggering
   member receives it too (alerts are system events, not echoes).
3. Schedules a background FCM multicast push (see below) so offline or backgrounded
   riders are notified.

Both the WebSocket location path and the batch ingestion path call the same
`evaluate_idle_for_member` service, which returns an `AlertDispatchResult`. Only
`created=True` triggers a broadcast/push; `deduped=True` or `merged=True` are
persisted updates only.

### Last-known-positions endpoint (AD-8)

`GET /api/v1/rooms/{room_id}/locations/latest` returns one newest sample per member:

```json
[
  {
    "member_id": "550e8400-e29b-41d4-a716-446655440000",
    "display_name": "Asha",
    "role": "organizer",
    "latitude": 15.2993,
    "longitude": 74.1240,
    "motion_state": "still",
    "accuracy_m": 4.5,
    "heading": 180.0,
    "recorded_at": "2026-11-30T10:05:00+00:00",
    "received_at": "2026-11-30T10:05:01+00:00"
  }
]
```

Members with zero location samples are intentionally omitted (presence is a separate
endpoint). The query uses Postgres `DISTINCT ON (member_id) ORDER BY recorded_at DESC, id DESC`
backed by a composite index `(member_id, recorded_at DESC)`, so out-of-order batch
uploads still resolve to the true newest device position.

### Device token registration (AD-9)

Room members register their FCM/APNs tokens:

```http
POST /api/v1/rooms/{room_id}/devices
Authorization: Bearer <user-or-guest-jwt>
Content-Type: application/json

{"token": "fcm-token-xyz", "platform": "android"}
```

* **Member-only** — the caller's member row in the room is the token owner.
* **UPSERT** on `(member_id, token)` — re-registering the same token refreshes
  `last_seen_at` and updates the platform.
* `DELETE /api/v1/rooms/{room_id}/devices/{device_id}` removes one of the caller's
  own tokens (204).
* Tokens are deleted when the room closes (organizer) or expires (background task).
  No push identifier survives a room.

Supported platforms: `android`, `ios`, `web` (validated by a CHECK constraint).

### FCM push dispatch (AD-6 / AD-7)

`app/services/notifications.py` provides:

* `FcmNotificationDispatcher` — resolves recipients and sends a **data-only** multicast
  through Firebase Cloud Messaging.
* `CompositeNotificationDispatcher` — fans out to logging + FCM.
* `build_dispatcher` — config-driven selection; the app boots and tests pass with
  FCM disabled and no credentials.

**Recipient resolution (AD-6):** all room members with a token, minus the triggering
member, minus members currently connected over WebSocket (they already received the
WS alert). One push per alert row per recipient device.

**Payload (data-only, no raw coordinates):**
```json
{
  "room_id": "...", "alert_id": "...", "alert_type": "idle",
  "member_ids": "[\"...\", \"...\"]"
}
```

**Provider failures:** `UNREGISTERED` and `INVALID_ARGUMENT` delete the offending
`DeviceToken` row; all other errors are logged and swallowed. The dispatch runs as
an `asyncio.create_task` background task, never inline on the WS receive path.

**Config (AD-7):**

| Setting | Default | Purpose |
|---|---|---|
| `FCM_ENABLED` | `false` | Master switch; `true` + credentials → composite (logging + FCM), else logging only |
| `FCM_PROJECT_ID` | — | Optional Firebase project override |
| `FCM_SERVICE_ACCOUNT_JSON` | — | SecretStr; masked in logs/repr |
| `FCM_CREDENTIALS_PATH` | — | Alternative: path to the service-account JSON file |

`firebase-admin` is synchronous, so every call is offloaded via `asyncio.to_thread`.

### HTTPS & production transport safety (AD-10)

| Setting | Default | Notes |
|---|---|---|
| `PUBLIC_BASE_URL` | `http://127.0.0.1:8000` | **Must use `https://` in `staging`/`production`** (boot guard) |
| `ALLOWED_HOSTS` | `["localhost", "127.0.0.1", "testserver"]` | Enforced by `TrustedHostMiddleware` |

**Middleware added in `create_app`:**

* `TrustedHostMiddleware` with `ALLOWED_HOSTS` — rejects requests with unknown `Host`
  headers (400).
* Security headers on every response:
  * `X-Content-Type-Options: nosniff` (always)
  * `Referrer-Policy: no-referrer` (always)
  * `Strict-Transport-Security: max-age=31536000; includeSubDomains` (only when
    `environment != "local"`)

**Deployment notes (no hosting/proxy setup is performed by this repo):**

* Run uvicorn with `--proxy-headers --forwarded-allow-ips="*"` behind a reverse proxy
  so the app sees the original `Host`/`X-Forwarded-*` headers.
* Terminate TLS at the proxy; the app only sees `http://` internally but validates
  `PUBLIC_BASE_URL` is `https://` in staging/production.
* WebSocket clients must connect via `wss://` (the proxy upgrades `ws://` → `wss://`).
* The invite links built by `Settings.invite_url(code)` use `PUBLIC_BASE_URL` and are
  what riders share.

## Data model

| Table | Notes |
|---|---|
| `users` | UUID PK, unique email, argon2id `password_hash`, timestamps |
| `rooms` | UUID PK, unique 8-char invite `code`, `organizer_id`, `expires_at` (TTL), `closed_at` |
| `members` | user members (`user_id`, nullable) and guests (`guest_id`); `role` is `organizer`/`leader`/`sweeper`/`member`; the room creator gets a `role="organizer"` row; partial unique index per room/user, unique per room/guest |
| `device_tokens` | UUID PK, `member_id` FK CASCADE, `token` TEXT NOT NULL, `platform` CHECK (`android`/`ios`/`web`), `created_at`/`last_seen_at`, unique on `(member_id, token)`, index on `token` |
| `status_events` | type check constraint, `sent_at`/`expires_at` |
| `location_samples` | BIGSERIAL PK, lat/lng doubles, derived `geom geography(Point,4326)` NOT NULL with GIST index, `motion_state` TEXT NOT NULL default `unknown` with CHECK (`still`/`in_vehicle`/`moving`/`unknown`), `accuracy_m`, `heading`, `recorded_at`/`received_at` (AD-4, AD-5) |
| `routes` | UUID PK, `room_id`, name, `geom geography(LineString,4326)` NOT NULL with GIST index, `point_count`, `created_at` |
| `alerts` | UUID PK, `room_id`, triggering `member_id`, `type` (currently `idle`), latitude/longitude, `member_ids` UUID array (aggregation), `created_at`, `resolved_at` |

`motion_state` is stored on `LocationSample` (AD-5) and supplied by the device via
activity recognition; `unknown` is the fallback. `LocationSample.geom` is backfilled from
lat/lng and maintained by the `location_samples_sync_geom` trigger (AD-4).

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
│   ├── models/              # User, Room, Member, StatusEvent, LocationSample, Route, Alert
│   ├── schemas/             # Pydantic v2 DTOs
│   ├── services/            # auth, rooms, statuses, locations, routes, alerts, roles, expiry
│   ├── repositories/        # all SQLAlchemy queries (incl. PostGIS progress/gaps)
│   ├── realtime/            # Phase 3: connection_manager, pubsub, presence
│   ├── domain/              # Phase 4: idle_detection, alerts, routes (pure logic)
│   └── tasks/               # Phase 4: room_expiry background loop
├── alembic/                 # async migrations; 01cb55138489 adds PostGIS/Route/Alert
├── scripts/                 # export_openapi.py, gen_sdk.sh, smoke_test.py
├── tests/                   # 106 tests, isolated convoy_test database
├── Dockerfile               # API image (uv, uvicorn, healthcheck)
├── docker-compose.yml       # postgis + redis + api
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
uv run alembic check
```

Tests need the containers running. The suite creates the `convoy_test` database and its
schema automatically, truncates tables before every test, and uses Redis logical database 15.

### Live end-to-end smoke test

The unit/integration suite uses an isolated database. To verify the real running server
(including Redis fan-out and PostGIS), start the stack and run:

```bash
uv run uvicorn app.main:app --reload          # or: podman compose up -d --build

uv run python scripts/smoke_test.py           # 21 checks against :8000
uv run python scripts/smoke_test.py --base-url http://127.0.0.1:8000
```

It registers a throwaway organizer, creates a room, joins a guest, assigns a role,
sends a status, uploads an offline batch (and confirms a 422 for a future timestamp),
persists an idle alert, imports a GPX route, checks `ST_LineLocatePoint` progress and
`ST_LineSubstring` gaps, verifies presence, exchanges WebSocket frames between two
clients, and inspects the database for the alert row plus the PostGIS `POINT`/`LINESTRING`
geometries. Every check prints `PASS`/`FAIL`; exit code 0 means all passed. The script
deletes its room at the end.

## Architecture decisions

| AD | Status in Phase 4 |
|---|---|
| AD-1 JWT everywhere; guests are room-scoped | Implemented: user/guest JWTs, unified `Principal`, nullable `Member.user_id`, guest tokens capped by room expiry; WS handshake validates the same principal. |
| AD-2 Google Maps + static demo | `GOOGLE_MAPS_API_KEY` / CORS settings ready; demo page is a later delivery step. |
| AD-3 Room lifetime is TTL-driven | `Room.expires_at` from configurable TTL; the lifespan expiry loop closes expired rooms, wipes locations, and publishes `room_expired`; presence remains separate in Redis with a stale threshold. |
| AD-4 PostGIS image now, geo columns in Phase 4 | `postgis/postgis:17-3.5`; `CREATE EXTENSION postgis`, derived `LocationSample.geom`, `Route.geom`, GIST indexes, and the sync trigger are in migration `01cb55138489`; progress/gaps use `ST_LineLocatePoint` / `ST_LineSubstring`. |
| AD-5 `motion_state` from Phase 3 | `LocationSample.motion_state` is TEXT NOT NULL default `unknown` with a CHECK (`still`/`in_vehicle`/`moving`/`unknown`); the WS message and batch upload accept it, default to `unknown`, and reject invalid values. |

## Phase roadmap

- [x] Phase 1 — Foundation & Skeleton
- [x] Phase 2 — Core Domain & API Contract
- [x] Phase 3 — Realtime Layer
- [x] Phase 4 — Intelligence & Delivery
- [x] Phase 5 — Server Readiness for Real Phones
