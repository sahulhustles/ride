# Convoy — Never Lose a Rider on the Road

> A privacy-first, real-time group travel system that keeps long-distance riding
> groups together — with live location rooms, smart "rider fell behind" alerts,
> and one-tap status signals that survive dead zones and all-day battery drain.

---

## 1. The Problem

When 10–20 vehicles travel together over hundreds of kilometers — a motorcycle
convoy, a road trip, a large friend group — the group inevitably **fragments**.
Fuel stops, wrong turns, breakdowns, traffic lights, and toll plazas stretch the
group across many kilometers. The people at the front have no idea someone at the
back has been stationary for fifteen minutes. By the time anyone notices, the
straggler is far behind, possibly in trouble, and possibly unreachable.

Existing tools don't solve this:

- **WhatsApp Live Location** shows dots on a map, but a dot tells you nothing.
  It can't tell you that a rider has been *idle too long*, or that they've
  *fallen behind*. It dies in no-signal stretches, is capped at 8 hours, and
  drains the battery over a full day's ride.
- **Find My / Google location sharing** is built for families, not moving groups,
  and has no notion of a trip that starts and ends.
- **Nothing is built around the failure modes of group travel** — the straggler,
  the dead zone, the silent breakdown.

The result: groups lose people, and find out **late**.

## 2. The Insight

A map with dots is a commodity. What a moving group actually needs is
**awareness** — the system telling you *something is wrong* before you have to
notice it yourself. So Convoy treats the map as just a canvas, and builds the
real value on top of it: **interpreting** locations instead of merely displaying them.

## 3. The Solution

Convoy is a room-based, ephemeral live-tracking system with three layers:

**Rooms.** An organizer creates a room and shares an invite link. Members join
and see everyone's live position on a shared map. Rooms are ephemeral — they
auto-expire when the trip ends, and all location data is wiped on close. Tracking
is consent-first: you're only visible while you're actively in a room.

**The Awareness Engine.** Instead of just rendering locations, Convoy interprets them:
- **Idle-too-long alerts** — dwell-time hysteresis combined with device activity
  recognition distinguishes a red light from a breakdown, so the group is alerted
  when a rider is genuinely stuck, not merely stopped at a toll plaza.
- **One-tap status signals** — `stuck`, `wait`, `coffee break`, `restroom` —
  broadcast to the room, auto-expiring when the rider moves again, with alert
  aggregation so eight riders at the same stop produce one notification, not eight.

**The Resilience Layer.** Built for the realities of long routes: an offline-first
location pipeline (local queue, store-and-forward) that tolerates multi-minute dead
zones, last-known-position rendering with staleness indicators, and an
adaptive-sampling ride mode to minimize battery drain over 8–12 hour trips.

**Ride Coordination (Phase 2).** Shared routes via GPX import, regroup waypoints,
leader/sweeper roles, and gaps between riders measured *along the route* rather than
straight-line — because two riders 1 km apart as the crow flies can be 15 km apart
on a mountain road.

## 4. Who It's For

- Motorcycle convoys and touring groups
- Long-distance road trips with multiple vehicles
- Large friend groups traveling together
- Rally/event marshals and ride organizers (a natural B2B extension)

## 5. How It Works (User Journey)

1. The organizer creates a room and shares a link.
2. Riders tap the link, grant location once, and join. No account wall for members.
3. Everyone sees the group moving live on a shared map.
4. A rider stops for fuel and taps `coffee break` — the room sees it; it clears when they move.
5. A rider falls behind and goes idle — the system alerts the group automatically.
6. The trip ends — the organizer closes the room (or it auto-expires) and all data is wiped.

## 6. Architecture & Tech Stack

