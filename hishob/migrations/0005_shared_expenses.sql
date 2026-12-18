-- 0005: shared expenses (G3, minimal). An event no longer implies a one-off; these say how a transaction counts.
-- share_cents: for money out, the part that is yours (the rest is owed to you). NULL = all of it is yours.
-- repayment:   for money in, someone paying you back. It settles what you are owed and is never income.
ALTER TABLE annotations ADD COLUMN share_cents INTEGER CHECK (share_cents IS NULL OR share_cents >= 0);
ALTER TABLE annotations ADD COLUMN repayment INTEGER NOT NULL DEFAULT 0 CHECK (repayment IN (0, 1));
