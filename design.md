# Procurement Evidence Service — Design & Architecture

> This is the design document for the Procurement Evidence Service, a small backend that stores supplier documents sent by an upstream feed and answers one question, "What are the payment terms?", with the exact source line as proof. It covers the architecture, data flow, database design, core logic, deployment and testing.

```mermaid
graph TB
    subgraph CLIENT["🖥️ Callers"]
        FEED["Feed Sender"]
        READER["Reader"]
    end

    subgraph API["🌐 API — FastAPI"]
        EV["POST /events"]
        ANS["POST /answers"]
        READY["GET /readyz"]
    end

    AUTH["🔐 Auth\ntoken → company + role"]

    subgraph LOGIC["⚙️ Logic"]
        ING["Ingest\none transaction per event"]
        ANSW["Answer\nfilter + match payment line"]
    end

    subgraph DB["🗄️ Neon Postgres"]
        CRED["api_credentials"]
        EVT["events"]
        DOC["documents"]
    end

    FEED -->|"token"| EV
    READER -->|"token"| ANS
    EV --> AUTH
    ANS --> AUTH
    AUTH --> CRED
    EV --> ING
    ANS --> ANSW
    ING --> EVT
    ING --> DOC
    ANSW --> DOC
    READY -.-> DB
```

```mermaid
graph LR
    REPO["📦 Repo\nDockerfile"] -->|"build"| IMG["🐳 Container image"]
    IMG -->|"deploy"| APP["☁️ Render\nrunning app"]
    APP -->|"pooled URL"| NEON[("🗄️ Neon Postgres")]
    MIG["Migrations"] -->|"direct URL"| NEON
    MIG -.->|"rehearse first"| BR["Neon branch\ndisposable copy"]
```

## 2. Data Flow

### 2.1 Ingest — `POST /events`

```mermaid
sequenceDiagram
    actor Feed as Feed Sender
    participant API as FastAPI
    participant Ingest as ingest.py
    participant DB as Neon Postgres

    Feed->>API: POST /events (one JSON event + Bearer token)
    API->>DB: hash token, find company + role
    DB-->>API: company, role (must be feed)
    API->>API: validate body (unknown field or bad value gives 422)
    API->>Ingest: ingest(company, event)
    Ingest->>DB: BEGIN
    Ingest->>DB: advisory xact lock (company + document_id)
    Ingest->>DB: INSERT event ON CONFLICT DO NOTHING
    alt event_id already exists
        Ingest->>DB: read old event, compare all fields
        DB-->>Ingest: same fields means retry, different means 409
    else new event_id
        Ingest->>DB: find another event with same document + revision
        alt found
            DB-->>Ingest: same business fields means duplicate_revision, different means 409
        else not found
            Ingest->>DB: read documents.current_revision
            DB-->>Ingest: higher or no row means applied, lower means stale
        end
    end
    Ingest->>DB: set event status, COMMIT
    API-->>Feed: 200 + status (or 409)
```

### 2.2 Answer — `POST /answers`

