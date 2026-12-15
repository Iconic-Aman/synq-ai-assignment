# Procurement Evidence Service — Design & Architecture

> Synq AI FDE exercise. Supplier-document feed + "What are the payment terms?" answer API. Deterministic, multi-tenant, evidence-first. No LLM, no RAG.

---

## 1. High-Level Architecture

```mermaid
graph TB
    subgraph CLIENT["🖥️ Callers"]
        FEED["Feed Sender\nreplay.py / upstream"]
        READER["Reader\ncurl / CLI"]
    end

    subgraph GATEWAY["🌐 API Gateway — FastAPI"]
        EV["POST /events\nfeed role only"]
        ANS["POST /answers\nreader roles only"]
        HEALTH["GET /healthz\nGET /readyz"]
    end

    subgraph AUTH["🔐 Auth"]
        TOK["Bearer Token\nsha256 lookup"]
        CRED["api_credentials\ncompany + role"]
        TOK --> CRED
    end

    subgraph CORE["⚙️ Core Logic"]
        VAL["Pydantic v2\nstrict validation"]
        ING["ingest.py\nOne transaction"]
        LOCK["Advisory xact lock\nper company + document"]
        ANSW["answers.py\nSQL filter + regex"]
        ING --> LOCK
    end

    subgraph DATA["🗄️ Data Layer — Neon Postgres"]
        EVT["events\nappend-only log"]
        REV["document_revisions\nfirst content per revision"]
        DOC["documents\ncurrent state only"]
        CREDT["api_credentials"]
    end

    subgraph INFRA["🐳 Infra"]
        DOCKER["Docker\nnon-root image"]
        HOST["Render / Fly.io\nSandbox host"]
        POOL["Neon Pooled URL\napp runtime"]
        DIRECT["Neon Direct URL\nmigrations only"]
        BRANCH["Neon Branch\nmigration rehearsal"]
    end

    FEED -->|"Bearer token"| EV
    READER -->|"Bearer token"| ANS
    GATEWAY --> AUTH
    EV --> VAL
    VAL --> ING
    ANS --> ANSW
    ING --> EVT
    ING --> REV
    ING --> DOC
    ANSW --> DOC
    CRED --> CREDT
    INFRA -.->|"hosts"| GATEWAY
    POOL -.->|"app connections"| DATA
    DIRECT -.->|"DDL / migrate.py"| DATA
    BRANCH -.->|"rehearsal"| DATA
```


---

## 2. Data Flow

### 2.1 Ingest — `POST /events`

```mermaid
sequenceDiagram
    actor Feed as Feed Sender
    participant API as FastAPI
    participant Auth as Auth
    participant Ingest as ingest.py
    participant DB as Neon Postgres

    Feed->>API: POST /events (one JSON event)
    API->>Auth: Bearer token
    Auth->>DB: lookup token_hash
    DB-->>Auth: company_id + role
    Auth-->>API: role must be feed (else 401/403)
    API->>API: Validate body (extra=forbid, else 422)
    API->>Ingest: ingest(company_id, event)
    Ingest->>DB: BEGIN
    Ingest->>DB: pg_advisory_xact_lock(company + document)
    Ingest->>DB: INSERT event ON CONFLICT DO NOTHING
    alt event_id already exists
        Ingest->>DB: compare payload_hash
        DB-->>Ingest: same → retry / different → 409
    else new event_id
        Ingest->>DB: check document_revisions for (doc, revision)
        alt revision seen before
            DB-->>Ingest: same business_hash → duplicate_revision / different → 409
        else new revision
            Ingest->>DB: INSERT document_revisions
            Ingest->>DB: compare with documents.current_revision
            DB-->>Ingest: higher → applied (write state) / lower → stale
        end
    end
    Ingest->>DB: save event status + COMMIT
    API-->>Feed: 200 + status (or 409)
```

### 2.2 Answer — `POST /answers`

