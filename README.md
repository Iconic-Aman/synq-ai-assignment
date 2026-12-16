# Procurement Evidence Service

Multi-tenant FastAPI service backed by Neon Postgres for ingesting supplier-document events and answering `"What are the payment terms?"` with exact citations.

## Endpoints

- `GET /healthz` — Liveness check (`{"status": "ok"}`).
- `GET /readyz` — Readiness check; verifies Neon DB connectivity and core tables.
- `POST /events` — Ingests one supplier-document event (`feed` role only).
- `POST /answers` — Answers `"What are the payment terms?"` (`operations` / `finance` roles only).
- `GET /api/docs` — Interactive Swagger UI.

## Setup (Clean Checkout)

1. Install dependencies with `uv`:
   ```powershell
   uv sync
   ```
2. Configure `.env` (never commit secrets):
   - `DATABASE_URL_POOLED` — Neon pooled Postgres URL
   - `BASE_URL` — API base URL for `scripts/replay.py` (local or deployed)
   - `TEST_DATABASE_URL` — Real Postgres URL for `pytest` (local Docker or Neon branch)
3. Apply [migrations/001_init.sql](migrations/001_init.sql) to your Postgres database, then verify connection:
   ```powershell
   uv run python -m scripts.test_db
   ```
4. Seed demo credentials (prints raw tokens once; stores SHA-256 hashes only):
   ```powershell
   uv run python -m scripts.seed
   ```
   Add `alder_feed` and `birch_feed` tokens to `.env` before running `replay.py`.

## Run Locally

```powershell
uv run uvicorn app.main:app --reload
```

Or with Docker Compose:

```powershell
docker compose up --build
```

## Replay Fixture Events

```powershell
uv run python -m scripts.replay events.jsonl
```

Lines 1–11 return `200` (`applied`, `stale`, `retry`, `duplicate_revision`); line 12 (`evt-010`) intentionally returns `409` (`conflict`).

## Run Tests

```powershell
uv run pytest
```

Requires `TEST_DATABASE_URL` pointing to a real Postgres database (local `docker compose up -d db` or a disposable Neon branch).

## Trade-offs & Limitations

- **Concurrency & Idempotency:** Uses `pg_advisory_xact_lock` per `(company, document_id)` and `ON CONFLICT DO NOTHING` on `(company, event_id)`. Safe with Neon's pooler, but updates to the same document serialize and the `events` table grows append-only.
- **Fixed question only:** `POST /answers` only supports `"What are the payment terms?"` and exact `Payment terms: net N days.` lines.
- **No token rotation or rate limiting:** Tokens are managed via `scripts/seed.py` / DB only, with no `/answers` audit table or rate limits yet.