```mermaid
sequenceDiagram
    actor Reader
    participant API as FastAPI
    participant Ans as answers.py
    participant DB as Neon Postgres

    Reader->>API: POST /answers (supplier, question + Bearer token)
    API->>DB: hash token, find company + role
    DB-->>API: company, role (feed role gives 403)
    API->>API: question must be the one supported question (else 422)
    API->>Ans: answer(company, role, supplier)
    Ans->>DB: SELECT active docs WHERE company, supplier, visibility allowed
    DB-->>Ans: rows (document_id, revision, excerpt)
    Ans->>Ans: match lines "Payment terms: net N days."
    alt no valid line
        Ans-->>Reader: insufficient_evidence, citations empty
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
│   ├── db.py                # env config + psycopg pool (pooled URL)
│   ├── auth.py              # token → (company, role)
│   ├── schemas.py           # Pydantic request models (extra=forbid)
│   ├── ingest.py            # the events transaction
│   └── answers.py           # SQL query + line matching + decision
│
├── migrations/              # versioned plain SQL
│   └── 001_init.sql
│
├── scripts/
│   ├── migrate.py           # applies migrations (direct URL)
│   ├── seed.py              # creates the 6 credentials, prints tokens once
│   ├── replay.py            # replays events.jsonl, one line per request
│   └── smoke.py             # proves the deployed app can read Neon
│
├── fixtures/
│   └── events.jsonl
│
├── tests/
│   ├── conftest.py          # real Postgres, fresh schema per run
│   ├── test_ingest.py       # ordering, retries, conflicts, malformed input
│   ├── test_answers.py      # answers, visibility, no fallback
│   ├── test_isolation.py    # wrong company, wrong role
│   └── test_concurrency.py  # real threads, real connections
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

| Tech                  | Role                                      | Notes                   |
| --------------------- | ----------------------------------------- | ----------------------- |
| **FastAPI** ✓  | `/events`, `/answers`, health         | Alt: Flask              |
| **Pydantic v2** | Strict request models, `extra="forbid"` | Unknown fields rejected |
| **Uvicorn**     | Server inside the container               | Alt: Gunicorn           |

### Layer 2 — Database & Migrations

| Tech                               | Role                                       | Notes                      |
| ---------------------------------- | ------------------------------------------ | -------------------------- |
| **Neon Postgres** ✓         | Deployed database                          | Required                   |
| **Local Postgres (Docker)**  | Repeatable tests                           | Same major version as Neon |
| **psycopg 3 + psycopg_pool** | Driver with real transactions              | Alt: asyncpg               |
| **Plain SQL migrations**     | `migrations/NNN_name.sql` + small runner | Alt: Alembic               |

### Layer 3 — Ingest Engine

> ⚠️ **Hardest layer.** Correct under duplicates, retries, out-of-order events, withdrawals and simultaneous requests. One transaction per event, one lock per document.

| Tech                                            | Role                                     | Notes                                                   |
| ----------------------------------------------- | ---------------------------------------- | ------------------------------------------------------- |
| **`pg_advisory_xact_lock`** ✓          | One event at a time per document         | Works even when the row does not exist yet; pooler-safe |
| **`INSERT ... ON CONFLICT DO NOTHING`** | Atomic event-ID dedupe                   | Primary key `(company, event_id)`                     |
| **Plain column comparison**               | Retry vs conflict check                  | No hashes, no JSON blobs                                |
| **Lookup in `events`**                  | Catch "same revision, different content" | Index on `(company, document_id, revision)`           |

### Layer 4 — Answer Engine

| Tech                                 | Role                                            | Notes                                  |
| ------------------------------------ | ----------------------------------------------- | -------------------------------------- |
| **One fixed SQL query**        | Company + supplier + active + visibility filter | Filter in SQL, not in Python           |
| **Python `re.fullmatch`**    | Find `Payment terms: net N days.` lines       | Exact full line, digits `[0-9]` only |
| **Pure `decide()` function** | answered / insufficient / conflicting           | Easy to unit test                      |

### Layer 5 — Auth & Secrets

| Tech                                | Role                         | Notes                                         |
| ----------------------------------- | ---------------------------- | --------------------------------------------- |
| **Random tokens + sha256**    | Credential storage           | Only the hash is in the DB                    |
| **`api_credentials` table** | token hash → company + role | 6 rows: feed, operations, finance per company |
| **Host secret manager**       | DB URLs and runtime secrets  | Never in repo, README, logs, screenshots      |

### Layer 6 — Infra & Deployment

| Tech                       | Role                 | Notes                               |
| -------------------------- | -------------------- | ----------------------------------- |
| **Docker + Compose** | Container, local run | Multi-stage, non-root               |
| **Render / Fly.io**  | Sandbox host         | Any container host works            |
| **Neon pooled URL**  | App runtime          | PgBouncer, transaction mode         |
| **Neon direct URL**  | Migrations only      | DDL outside the pooler              |
| **Neon branches**    | Migration rehearsal  | Create → migrate → test → delete |

### Layer 7 — Testing

| Tech                                       | Role             | Notes                     |
| ------------------------------------------ | ---------------- | ------------------------- |
| **pytest**                           | Test runner      | Real Postgres, no mocks   |
| **httpx / TestClient**               | API-level tests  | Alt: requests             |
| **`ThreadPoolExecutor` + barrier** | Concurrency test | Separate real connections |

---

## 5. Database Schema (Core Tables)

Only **3 tables**.

```sql
-- Who is calling (token is never stored, only its hash)
api_credentials (
  token_hash TEXT PRIMARY KEY,
  company    TEXT NOT NULL,       -- alder | birch
  role       TEXT NOT NULL,       -- feed | operations | finance
  label      TEXT NOT NULL        -- alder_feed, birch_finance ...
)