```mermaid
sequenceDiagram
    actor Reader
    participant API as FastAPI
    participant Auth as Auth
    participant Ans as answers.py
    participant DB as Neon Postgres

    Reader->>API: POST /answers {supplier, question}
    API->>Auth: Bearer token
    Auth-->>API: company_id + role (feed → 403)
    API->>API: question must equal "what are the payment terms?" (else 422)
    API->>Ans: answer(company_id, role, supplier)
    Ans->>DB: SELECT latest active docs WHERE company, supplier_norm, visibility allowed
    DB-->>Ans: rows (document_id, revision, excerpt)
    Ans->>Ans: regex each line: Payment terms: net N days.
    alt no valid lines
        Ans-->>Reader: insufficient_evidence, citations []
    else all values equal
        Ans-->>Reader: answered + net_days + citations
    else values differ
        Ans-->>Reader: conflicting_evidence + citations, no net_days
    end
```

---

## 3. Directory Structure

```
procurement-evidence/
├── app/
│   ├── main.py              # FastAPI app, routes, health endpoints
│   ├── config.py            # env vars only, no secrets in code
│   ├── db.py                # psycopg pool (pooled URL)
│   ├── auth.py              # token → (company_id, role)
│   ├── schemas.py           # Pydantic request/response models
│   ├── ingest.py            # the events transaction
│   ├── answers.py           # SQL query + regex + decision
│   └── logging_setup.py     # safe logs: no tokens, excerpts, supplier names
│
├── migrations/              # versioned plain SQL
│   ├── 001_init.sql
│   └── 002_indexes.sql
│
├── scripts/
│   ├── migrate.py           # applies migrations (direct URL)
│   ├── seed.py              # companies + demo credentials (printed once)
│   ├── replay.py            # replays events.jsonl, one line per request
│   └── smoke.py             # proves the deployed app can read Neon
│
├── fixtures/
│   └── events.jsonl
│
├── tests/
│   ├── conftest.py          # real Postgres, fresh schema per run
│   ├── test_ordering.py
│   ├── test_retries_conflicts.py
│   ├── test_isolation.py
│   ├── test_answers.py
│   └── test_concurrency.py
│
├── Dockerfile
├── docker-compose.yml       # app + local Postgres
├── requirements.txt         # pinned versions
├── .env.example             # variable names only
├── README.md
├── OPERATIONS.md
└── design.md
```

---

## 4. Tech Stack Reference

### Layer 1 — API & Validation

| Tech                  | Role                                          | Notes                   |
| --------------------- | --------------------------------------------- | ----------------------- |
| **FastAPI** ✓  | REST API — `/events`, `/answers`, health | Alt: Flask, Litestar    |
| **Pydantic v2** | Strict request models, `extra="forbid"`     | Rejects unknown fields  |
| **Uvicorn**     | ASGI server in the container                  | Alt: Gunicorn + workers |

### Layer 2 — Database & Migrations

| Tech                               | Role                                       | Notes                      |
| ---------------------------------- | ------------------------------------------ | -------------------------- |
| **Neon Postgres** ✓         | Deployed database                          | Required by the task       |
| **Local Postgres (Docker)**  | Repeatable tests and dev                   | Same major version as Neon |
| **psycopg 3 + psycopg_pool** | Driver with real transactions              | Alt: asyncpg               |
| **Plain SQL migrations**     | `migrations/NNN_name.sql` + small runner | Alt: Alembic               |

### Layer 3 — Ingest Engine

> ⚠️ **Hardest layer.** Correctness under duplicates, retries, out-of-order events, withdrawals and concurrent requests. One transaction per event, one lock per document.

| Tech                                            | Role                                          | Notes                           |
| ----------------------------------------------- | --------------------------------------------- | ------------------------------- |
| **`pg_advisory_xact_lock`** ✓          | Serialize writes per document                 | Transaction-scoped, pooler-safe |
| **`INSERT ... ON CONFLICT DO NOTHING`** | Atomic event-ID dedupe                        | PK `(company_id, event_id)`   |
| **Canonical JSON hash**                   | Retry vs conflict detection                   | Sorted keys, sha256             |
| **`document_revisions` table**          | Detect conflicting revisions, even stale ones | First content wins              |

### Layer 4 — Answer Engine

| Tech                          | Role                                            | Notes                       |
| ----------------------------- | ----------------------------------------------- | --------------------------- |
| **One fixed SQL query** | Company + supplier + visibility + active filter | Filter in SQL, not Python   |
| **Python `re`**       | Find `Payment terms: net N days.` lines       | Exact full-line match       |
| **Decision function**   | answered / insufficient / conflicting           | Pure function, easy to test |

### Layer 5 — Auth & Secrets

