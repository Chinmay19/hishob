-- 0003: a key check value for data/.secret, and the counterparty in the dedup fingerprint.

-- Small key/value facts about the database itself. `key_check` = HMAC(secret, fixed text): opening the database with a
-- different or newly generated secret is refused instead of silently duplicating every row on the next import.
CREATE TABLE meta(
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- The fingerprint becomes "<old fingerprint>|<counterparty>", where the counterparty is the keyed counterparty hash, or
-- "n:" + the counterparty name when the export has no account number. Two rows with the same day, amount and description
-- but different counterparties no longer collide. store.py builds new fingerprints the same way.
UPDATE transactions
SET fingerprint = fingerprint || '|' ||
    CASE WHEN counterparty_hash <> '' THEN counterparty_hash ELSE 'n:' || counterparty_name END;

-- Renumber `seq` per new fingerprint (0, 1, 2 ... in id order), which is what a re-import now computes. Two steps through
-- negative values, so that no intermediate row collides with UNIQUE(fingerprint, seq).
UPDATE transactions
SET seq = -1 - (SELECT COUNT(*) FROM transactions t2 WHERE t2.fingerprint = transactions.fingerprint AND t2.id < transactions.id);
UPDATE transactions SET seq = -1 - seq;