-- Diary: every accepted event, never edited except its status
events (
  company     TEXT NOT NULL,
  event_id    TEXT NOT NULL,
  document_id TEXT NOT NULL,
  revision    INT  NOT NULL CHECK (revision > 0),
  operation   TEXT NOT NULL CHECK (operation IN ('upsert','withdraw')),
  supplier    TEXT,               -- NULL on withdraw
  visibility  TEXT CHECK (visibility IN ('operations','finance')),
  excerpt     TEXT,
  status      TEXT,               -- applied | stale | duplicate_revision
  received_at TIMESTAMPTZ DEFAULT now(),
  PRIMARY KEY (company, event_id)
)
-- INDEX events (company, document_id, revision)

-- Shelf: current state only. /answers reads only this table.
documents (
  company          TEXT NOT NULL,
  document_id      TEXT NOT NULL,
  current_revision INT  NOT NULL,
  state            TEXT NOT NULL CHECK (state IN ('active','withdrawn')),
  supplier         TEXT,          -- NULL when withdrawn
  visibility       TEXT,          -- NULL when withdrawn
  excerpt          TEXT,          -- NULL when withdrawn
  updated_at       TIMESTAMPTZ DEFAULT now(),
  PRIMARY KEY (company, document_id)
)
-- INDEX documents (company, lower(btrim(supplier))) WHERE state = 'active'
```

Why composite keys: Alder and Birch both have `evt-001` and `terms-01`. `(company, event_id)` and `(company, document_id)` keep them apart.

---

## 6. Core Logic Design

### 6.1 Ingest — order of checks matters

Conflict checks run **before** the stale check. Otherwise a stale event with different content would wrongly return `stale` instead of `409`. The last Alder fixture event (`evt-010`) tests exactly this.

```python
# app/ingest.py
def ingest(conn, company, ev):
    with conn.transaction():                          # BEGIN ... COMMIT / ROLLBACK
        lock_document(conn, company, ev.document_id)  # pg_advisory_xact_lock

        # 1. Same event_id before?
        if not insert_event(conn, company, ev):       # ON CONFLICT DO NOTHING
            old = get_event(conn, company, ev.event_id)
            if same_fields(old, ev):
                return "retry"                        # 200, nothing reapplied
            raise Conflict()                          # rolls back, 409

        # 2. Same document + revision seen under another event_id?
        other = find_other_event(conn, company, ev)   # same doc + revision, different event_id
        if other:
            if same_business(other, ev):              # operation, supplier, visibility, excerpt
                status = "duplicate_revision"
            else:
                raise Conflict()                      # 409, even if the revision is stale
        else:
            # 3. Compare with the current state
            cur = get_document(conn, company, ev.document_id)
            if cur is None or ev.revision > cur.current_revision:
                write_state(conn, company, ev)        # upsert, or withdraw marker
                status = "applied"
            else:
                status = "stale"                      # documents untouched

        set_status(conn, company, ev.event_id, status)
        return status
```

`write_state` has a second safety, so an old revision can never overwrite a newer one even if something goes wrong:

```sql
INSERT INTO documents (...) VALUES (...)
ON CONFLICT (company, document_id) DO UPDATE SET ...
WHERE documents.current_revision < EXCLUDED.current_revision;
```

### 6.2 Ingest results

| Case                                                         | HTTP | `status`             |
| ------------------------------------------------------------ | ---- | ---------------------- |
| New highest revision (upsert or withdraw)                    | 200  | `applied`            |
| Older revision                                               | 200  | `stale`              |
| Same `event_id`, same fields (any key order)               | 200  | `retry`              |
| New `event_id`, same doc + revision + business fields      | 200  | `duplicate_revision` |
| Same `event_id`, changed fields                            | 409  | `conflict`           |
| Same doc + revision, different business fields               | 409  | `conflict`           |
| Malformed body, unknown field, bad visibility, revision ≤ 0 | 422  | `invalid`            |
| Missing or bad token                                         | 401  | —                     |
| Reader token on `/events`                                  | 403  | —                     |

Withdraw rules: a withdraw with no earlier document still creates a `withdrawn` row (the marker). A later higher upsert replaces it.

### 6.3 Answer logic

```sql
SELECT document_id, current_revision, excerpt
FROM documents
WHERE company = %(company)s                                  -- from the token
  AND state = 'active'
  AND lower(btrim(supplier, E' \t\r\n')) = lower(btrim(%(supplier)s, E' \t\r\n'))
  AND visibility = ANY(%(allowed)s)                          -- ops: {operations}, finance: {operations, finance}