| Tech                                | Role                         | Notes                                        |
| ----------------------------------- | ---------------------------- | -------------------------------------------- |
| **Random tokens + sha256**    | Credential storage           | High-entropy, fast hash is fine              |
| **`api_credentials` table** | Token hash → company + role | Roles: `feed`, `operations`, `finance` |
| **Host secret manager**       | DB URLs and runtime secrets  | Never in repo, README, logs                  |

### Layer 6 — Infra & Deployment

| Tech                       | Role                    | Notes                               |
| -------------------------- | ----------------------- | ----------------------------------- |
| **Docker + Compose** | Container, local run    | Multi-stage, non-root               |
| **Render / Fly.io**  | Sandbox host            | Any container host works            |
| **Neon pooled URL**  | App runtime connections | PgBouncer transaction mode          |
| **Neon direct URL**  | Migrations only         | DDL outside the pooler              |
| **Neon branches**    | Migration rehearsal     | Create → migrate → test → delete |

### Layer 7 — Testing

| Tech                             | Role             | Notes                     |
| -------------------------------- | ---------------- | ------------------------- |
| **pytest**                 | Test runner      | Real Postgres, no mocks   |
| **httpx / TestClient**     | Call the API     | Alt: requests             |
| **`ThreadPoolExecutor`** | Concurrency test | Separate real connections |

---

## 5. Database Schema (Core Tables)

```sql
-- Tenants
companies (id UUID PK, name UNIQUE)

-- Credentials (token is never stored, only its hash)
api_credentials (
  id, company_id FK, role,        -- feed | operations | finance
  label,                           -- alder_feed, birch_finance ...
  token_hash UNIQUE, revoked_at
)

-- Event log (append-only, every accepted event)
events (
  company_id, event_id,            -- PK (company_id, event_id)
  document_id, revision, operation,
  payload_hash,                    -- sha256 of canonical full payload
  payload JSONB,
  status,                          -- applied | stale | duplicate_revision
  received_at
)

-- First business content seen for each revision
document_revisions (
  company_id, document_id, revision,   -- PK of all three
  business_hash,                       -- operation, supplier, visibility, excerpt
  first_event_id
)

-- Current state only (what /answers reads)
documents (
  company_id, document_id,             -- PK (company_id, document_id)
  current_revision,
  state,                               -- active | withdrawn (withdraw marker)
  supplier, supplier_norm,             -- supplier_norm = lower(btrim(supplier))
  visibility,                          -- operations | finance
  excerpt,
  updated_at
)

-- Index
-- documents (company_id, supplier_norm) WHERE state = 'active'
-- CHECK revision > 0, visibility IN (...), state IN (...)
```

---

## 6. Core Logic Design

### 6.1 Ingest decision order

The order of checks matters. Conflicts must be checked **before** the stale check, otherwise a stale event with different content would wrongly return `stale`.

```python
# app/ingest.py
def ingest(conn, company_id, ev):
    with conn.transaction():                       # BEGIN ... COMMIT / ROLLBACK
        lock_document(conn, company_id, ev.document_id)   # pg_advisory_xact_lock

        inserted = insert_event_or_none(conn, company_id, ev)   # ON CONFLICT DO NOTHING
        if inserted is None:
            old = get_event(conn, company_id, ev.event_id)
            if old.payload_hash == ev.payload_hash:
                return Result("retry", 200)        # same ID, same payload
            raise Conflict()                       # rolls back, 409

        seen = get_revision(conn, company_id, ev.document_id, ev.revision)
        if seen:
            if seen.business_hash == ev.business_hash:
                set_status(conn, ev, "duplicate_revision")
                return Result("duplicate_revision", 200)
            raise Conflict()                       # same revision, different content

        add_revision(conn, company_id, ev)
        cur = get_document(conn, company_id, ev.document_id)
        if cur is None or ev.revision > cur.current_revision:
            write_state(conn, company_id, ev)      # upsert or withdraw marker
            set_status(conn, ev, "applied")
            return Result("applied", 200)

        set_status(conn, ev, "stale")              # older revision, state untouched
        return Result("stale", 200)
```

### 6.2 Ingest result table

