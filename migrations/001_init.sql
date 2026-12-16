CREATE TABLE IF NOT EXISTS api_credentials (
    token_hash TEXT PRIMARY KEY,
    company    TEXT NOT NULL,
    role       TEXT NOT NULL CHECK (role IN ('feed', 'operations', 'finance')),
    label      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    company     TEXT NOT NULL,
    event_id    TEXT NOT NULL,
    document_id TEXT NOT NULL,
    revision    INT  NOT NULL CHECK (revision > 0),
    operation   TEXT NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
    supplier    TEXT,
    visibility  TEXT CHECK (visibility IN ('operations', 'finance')),
    excerpt     TEXT,
    status      TEXT CHECK (status IN ('applied', 'stale', 'duplicate_revision')),
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company, event_id)
);

CREATE INDEX IF NOT EXISTS idx_events_company_doc_rev
    ON events (company, document_id, revision);

CREATE TABLE IF NOT EXISTS documents (
    company          TEXT NOT NULL,
    document_id      TEXT NOT NULL,
    current_revision INT  NOT NULL CHECK (current_revision > 0),
    state            TEXT NOT NULL CHECK (state IN ('active', 'withdrawn')),
    supplier         TEXT,
    visibility       TEXT CHECK (visibility IN ('operations', 'finance')),
    excerpt          TEXT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company, document_id)
);

CREATE INDEX IF NOT EXISTS idx_documents_active_supplier
    ON documents (company, lower(btrim(supplier)))
    WHERE state = 'active';
