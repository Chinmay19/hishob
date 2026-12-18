-- 0004: the context profile (B4): what is normal for you, so ambiguous money movements are classified and deviations noticed.
-- One row per item. type: income (an income source), transfer (a recurring transfer, e.g. monthly investing), person (someone
-- you send money to; also a core person in life.db, linked by id).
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