| Case                                                            | HTTP | `status`             |
| --------------------------------------------------------------- | ---- | ---------------------- |
| New highest revision (upsert or withdraw)                       | 200  | `applied`            |
| Older revision                                                  | 200  | `stale`              |
| Same `event_id`, same payload (any key order)                 | 200  | `retry`              |
| New `event_id`, same doc + revision + business fields         | 200  | `duplicate_revision` |
| Same `event_id`, changed payload                              | 409  | `conflict`           |
| Same doc + revision, different business fields                  | 409  | `conflict`           |
| Malformed body / unknown field / bad visibility / revision ≤ 0 | 422  | `invalid`            |
| Missing or bad token                                            | 401  | —                     |
| Reader credential on `/events`                                | 403  | —                     |

### 6.3 Answer logic

```python
# app/answers.py
TERM = re.compile(r"^Payment terms: net ([1-9][0-9]*) days\.$")

def decide(rows):
    hits = []                                   # (document_id, revision, line, days)
    for doc_id, rev, excerpt in rows:           # rows already filtered in SQL
        for line in excerpt.replace("\r", "").split("\n"):
            m = TERM.match(line)
            if m:
                hits.append((doc_id, rev, line, int(m.group(1))))

    if not hits:
        return {"status": "insufficient_evidence", "citations": []}
    days = {h[3] for h in hits}
    cites = [{"document_id": d, "revision": r, "line": l} for d, r, l, _ in hits]
    if len(days) == 1:
        return {"status": "answered", "net_days": days.pop(), "citations": cites}
    return {"status": "conflicting_evidence", "citations": cites}
```

Fixed rules:

- A valid term is an exact full line. `N` is an integer ≥ 1, no leading zeros.
- Several valid lines in one excerpt all count. Disagreement means `conflicting_evidence`.
- Unknown supplier and "only hidden evidence" return the same body and status (`200`, `insufficient_evidence`).
- A newer revision replaces only its own document.

---

## 7. Phased Implementation Plan

> ⚠️ **Deployment is NOT a final phase.** The skeleton ships to the sandbox in Phase 1. Each phase adds to the live service.

### Phase 1 — Foundation & Deploy Skeleton (0:00–0:45)

**Goal:** Repo, database, auth, live health check

- [ ] Repo, `requirements.txt` (pinned), `.gitignore`, `.env.example`
- [ ] Dockerfile + `docker-compose.yml` (app + local Postgres)
- [ ] `001_init.sql` + `migrate.py` (direct URL)
- [ ] `seed.py`: 2 companies, 2 feed identities, 4 readers
- [ ] `auth.py`: token → `(company_id, role)`
- [ ] `/healthz` + `/readyz`
- [ ] Neon project + deploy skeleton to sandbox

**Deliverable:** `/readyz` returns 200 on the deployed sandbox, reading Neon.

---

### Phase 2 — Ingest (0:45–2:00)

**Goal:** `POST /events` is correct and atomic

- [ ] `schemas.py` strict validation
- [ ] `ingest.py` transaction: lock → event insert → revision check → apply/stale
- [ ] Withdraw marker + restore by higher upsert
- [ ] Tests: ordering, retries, conflicts, malformed input

**Deliverable:** All ingest statuses return correctly; bad input changes nothing.

---

### Phase 3 — Answers (2:00–2:45)

**Goal:** `POST /answers` returns evidence or refuses

- [ ] Fixed SQL query with company, supplier, active, visibility filters
- [ ] Regex + `decide()` function
- [ ] Same response for unknown supplier and hidden-only evidence
- [ ] Tests: isolation, role, no fallback, conflict, cross-document

**Deliverable:** Ops and finance readers get correct answers per company.

---

### Phase 4 — Concurrency & Replay (2:45–3:15)

**Goal:** Prove the race guarantees

- [ ] Concurrency test: 20 threads, one document, revisions 1..20 shuffled
- [ ] Concurrency test: 10 threads, same `event_id`
- [ ] Concurrency test: 2 threads, same revision, different content
- [ ] `replay.py` with feed label → credential mapping, continues past expected errors

**Deliverable:** Fixture replay runs; last Alder event returns the intentional `409`.

---

### Phase 5 — Deploy, Rehearsal & Docs (3:15–4:00)

**Goal:** Reviewer can run and verify everything

- [ ] Migration rehearsal on a disposable Neon branch
- [ ] `smoke.py` against the deployed service
- [ ] Replay fixtures on the sandbox
- [ ] README (setup, CLI examples, fallback if demo is offline)
- [ ] OPERATIONS.md (readiness, diagnosis, customer verification, gaps)
- [ ] AI-use disclosure