ORDER BY document_id;
```

```python
# app/answers.py
TERM = re.compile(r"Payment terms: net ([1-9][0-9]*) days\.")

def decide(rows):
    hits = []                                  # (document_id, revision, line, days)
    for doc_id, rev, excerpt in rows:
        for line in excerpt.splitlines():
            m = TERM.fullmatch(line)
            if m:
                hits.append((doc_id, rev, line, int(m.group(1))))

    if not hits:
        return {"status": "insufficient_evidence", "citations": []}
    cites = [{"document_id": d, "revision": r, "line": l} for d, r, l, _ in hits]
    days = {h[3] for h in hits}
    if len(days) == 1:
        return {"status": "answered", "net_days": days.pop(), "citations": cites}
    return {"status": "conflicting_evidence", "citations": cites}
```

Fixed rules:

- Question check: `question.strip().lower() == "what are the payment terms?"`, else `422`.
- Valid term = exact full line, `N` ≥ 1 with no leading zeros, ASCII digits only.
- Several valid lines in one excerpt all count. Disagreement gives `conflicting_evidence`.
- Unknown supplier and "only hidden evidence" give the same body and status (`200`, `insufficient_evidence`).
- A newer revision replaces only its own document.

---

## 7. Phased Implementation Plan

> ⚠️ **Deployment is NOT a final phase.** The skeleton goes live in Phase 1. Every phase adds to the live service.

### Phase 1 — Foundation & Deploy Skeleton (0:00–0:45)

**Goal:** Repo, database, auth, live health check

- [ ] Repo, pinned `requirements.txt`, `.gitignore`, `.env.example`
- [ ] Dockerfile + `docker-compose.yml` (app + local Postgres)
- [ ] `001_init.sql` + `migrate.py` (direct URL)
- [ ] `seed.py`: 6 credentials (feed, operations, finance for Alder and Birch)
- [ ] `auth.py`: token → `(company, role)`
- [ ] `/healthz` and `/readyz`
- [ ] Neon project + deploy the skeleton to the sandbox

**Deliverable:** `/readyz` returns 200 on the deployed sandbox, reading Neon.

---

### Phase 2 — Ingest (0:45–1:45)

**Goal:** `POST /events` is correct and atomic

- [ ] `schemas.py` strict validation
- [ ] `ingest.py`: lock → event insert → revision check → apply or stale
- [ ] Withdraw marker, restore by a higher upsert
- [ ] Tests: ordering, retries, conflicts, malformed input

**Deliverable:** All statuses return correctly, bad input changes nothing.

---

### Phase 3 — Answers & Fixture Replay (1:45–2:30)

**Goal:** `POST /answers` returns evidence or refuses

- [ ] SQL query and `decide()`
- [ ] Same response for unknown supplier and hidden-only evidence
- [ ] `replay.py` (feed label → token, continues past expected errors)
- [ ] Tests: fixture expectations (section 11), isolation, roles

**Deliverable:** Replay gives the expected statuses, answers match section 11.

---

### Phase 4 — Concurrency, Deploy & Docs (2:30–4:00)

**Goal:** Prove the race guarantees, ship, document

- [ ] Concurrency tests on real Postgres
- [ ] Migration rehearsal on a disposable Neon branch
- [ ] `smoke.py` against the deployed service
- [ ] Replay fixtures on the sandbox
- [ ] README (setup, CLI examples, offline fallback), OPERATIONS.md, AI-use disclosure

**Deliverable:** Clean checkout → running service → tests pass → live demo works.

---

## 8. Key Design Decisions

| Decision              | Choice                                                          | Why                                                                |
| --------------------- | --------------------------------------------------------------- | ------------------------------------------------------------------ |
| Answer approach       | Deterministic SQL + exact line match                            | Fixed question, exact citation, no LLM needed                      |
| Tables                | 3 only: `api_credentials`, `events`, `documents`          | Smallest design that still catches every case                      |
| Concurrency           | `pg_advisory_xact_lock` per company + document                | Works even before the document row exists; pooler-safe             |
| Event dedupe          | `ON CONFLICT DO NOTHING` on `(company, event_id)`           | Safe even if two requests share an event ID                        |
| Retry vs conflict     | Compare stored columns                                          | No hashes needed; fields are fixed                                 |
| Conflicting revisions | Look up `events` by `(company, document_id, revision)`      | Remembers stale revisions without an extra table                   |
| Current state         | `documents` holds the latest only                             | No fallback to older revisions is possible                         |
| Withdraw              | `state = 'withdrawn'` row with its revision                   | Marker blocks delayed old events                                   |
| Tenant isolation      | `company` from the token, first column of every key and query | Client cannot choose a company                                     |
| Visibility            | Filtered inside SQL                                             | Hidden rows never reach Python, responses or logs                  |
| No-leak response      | Same body for "no supplier" and "hidden only"                   | Existence of restricted data is not revealed                       |
| Credentials           | Random tokens, sha256 stored                                    | Raw tokens never in DB, repo or logs                               |
| Supplier match        | `lower(btrim(...))` in SQL, on both sides                     | No extra normalized column to keep in sync                         |
| Neon connections      | App → pooled, migrations → direct                             | Pooler for short requests, direct for DDL                          |
| Session state         | None used                                                       | One transaction + transaction-scoped lock; prepared statements off |
| Isolation level       | Default READ COMMITTED                                          | The lock already serializes one document                           |

## 9. Recommended Build Order

> 🚀 **Deploy-first principle:** Phase 1 ships a live `/readyz` that reads Neon. Every later step is deployed incrementally. No big-bang launch at hour 4.

```
Step 1 → Repo + Docker + local Postgres  →  Step 2 → Migration + seed
       →  Step 3 → Auth + /readyz        →  Deploy to sandbox (Neon)
       →  Step 4 → POST /events          →  Tests  →  Deploy
       →  Step 5 → POST /answers         →  Tests  →  Deploy
       →  Step 6 → replay.py + fixture run
       →  Step 7 → Concurrency tests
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