```
┌─────────────────────────────┐
│        FLUTTER APP          │
│  Clean Architecture         │
│  presentation → domain →    │
│        data layer           │
│            │                │
│     uses GENERATED SDK      │
└────────────┬────────────────┘
             │  REST (typed, from SDK)
             │  WebSocket (live locations)
             ▼
┌─────────────────────────────┐
│      FASTAPI BACKEND         │
│  routers → services → repo   │
│   auto-generates OpenAPI ────┼──► openapi-generator ──► Dart SDK
└───────┬─────────────┬────────┘
        │             │
        ▼             ▼
┌────────────┐  ┌──────────────┐
│ PostgreSQL │  │ Redis        │
│ (persist)  │  │ (realtime/   │
│ + PostGIS  │  │  presence)   │
└────────────┘  └──────────────┘
```

- **Mobile:** Flutter + Dart, Clean Architecture (domain / data / presentation)
- **Backend:** Python + FastAPI (async), SQLAlchemy 2.0 + asyncpg, Alembic migrations
- **API contract:** FastAPI auto-generates **OpenAPI** → `openapi-generator` produces a
  **typed Dart SDK** → the app gets compile-time-safe API calls. One source of truth.
- **Database:** PostgreSQL (+ PostGIS for route-gap math), Redis for realtime fan-out
- **Testing:** pytest (backend unit + integration), Flutter testing (unit, widget, integration)
- **Quality:** ruff, mypy, GitHub Actions CI

## 7. What Makes It Engineering-Strong

This is not a CRUD app with a map. The genuinely hard problems are:

1. **Reliable idle detection over noisy GPS.** GPS jitter makes a parked phone "move."
   The system uses dwell-time hysteresis + activity recognition to separate a red light
   from a breakdown — and is tested deterministically against replayed GPS traces.
2. **Battery-aware background location** on mobile OSes over 8–12 hour rides.
3. **Realtime fan-out** to large rooms over WebSockets, scaled via Redis pub/sub.
4. **Offline consistency** — store-and-forward through dead zones with correct timestamps.
5. **Route-relative gaps** using PostGIS (`ST_LineLocatePoint`), not straight-line distance.

Success is **measured**, not assumed: battery drain (%/hr in ride mode), alert latency (p95),
and false-positive rate across replayed traces.

## 8. Development Roadmap

**Backend (four phases):**
- **Phase 1 — Foundation & Skeleton:** project scaffold, config, DB, Alembic, health check.
- **Phase 2 — Core Domain & API Contract:** JWT auth, rooms/members/statuses, OpenAPI + Dart SDK.
- **Phase 3 — Realtime Layer:** WebSocket rooms, Redis fan-out, live location streaming, presence.
- **Phase 4 — Intelligence & Delivery:** idle-alert engine, offline store-and-forward, PostGIS routes, room TTL, Docker.

**Mobile:** Clean Architecture Flutter app consuming the generated SDK, live map,
status buttons, ride-mode battery sampling.

## 9. Privacy & Safety Stance

Live location of people is sensitive. Convoy is designed consent-first:
- Ephemeral rooms that auto-expire; no persistent location history.
- All data wiped on room close.
- No silent tracking — visibility only while actively in a room.
- Admin controls to remove members; no third-party data sharing.

## 10. What Success Looks Like

A finished, deployed, tested system where a demo recruiter can open a **live web map**
in 10 seconds and watch simulated riders move along a route — with idle alerts firing on
replayed traces. Backed by measured battery, latency, and accuracy numbers, and documented
with an architecture diagram and a 60-second video.

---

*Convoy isn't novel as an idea — live location sharing is a commodity. It's strong because
it solves the specific, painful failure modes of group travel that generic tools ignore:
the straggler, the dead zone, and the silent breakdown.*

order 
    Backend: alert WS broadcast + latest-positions + FCM dispatch + device-token endpoint.
    Deploy backend with TLS (real users need a reachable, secure endpoint).
    Mobile A (thin slice on a phone).
    Mobile B (background/battery/offline/reconnect/push/deep-links).
    Mobile C (compliance, signing, beta).
    Then the reviewer demo — by that point it's trivial, because the real thing already works.