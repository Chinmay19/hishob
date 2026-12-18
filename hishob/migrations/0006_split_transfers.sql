-- 0006: split transfers. One bank payment that is really several things, e.g. a monthly transfer abroad that pays an
-- EMI (fixed in a foreign currency), a fee, and an investment (the rest).
-- split_rules: a recurring split, matched by text. parts and rates are JSON (see hishob/splits.py):
--   parts: [{"name","kind","category","unit": "eur"|"fx"|"pct"|"rest","value"}], exactly one "rest" part
--   rates: [["yyyy-mm-dd", "95.00"], ...] units of `currency` per 1 EUR, each valid from its date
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
-- A split set by hand for one transaction (wins over any rule). parts: [{"name","kind","category","cents"}] adding up
-- to what left the account.
CREATE TABLE txn_splits(
    txn_id INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
    parts  TEXT NOT NULL
);