`replay.py`: for each line, pick the token by the `feed` label (`alder_feed`, `birch_feed`), send only `event`, print line number, event_id, HTTP code and status, and **continue past errors**.

---

## 10. Database Schema Design

```mermaid
erDiagram
    API_CREDENTIALS ||--o{ EVENTS : "feed identity sends"
    DOCUMENTS ||--o{ EVENTS : "changed by"

    API_CREDENTIALS {
        string token_hash PK
        string company "alder|birch"
        string role "feed|operations|finance"
        string label "alder_feed, birch_finance"
    }

    EVENTS {
        string company PK
        string event_id PK
        string document_id
        int revision
        string operation "upsert|withdraw"
        string supplier "NULL on withdraw"
        string visibility "operations|finance"
        text excerpt
        string status "applied|stale|duplicate_revision"
        datetime received_at
    }

    DOCUMENTS {
        string company PK
        string document_id PK
        int current_revision
        string state "active|withdrawn"
        string supplier
        string visibility
        text excerpt
        datetime updated_at
    }
```

The links are logical, not foreign keys: `company` is the shared value.

---

## 11. Fixture Walkthrough (expected results)

### 11.1 Replay of `events.jsonl`

| #  | Feed  | event_id | Doc      | Rev | What happens                                        | HTTP          | `status`             |
| -- | ----- | -------- | -------- | --- | --------------------------------------------------- | ------------- | ---------------------- |
| 1  | alder | evt-001  | terms-01 | 1   | First event                                         | 200           | `applied`            |
| 2  | birch | evt-001  | terms-01 | 1   | Same IDs, other company                             | 200           | `applied`            |
| 3  | alder | evt-002  | terms-01 | 3   | Finance-only, net 45                                | 200           | `applied`            |
| 4  | alder | evt-003  | terms-01 | 2   | Arrives late                                        | 200           | `stale`              |
| 5  | alder | evt-002  | terms-01 | 3   | Same event again                                    | 200           | `retry`              |
| 6  | alder | evt-004  | terms-01 | 2   | New ID, same content as #4                          | 200           | `duplicate_revision` |
| 7  | alder | evt-005  | terms-02 | 1   | Second Kite document                                | 200           | `applied`            |
| 8  | alder | evt-006  | terms-03 | 4   | Withdraw, no earlier doc (marker)                   | 200           | `applied`            |
| 9  | alder | evt-007  | terms-03 | 3   | Upsert below the marker                             | 200           | `stale`              |
| 10 | alder | evt-008  | terms-04 | 1   | Cedar, no valid line                                | 200           | `applied`            |
| 11 | alder | evt-009  | terms-05 | 2   | Wren, finance-only                                  | 200           | `applied`            |
| 12 | alder | evt-010  | terms-01 | 2   | Same revision, different content (net 61 vs net 60) | **409** | `conflict`           |