**Deliverable:** Clean checkout → running service → tests pass → live demo works.

---

## 8. Key Design Decisions

| Decision              | Choice                                                      | Why                                                              |
| --------------------- | ----------------------------------------------------------- | ---------------------------------------------------------------- |
| Answer approach       | Deterministic SQL + regex                                   | Fixed question, exact citation, no LLM needed                    |
| Concurrency control   | `pg_advisory_xact_lock` per document                      | Highest revision wins under races; works with pooler             |
| Event dedupe          | `ON CONFLICT DO NOTHING` on `(company_id, event_id)`    | Safe even when two requests share an event ID                    |
| Conflicting revisions | Separate `document_revisions` table                       | Catches "same revision, different content" even if stale         |
| Current state         | `documents` holds latest only                             | No fallback to older revisions is possible                       |
| Withdraw              | Row with `state = 'withdrawn'` + revision                 | Marker blocks delayed old events                                 |
| Retry detection       | Canonical JSON hash of full payload                         | Key order does not matter                                        |
| Tenant isolation      | `company_id` from credential, first in every PK and query | Client cannot pick a company                                     |
| Visibility            | Filter in SQL                                               | Hidden rows never reach Python, responses or logs                |
| No-leak response      | Same body for "no supplier" and "hidden only"               | Restricted data existence is not revealed                        |
| Credentials           | Random tokens, sha256 stored                                | Secrets never in DB, repo or logs                                |
| DB driver             | psycopg 3                                                   | Real transactions, good Neon support                             |
| Migrations            | Plain SQL + small runner                                    | Simple to explain and change live                                |
| Neon connections      | App → pooled, migrations → direct                         | Pooler for many short requests, direct for DDL                   |
| Session state         | None used                                                   | Only one transaction + xact-scoped lock; prepared statements off |

---

## 9. Recommended Build Order

> 🚀 **Deploy-first principle:** Phase 1 ships a live `/readyz` that reads Neon. Every later phase is deployed incrementally. No big-bang launch at hour 4.

```
Step 1 → Repo + Docker + local Postgres  →  Step 2 → Migrations + seed
       →  Step 3 → Auth + /readyz        →  Deploy to sandbox (Neon)
       →  Step 4 → POST /events          →  Tests  →  Deploy
       →  Step 5 → POST /answers         →  Tests  →  Deploy
       →  Step 6 → Concurrency tests     →  Step 7 → replay.py
       →  Step 8 → Neon branch rehearsal →  smoke.py
       →  Step 9 → README + OPERATIONS.md + AI disclosure
```

**Setup commands (clean checkout)**

```bash
docker compose up -d db
python scripts/migrate.py            # uses DATABASE_URL_DIRECT
python scripts/seed.py               # prints demo tokens once
uvicorn app.main:app
python scripts/replay.py fixtures/events.jsonl
pytest
```

---

## 10. Database Schema Design

```mermaid
erDiagram
    COMPANIES ||--o{ API_CREDENTIALS : has
    COMPANIES ||--o{ EVENTS : owns
    COMPANIES ||--o{ DOCUMENTS : owns
    DOCUMENTS ||--o{ DOCUMENT_REVISIONS : "tracks revisions seen"
    DOCUMENTS ||--o{ EVENTS : "changed by"

    COMPANIES {
        uuid id PK
        string name UK
    }

    API_CREDENTIALS {
        uuid id PK
        uuid company_id FK
        string role "feed|operations|finance"
        string label "alder_feed, birch_finance"
        string token_hash UK
        datetime revoked_at
    }

    EVENTS {
        uuid company_id PK
        string event_id PK
        string document_id
        int revision
        string operation "upsert|withdraw"
        string payload_hash
        jsonb payload
        string status "applied|stale|duplicate_revision"
        datetime received_at
    }

    DOCUMENT_REVISIONS {
        uuid company_id PK
        string document_id PK
        int revision PK
        string business_hash
        string first_event_id
    }

    DOCUMENTS {
        uuid company_id PK
        string document_id PK
        int current_revision
        string state "active|withdrawn"
        string supplier
        string supplier_norm
        string visibility "operations|finance"
        text excerpt
        datetime updated_at
    }
```

