-- 0002: classification results, user/default rules and per-transaction annotations (A2).
-- Raw transactions stay immutable; everything derived or user-edited lives in these tables.

-- One row per transaction: what the classifier decided and why. `locked = 1` means a human set it; reclassify never touches it.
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
CREATE INDEX idx_labels_category ON labels(category);
CREATE INDEX idx_labels_reason ON labels(reason);

-- Classification rules. `default` rules mirror rules.toml, `user` rules are created in the app. Lower priority number wins.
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
CREATE INDEX idx_rules_priority ON rules(priority);

-- Extra facts about a transaction that are not part of its classification (one-off marking, trip/event tag, free note).
CREATE TABLE annotations(
    txn_id  INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
    one_off INTEGER NOT NULL DEFAULT 0 CHECK (one_off IN (0, 1)),
    event   TEXT NOT NULL DEFAULT '',
    note    TEXT NOT NULL DEFAULT ''
);