### 11.2 Expected answers after replay

| Company | Reader                | Supplier           | Result                                                                | Why                                                           |
| ------- | --------------------- | ------------------ | --------------------------------------------------------------------- | ------------------------------------------------------------- |
| alder   | operations            | Kite Bearings      | `answered`, 30, cites terms-02 r1                                   | terms-01 latest (r3) is finance-only, no fallback to r1 or r2 |
| alder   | finance               | Kite Bearings      | `conflicting_evidence`, cites terms-01 r3 (45) and terms-02 r1 (30) | Two documents disagree, no chosen value                       |
| birch   | operations or finance | Kite Bearings      | `answered`, 90, cites terms-01 r1                                   | Birch data only                                               |
| alder   | any                   | Finch Metals       | `insufficient_evidence`                                             | terms-03 withdrawn                                            |
| alder   | any                   | Cedar Components   | `insufficient_evidence`                                             | "10 days" text is not a term line                             |
| alder   | operations            | Wren Plastics      | `insufficient_evidence`                                             | Finance-only, same as unknown supplier                        |
| alder   | finance               | Wren Plastics      | `answered`, 75, cites terms-05 r2                                   | Finance can see it                                            |
| alder   | any                   | unknown supplier   | `insufficient_evidence`                                             | Identical to the Wren operations case                         |
| birch   | any                   | Finch, Cedar, Wren | `insufficient_evidence`                                             | Those documents belong to Alder                               |

For the first row, the test must check the **citations**, not only the number. A wrong fallback to terms-01 r1 would also say 30.

---

## 12. Bottleneck Checklist

| #  | Bottleneck                                           | Where it shows up        | Handled by                                                         |
| -- | ---------------------------------------------------- | ------------------------ | ------------------------------------------------------------------ |
| 1  | Same `event_id` in two companies                   | Fixture #1 and #2        | Key `(company, event_id)`                                        |
| 2  | Same `document_id` in two companies                | Fixture #1 and #2        | Key `(company, document_id)`, `WHERE company` in every query   |
| 3  | Events out of order                                  | Fixture #3, #4           | Compare with `current_revision`                                  |
| 4  | Stale event with different content                   | Fixture #12              | Conflict check before stale check                                  |
| 5  | Duplicate revision under a new ID                    | Fixture #6               | Lookup in `events` by doc + revision                             |
| 6  | Retry                                                | Fixture #5               | `ON CONFLICT DO NOTHING` + field comparison                      |
| 7  | Withdraw with no earlier document                    | Fixture #8               | Marker row with NULL fields                                        |
| 8  | Old upsert after a withdraw                          | Fixture #9               | Marker keeps its revision                                          |
| 9  | Text that looks like a term                          | Fixture #10 ("10 days")  | Exact full-line match                                              |
| 10 | Newer finance-only revision hides older ops revision | terms-01 for operations  | `documents` holds latest only, no fallback                       |
| 11 | Two documents disagree                               | Alder finance, Kite      | `conflicting_evidence`, no value                                 |
| 12 | Hidden evidence leaks through the response           | Wren for operations      | Same body as unknown supplier                                      |
| 13 | Two events for one document at the same time         | Concurrency test         | Advisory lock + guarded `UPDATE ... WHERE current_revision <`    |
| 14 | Same `event_id` sent twice at the same time        | Concurrency test         | Primary key + `ON CONFLICT`                                      |
| 15 | Database error in the middle                         | Any request              | One transaction, rollback, safe retry                              |
| 16 | Pooled Neon connection                               | Deploy                   | No session state, transaction-scoped lock, prepared statements off |
| 17 | Neon idle suspend, slow first connection             | First request after idle | Pool timeout, connection check on checkout, `smoke.py` retries   |
| 18 | Migrations through the pooler                        | Deploy                   | Migrations use the direct URL                                      |
| 19 | Secrets leak                                         | Repo, logs, screenshots  | Env vars only, hashed tokens, log rule                             |
| 20 | Unicode digits or `\r\n` in excerpts               | Line matching            | `[0-9]`, `splitlines()`, `fullmatch`                         |
| 21 | Case and whitespace in supplier or question          | `/answers`             | `lower(btrim())` in SQL, `strip().lower()` for the question    |