---

## 11. Testing Plan

All tests run on real Postgres (docker-compose or a Neon branch). No in-memory mocks.

| Test                                                                               | What it proves                                            |
| ---------------------------------------------------------------------------------- | --------------------------------------------------------- |
| Withdraw at rev 5, then stale upsert at rev 4                                      | Stays withdrawn; status `stale`                         |
| Withdraw at rev 5, then upsert at rev 6                                            | Document is restored                                      |
| Same `event_id` + same payload, different key order                              | `retry`, state unchanged                                |
| Same `event_id` + changed payload                                                | `409`                                                   |
| New `event_id`, same doc + revision + same fields                                | `duplicate_revision`                                    |
| New `event_id`, same doc + revision + different fields, including stale revision | `409`                                                   |
| Malformed body, unknown field, bad visibility, revision 0                          | `4xx`, no rows changed                                  |
| Alder and Birch with same document ID and supplier                                 | Answers never mix                                         |
| Operations reader asks about finance-only evidence                                 | Same response as unknown supplier                         |
| Reader token on `/events`                                                        | `403`                                                   |
| Latest revision finance-only, older one operations                                 | No fallback; ops gets `insufficient_evidence`           |
| Two documents: net 30 and net 45                                                   | `conflicting_evidence`, no `net_days`                 |
| Newer revision of doc A                                                            | Does not change doc B                                     |
| **Concurrency:** 20 threads, same document, revisions 1..20 shuffled         | Final `current_revision = 20`; each event recorded once |
| **Concurrency:** 10 threads, same `event_id` and payload                   | One `applied`, rest `retry`                           |
| **Concurrency:** 2 threads, same doc + revision, different content           | One wins, one `409`                                     |
| Fixture replay                                                                     | Last Alder event returns the expected `409`             |

**Test that catches my own mistake:** the "different content at a stale revision" case. If the conflict check runs after the stale check, the event wrongly returns `stale` instead of `409`.

---

## 12. Secrets, Connections & Release Safety

| Item                    | Where it lives                                                                 |
| ----------------------- | ------------------------------------------------------------------------------ |
| `DATABASE_URL_POOLED` | Host secret manager (app runtime)                                              |
| `DATABASE_URL_DIRECT` | Host secret manager / CI (migrations only)                                     |
| Demo tokens             | Printed once by `seed.py`, saved to a gitignored file, stored only as hashes |
| `.env.example`        | Variable names only                                                            |

**Logging rules:** log request ID, company ID, role, route, status code, latency. Never log tokens, excerpts, supplier names or request bodies.

**Pooled vs direct (Neon):**

- App uses **pooled**. The design uses one transaction and a transaction-scoped advisory lock, so it does **not** depend on session state. No `SET`, no session locks, no temp tables, prepared statements off.
- Migrations use **direct**, since DDL is safer outside the pooler.

**Stopping a bad release without losing data:**

- Migrations are additive (add columns/tables, no drops), so old and new code both work.
- Roll back by redeploying the previous image. No `down` migration runs, so ingested events stay.
- If data is damaged, restore from a Neon branch or point-in-time restore.

**Migration rehearsal:** create a Neon branch → run `migrate.py` on it → run `pytest` and `smoke.py` → delete the branch.

---

## 13. Operations Note (summary for OPERATIONS.md)

- **Readiness:** `/readyz` returns 200 (DB reachable, migrations current), then run `scripts/smoke.py`.
- **Repeated errors after a deploy:** check release version and migration version, then error rate by status code. `401` = token or seed problem, `409` = real conflicts or an ordering bug, `5xx` = DB or pool. Compare with the previous release.
- **Helping the customer verify an answer:** give the citation (document ID, revision, line) and ask them to open that document at that revision. For `insufficient_evidence`, say in plain words that no visible document has a valid payment-terms line. Never say whether hidden documents exist.

**Known gaps**

- Only one question supported.
- No token rotation endpoint, only revoke in the DB.
- No pagination or rate limiting.
- No metrics dashboard.

**Next priority:** token rotation and an audit trail for `/answers` (counts only, no content).

---

## 14. AI-Assistance Disclosure (fill in at the end)

- Where AI helped: _e.g. first draft of tests, README wording_
- What I checked myself: _e.g. transaction order, concurrency results, isolation behaviour_
