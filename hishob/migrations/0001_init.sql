-- 0001: raw transactions, imports and accounts (the schema of hishob 0.1.0).
-- Released migrations are never edited: change the schema with a new numbered file.
CREATE TABLE imports(
    id          INTEGER PRIMARY KEY,
    filename    TEXT NOT NULL,
    sha256      TEXT NOT NULL UNIQUE,
    source      TEXT NOT NULL,
    rows        INTEGER NOT NULL,          -- rows in the file
    new_rows    INTEGER NOT NULL,          -- rows that were new when it was first imported
    date_from   TEXT,
    date_to     TEXT,
    imported_at TEXT NOT NULL
);
CREATE TABLE transactions(
    id                INTEGER PRIMARY KEY,
    import_id         INTEGER NOT NULL REFERENCES imports(id),
    account           TEXT NOT NULL,       -- alias from .env (derived, refreshable)
    source            TEXT NOT NULL,
    date              TEXT NOT NULL,       -- ISO yyyy-mm-dd
    amount_cents      INTEGER NOT NULL,    -- negative = money out
    counterparty_name TEXT NOT NULL,
    counterparty_hash TEXT NOT NULL,       -- HMAC of the counterparty account number, '' if none
    counterparty_own  TEXT NOT NULL,       -- alias if the counterparty is one of your own accounts (derived, refreshable)
    description       TEXT NOT NULL,
    txn_type          TEXT NOT NULL,
    ref               TEXT NOT NULL,
    fingerprint       TEXT NOT NULL,
    seq               INTEGER NOT NULL,
    UNIQUE(fingerprint, seq)
);
CREATE INDEX idx_transactions_date ON transactions(date);
CREATE TABLE accounts(
    alias TEXT PRIMARY KEY,
    bank  TEXT NOT NULL                     -- abn | bunq | amex; no account numbers
);