---

## 13. Testing Plan

All tests run on real Postgres (docker-compose or a Neon branch). No in-memory mocks.

| Test                                                                                     | What it proves                                             |
| ---------------------------------------------------------------------------------------- | ---------------------------------------------------------- |
| Full fixture replay                                                                      | Table 11.1 statuses match, #12 is `409`                  |
| Expected answers after replay                                                            | Table 11.2 matches, including citations                    |
| Withdraw r5, then stale upsert r4                                                        | Stays withdrawn, `stale`                                 |
| Withdraw r5, then upsert r6                                                              | Document restored                                          |
| Same `event_id` + same fields, different key order                                     | `retry`, state unchanged                                 |
| Same `event_id` + changed fields                                                       | `409`                                                    |
| Same doc + revision, different content, revision already stale                           | `409` (not `stale`)                                    |
| Malformed body, unknown field, bad visibility, revision 0, supplier on withdraw          | `4xx`, no rows changed                                   |
| Reader token on `/events`, feed token on `/answers`                                  | `403`                                                    |
| Alder and Birch with same IDs                                                            | Answers never mix                                          |
| Supplier with different case and spaces, question with different case                    | Still matches                                              |
| Lines like `net 0 days`, `net 30 days` (no period), `payment terms:` in lower case | Not accepted as terms                                      |
| **Concurrency:** 20 threads, one document, revisions 1..20 shuffled                | Final `current_revision = 20`, every event recorded once |
| **Concurrency:** 10 threads, same `event_id` + fields                            | One `applied`, rest `retry`                            |
| **Concurrency:** 2 threads, same doc + revision, different content                 | One wins, one `409`                                      |

Concurrency tests use a barrier so all threads start together, each with its own real connection. The test prints the status list and the final `documents` row.

**Test that catches my own mistake:** fixture #12. If the stale check runs before the conflict check, `evt-010` returns `stale` instead of `409`.

---

## 14. Secrets, Connections & Release Safety

| Item                    | Where it lives                                                                |
| ----------------------- | ----------------------------------------------------------------------------- |
| `DATABASE_URL_POOLED` | Host secret manager (app runtime)                                             |
| `DATABASE_URL_DIRECT` | Host secret manager or CI (migrations only)                                   |
| Demo tokens             | Printed once by `seed.py`, saved to a gitignored file, DB keeps only hashes |
| `.env.example`        | Variable names only                                                           |

**Logging rule:** log request ID, company, role, route, status code, latency. Never log tokens, excerpts, supplier names or request bodies.

**Pooled vs direct (Neon):**

- App uses **pooled**. The ingest design is one transaction with a transaction-scoped lock, so it does **not** depend on session state. No `SET`, no session locks, no temp tables, prepared statements off.
- Migrations use **direct**, since DDL is safer outside the pooler.

**Stopping a bad release without losing data:**

- Migrations are additive (add, never drop), so old and new code both work.
- Roll back by redeploying the previous image. No down-migration, so ingested events stay.
- If data is damaged, restore from a Neon branch or point-in-time restore.

**Migration rehearsal:** create a Neon branch → run `migrate.py` on it → run `pytest` and `smoke.py` → delete the branch.

---

## 15. Operations Note (summary for OPERATIONS.md)

- **Readiness:** `/readyz` returns 200 (DB reachable, migration applied), then run `scripts/smoke.py`.
- **Repeated errors after a deploy:** check release and migration version, then error counts by status code. `401` = token or seed problem, `409` = real conflicts or an ordering bug, `5xx` = DB or pool. Compare with the previous release.
- **Helping the customer verify an answer:** give the citation (document ID, revision, line) and ask them to open that document at that revision. For `insufficient_evidence`, say in plain words that no visible document has a valid payment-terms line. Never say whether hidden documents exist.

**Known gaps**

- Only one question supported.
- No token rotation endpoint, only revoke in the DB.
- No pagination or rate limiting.
- Empty or whitespace-only `supplier` and `excerpt` are rejected; this is a judgment call to confirm.

**Next priority:** token rotation and an audit trail for `/answers` (counts only, no content).

---

## 16. AI-Assistance Disclosure (fill in at the end)

- Where AI helped: _e.g. first draft of tests, README wording_
- What I checked myself: _e.g. transaction order, concurrency results, fixture statuses, citations_
