CREATE INDEX idx_labels_category ON labels(category);
CREATE INDEX idx_labels_reason ON labels(reason);
CREATE INDEX idx_rules_priority ON rules(priority);
CREATE INDEX idx_transactions_date ON transactions(date);
CREATE TABLE accounts(
    alias TEXT PRIMARY KEY,
    bank  TEXT NOT NULL                     -- abn | bunq | amex; no account numbers
);
CREATE TABLE annotations(
    txn_id  INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
    one_off INTEGER NOT NULL DEFAULT 0 CHECK (one_off IN (0, 1)),
    event   TEXT NOT NULL DEFAULT '',
    note    TEXT NOT NULL DEFAULT ''
, share_cents INTEGER CHECK (share_cents IS NULL OR share_cents >= 0), repayment INTEGER NOT NULL DEFAULT 0 CHECK (repayment IN (0, 1)));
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
CREATE TABLE labels(
    txn_id     INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL CHECK (kind IN ('spending', 'income', 'transfer', 'card_payment', 'investment')),
    category   TEXT NOT NULL,
    merchant   TEXT NOT NULL DEFAULT '',
    reason     TEXT NOT NULL,                      -- 'rule:<id>', 'own-account', 'default', 'manual' ...
    confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    locked     INTEGER NOT NULL DEFAULT 0 CHECK (locked IN (0, 1)),
    updated_at TEXT NOT NULL
);
CREATE TABLE meta(
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE profile_items(
    id            INTEGER PRIMARY KEY,
    type          TEXT NOT NULL CHECK (type IN ('income', 'transfer', 'person')),
    name          TEXT NOT NULL,                     -- shown as the merchant, e.g. "Northwind salary"
    pattern       TEXT NOT NULL,                     -- text in the counterparty name or description (case ignored)
    category      TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('spending', 'income', 'transfer', 'card_payment', 'investment')),
    amount_cents  INTEGER CHECK (amount_cents IS NULL OR amount_cents > 0),   -- expected size, NULL = any
    tolerance_pct REAL NOT NULL DEFAULT 10 CHECK (tolerance_pct >= 0 AND tolerance_pct <= 100),
    day_from      INTEGER CHECK (day_from IS NULL OR day_from BETWEEN 1 AND 31),   -- expected day of the month; a range
    day_to        INTEGER CHECK (day_to IS NULL OR day_to BETWEEN 1 AND 31),       -- like 28..3 wraps over the month end
    account       TEXT NOT NULL DEFAULT '',          -- only on this account alias; '' = any
    person_id     INTEGER,                           -- core.person id for type = person (no foreign key: another database)
    created_at    TEXT NOT NULL
);
CREATE TABLE rules(
    id         INTEGER PRIMARY KEY,
    priority   INTEGER NOT NULL,
    match_json TEXT NOT NULL,                      -- {"match": [...], "words": [...], "regex": [...]}
    category   TEXT NOT NULL,
    merchant   TEXT NOT NULL DEFAULT '',
    kind       TEXT NOT NULL DEFAULT 'spending' CHECK (kind IN ('spending', 'income', 'transfer', 'card_payment', 'investment')),
    direction  TEXT NOT NULL DEFAULT '' CHECK (direction IN ('', 'in', 'out')),
    sources    TEXT NOT NULL DEFAULT '[]',         -- JSON array of bank names, empty = all
    created_at TEXT NOT NULL,
    origin     TEXT NOT NULL CHECK (origin IN ('default', 'user'))
);
CREATE TABLE split_rules(
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    pattern    TEXT NOT NULL,                     -- text in the counterparty name or description (case ignored)
    account    TEXT NOT NULL DEFAULT '',          -- only on this account alias; '' = any
    currency   TEXT NOT NULL DEFAULT '',          -- for "fx" parts, e.g. INR
    parts      TEXT NOT NULL,
    rates      TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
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
CREATE TABLE txn_splits(
    txn_id INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
    parts  TEXT NOT NULL
);
