"""SQLite store for raw transactions, imported idempotently.

Design rules
  * Money is stored as integer cents (no float drift in SQL sums).
  * Raw rows are immutable once inserted. Only two *derived* columns may be refreshed on re-import
    (`account` alias and `counterparty_own`), because they depend on your .env, which can be fixed later.
  * Full account numbers are never stored. The counterparty account is kept as an HMAC (secret key in
    `<db folder>/.secret`), so rules can later say "same counterparty" without the number being on disk.
  * Importing is idempotent: every row gets a `fingerprint` (account, date, cents, normalised description, counterparty)
    and a `seq` (n-th identical row in its file). `UNIQUE(fingerprint, seq)` means overlapping exports and repeated
    imports add nothing, while genuine identical rows on the same day (two 0.01 round-ups) are all kept.
  * The fingerprint depends on the secret, so a database only opens with the secret it was made with (`meta.key_check`).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from .accounts import AccountRegistry, account_key, normalize
from .classify import Label, Rule, _compile
from .migrate import latest_version, migrate
from .models import Transaction
from .parsers import FileInfo, LoadResult

SCHEMA_VERSION = latest_version()      # number of the newest file in hishob/migrations/



def to_cents(amount: Decimal) -> int:
    cents = Decimal(amount) * 100
    if cents != cents.to_integral_value():
        raise ValueError("an amount has sub-cent precision")       # never echo the amount: errors can reach logs
    return int(cents)


def from_cents(cents: int) -> Decimal:
    return Decimal(cents).scaleb(-2)


def _norm_desc(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def _load_secret(path: Path) -> tuple[bytes, bool]:
    """The key in `path`, created when missing. Returns (key, created)."""
    if path.exists():
        return bytes.fromhex(path.read_text().strip()), False
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key.hex())
    return key, True


_KEY_CHECK_TEXT = b"hishob key check v1"


class WrongKeyError(RuntimeError):
    """The database was made with a different secret (data/.secret lost, replaced or edited)."""


@dataclass(frozen=True)
class Annotation:
    """How a transaction counts, beyond its category (B3, G3)."""
    one_off: bool = False            # left out of the Habits view
    note: str = ""
    share: Decimal | None = None     # money out: the part that is yours; the rest is owed to you. None = all yours
    repayment: bool = False          # money in: someone paying you back; never income


@dataclass(frozen=True)
class StoredLabel:
    label: Label
    locked: bool


@dataclass
class FileImport:
    name: str
    source: str
    rows: int                 # rows in the file
    new: int                  # rows added to the database
    relinked: int             # existing rows whose account alias / own-account link changed (e.g. after fixing .env)
    seen_before: bool         # this exact file was imported earlier
    relinked_ids: list[int] = field(default_factory=list)   # those rows' ids, so the caller can relabel them

    @property
    def duplicates(self) -> int:
        return self.rows - self.new


class Store:
    def __init__(self, path: Path | str, secret: bytes | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        secret_path = self.path.with_name(".secret")
        created = False
        if secret is None:
            secret, created = _load_secret(secret_path)
        self._secret = secret
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        try:
            migrate(self.conn)                 # creates a new database or upgrades an older one; refuses a newer one
            self._check_key(created)
        except Exception:
            self.conn.close()
            if created:                        # never leave a key behind that does not belong to this database
                secret_path.unlink(missing_ok=True)
            raise

    def _check_key(self, created: bool) -> None:
        """Refuse a key that does not belong to this database: with another key every fingerprint changes, so the next
        import would store every row a second time. A database from before 0003 has no check value yet: its first open
        records one, unless the key was only just created while the database already holds rows."""
        check = hmac.new(self._secret, _KEY_CHECK_TEXT, hashlib.sha256).hexdigest()
        row = self.conn.execute("SELECT value FROM meta WHERE key = 'key_check'").fetchone()
        if row is not None:
            if not hmac.compare_digest(row["value"], check):
                raise WrongKeyError(self._wrong_key_message())
            return
        if created and self.conn.execute("SELECT EXISTS(SELECT 1 FROM transactions)").fetchone()[0]:
            raise WrongKeyError(self._wrong_key_message())
        with self.conn:
            self.conn.execute("INSERT INTO meta(key, value) VALUES ('key_check', ?)", (check,))

    def _wrong_key_message(self) -> str:
        return (f"{self.path.name} was made with a different secret key than the .secret file next to it. "
                "Restore the original .secret file from your backup. Importing with another key would store every "
                "transaction twice, so the database was not opened.")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------ hashing
    def _hmac(self, text: str) -> str:
        return hmac.new(self._secret, text.encode("utf-8"), hashlib.sha256).hexdigest()

    # ------------------------------------------------------------- import
    def import_file(self, name: str, sha256: str, source: str, txs: list[Transaction],
                    registry: AccountRegistry) -> FileImport:
        """Add one file's rows. Safe to call repeatedly and with overlapping files."""
        new = 0
        relinked_ids: list[int] = []
        with self.conn:                                    # one transaction: all rows or none
            row = self.conn.execute("SELECT id FROM imports WHERE sha256 = ?", (sha256,)).fetchone()
            seen = row is not None
            if seen:
                import_id = row["id"]
            else:
                dates = [t.date.isoformat() for t in txs]
                import_id = self.conn.execute(
                    "INSERT INTO imports(filename, sha256, source, rows, new_rows, date_from, date_to, imported_at) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (name, sha256, source, len(txs), 0, min(dates, default=None), max(dates, default=None),
                     datetime.now(timezone.utc).isoformat(timespec="seconds"))).lastrowid

            occurrence: dict[str, int] = {}
            for t in txs:
                cents = to_cents(t.amount)
                own = registry.resolve(t.counterparty_account) or ""
                cp = normalize(t.counterparty_account)
                cp_hash = self._hmac(cp) if cp else ""
                acct_hash = self._hmac(account_key(t.account_number or t.account))
                fingerprint = hashlib.sha256(
                    f"{acct_hash}|{t.date.isoformat()}|{cents}|{_norm_desc(t.description)}".encode()).hexdigest()
                fingerprint += "|" + (cp_hash or "n:" + t.counterparty_name)     # migration 0003 builds the same
                seq = occurrence.get(fingerprint, 0)
                occurrence[fingerprint] = seq + 1

                cur = self.conn.execute(
                    "INSERT INTO transactions(import_id, account, source, date, amount_cents, counterparty_name, "
                    "counterparty_hash, counterparty_own, description, txn_type, ref, fingerprint, seq) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(fingerprint, seq) DO NOTHING",
                    (import_id, t.account, t.source, t.date.isoformat(), cents, t.counterparty_name,
                     cp_hash, own, t.description, t.txn_type, t.ref, fingerprint, seq))
                if cur.rowcount:
                    new += 1
                    self.conn.execute("INSERT OR IGNORE INTO accounts(alias, bank) VALUES (?,?)", (t.account, t.source))
                else:                                      # already stored: refresh only the .env-derived columns
                    upd = self.conn.execute(
                        "UPDATE transactions SET account = ?, counterparty_own = ? "
                        "WHERE fingerprint = ? AND seq = ? AND (account <> ? OR counterparty_own <> ?) RETURNING id",
                        (t.account, own, fingerprint, seq, t.account, own)).fetchone()
                    if upd:
                        relinked_ids.append(upd["id"])
                        self.conn.execute("INSERT OR IGNORE INTO accounts(alias, bank) VALUES (?,?)", (t.account, t.source))
            if not seen:
                self.conn.execute("UPDATE imports SET new_rows = ? WHERE id = ?", (new, import_id))
            self.conn.execute("DELETE FROM accounts WHERE alias NOT IN (SELECT DISTINCT account FROM transactions)")
        return FileImport(name, source, len(txs), new, len(relinked_ids), seen, relinked_ids)

    def import_loaded(self, loaded: LoadResult, registry: AccountRegistry) -> list[FileImport]:
        by_file: dict[str, list[Transaction]] = {}
        for t in loaded.transactions:
            by_file.setdefault(t.source_file, []).append(t)
        return [self.import_file(f.name, f.sha256, f.source, by_file.get(f.name, []), registry) for f in loaded.files]

    def relink(self, registry: AccountRegistry) -> list[int]:
        """Re-derive `counterparty_own` for every stored row from its keyed counterparty hash, so a fixed .env takes
        effect without the original CSV. Returns the ids of the rows that changed; the caller commits (or rolls back for a dry run).

        A hash that matches one of your accounts sets the link. A row that matches nothing is unlinked, except when its
        alias has a number registered as plain digits: the IBAN form of that number cannot be hashed from the .env alone,
        and import already linked those rows. An empty registry (no .env) changes nothing."""
        if not registry:
            return []
        by_hash = {self._hmac(form): alias for form, alias in registry.known_forms().items()}
        unprovable = registry.plain_number_aliases()
        changed: list[int] = []
        rows = self.conn.execute("SELECT id, counterparty_hash, counterparty_own FROM transactions "
                                 "WHERE counterparty_hash <> ''").fetchall()
        for r in rows:
            own = r["counterparty_own"]
            new = by_hash.get(r["counterparty_hash"]) or (own if own in unprovable else "")
            if new != own:
                self.conn.execute("UPDATE transactions SET counterparty_own = ? WHERE id = ?", (new, r["id"]))
                changed.append(r["id"])
        return changed

    # --------------------------------------------------------------- read
    @staticmethod
    def _tx_from_row(r: sqlite3.Row) -> Transaction:
        return Transaction(
            date=date.fromisoformat(r["date"]), amount=from_cents(r["amount_cents"]), account=r["account"],
            source=r["source"], counterparty_name=r["counterparty_name"], counterparty_account="",
            description=r["description"], txn_type=r["txn_type"], source_file=r["filename"], ref=r["ref"],
            counterparty_own=r["counterparty_own"], counterparty_numbered=bool(r["counterparty_hash"]))

    def load_with_ids(self, date_from: date | None = None, date_to: date | None = None) -> list[tuple[int, Transaction]]:
        sql = ("SELECT t.*, i.filename FROM transactions t JOIN imports i ON i.id = t.import_id "
               "WHERE (? IS NULL OR t.date >= ?) AND (? IS NULL OR t.date <= ?) ORDER BY t.date, t.id")
        lo = date_from.isoformat() if date_from else None
        hi = date_to.isoformat() if date_to else None
        return [(r["id"], self._tx_from_row(r)) for r in self.conn.execute(sql, (lo, lo, hi, hi))]

    def load_transactions(self, date_from: date | None = None, date_to: date | None = None) -> list[Transaction]:
        return [tx for _, tx in self.load_with_ids(date_from, date_to)]

    # ------------------------------------------------------------ labels
    def labels(self) -> dict[int, "StoredLabel"]:
        return {r["txn_id"]: StoredLabel(Label(r["kind"], r["category"], r["merchant"], r["reason"], r["confidence"]), bool(r["locked"]))
                for r in self.conn.execute("SELECT * FROM labels")}

    def save_labels(self, items: list[tuple[int, Label]]) -> None:
        """Insert or update labels. A locked label is never overwritten, even if a caller asks (the SQL guards it too)."""
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.conn:
            self.conn.executemany(
                "INSERT INTO labels(txn_id, kind, category, merchant, reason, confidence, locked, updated_at) VALUES (?,?,?,?,?,?,0,?) "
                "ON CONFLICT(txn_id) DO UPDATE SET kind=excluded.kind, category=excluded.category, merchant=excluded.merchant, "
                "reason=excluded.reason, confidence=excluded.confidence, updated_at=excluded.updated_at WHERE labels.locked = 0",
                [(i, lab.kind, lab.category, lab.merchant, lab.reason, lab.confidence, now) for i, lab in items])

    def set_manual_label(self, txn_id: int, kind: str, category: str, merchant: str = "") -> None:
        """A human decision: confidence 1.0 and locked, so reclassify never changes it."""
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.conn:
            self.conn.execute(
                "INSERT INTO labels(txn_id, kind, category, merchant, reason, confidence, locked, updated_at) VALUES (?,?,?,?, 'manual', 1.0, 1, ?) "
                "ON CONFLICT(txn_id) DO UPDATE SET kind=excluded.kind, category=excluded.category, merchant=excluded.merchant, "
                "reason='manual', confidence=1.0, locked=1, updated_at=excluded.updated_at",
                (txn_id, kind, category, merchant, now))

    def set_manual_labels(self, txn_ids: list[int], kind: str, category: str, merchant: str = "") -> None:
        """`set_manual_label` for several rows in one transaction: all of them change, or none."""
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.conn:
            self.conn.executemany(
                "INSERT INTO labels(txn_id, kind, category, merchant, reason, confidence, locked, updated_at) VALUES (?,?,?,?, 'manual', 1.0, 1, ?) "
                "ON CONFLICT(txn_id) DO UPDATE SET kind=excluded.kind, category=excluded.category, merchant=excluded.merchant, "
                "reason='manual', confidence=1.0, locked=1, updated_at=excluded.updated_at",
                [(i, kind, category, merchant, now) for i in txn_ids])

    def unlock_label(self, txn_id: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE labels SET locked = 0 WHERE txn_id = ?", (txn_id,))

    def restore_label(self, txn_id: int, prev: "StoredLabel | None") -> None:
        """Put a label back exactly as it was (used by undo): no label, or the earlier label with its lock state."""
        with self.conn:
            if prev is None:
                self.conn.execute("DELETE FROM labels WHERE txn_id = ?", (txn_id,))
                return
            lab, now = prev.label, datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.conn.execute(
                "INSERT INTO labels(txn_id, kind, category, merchant, reason, confidence, locked, updated_at) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(txn_id) DO UPDATE SET kind=excluded.kind, category=excluded.category, merchant=excluded.merchant, "
                "reason=excluded.reason, confidence=excluded.confidence, locked=excluded.locked, updated_at=excluded.updated_at",
                (txn_id, lab.kind, lab.category, lab.merchant, lab.reason, lab.confidence, int(prev.locked), now))

    # ------------------------------------------------------------ annotations (B3, G3)
    def annotations(self) -> dict[int, "Annotation"]:
        """txn id -> how it counts, for annotated transactions only."""
        return {r["txn_id"]: Annotation(bool(r["one_off"]), r["note"],
                                        None if r["share_cents"] is None else from_cents(r["share_cents"]), bool(r["repayment"]))
                for r in self.conn.execute("SELECT * FROM annotations")}

    def set_annotations(self, items: dict[int, "Annotation"]) -> None:
        """Replace the annotation of each transaction (one transaction for all). A row that says nothing is removed."""
        with self.conn:
            self.conn.executemany(
                "INSERT INTO annotations(txn_id, one_off, note, share_cents, repayment) VALUES (?,?,?,?,?) "
                "ON CONFLICT(txn_id) DO UPDATE SET one_off = excluded.one_off, note = excluded.note, "
                "share_cents = excluded.share_cents, repayment = excluded.repayment",
                [(i, int(a.one_off), a.note, None if a.share is None else to_cents(a.share), int(a.repayment))
                 for i, a in items.items()])
            self.conn.execute("DELETE FROM annotations WHERE one_off = 0 AND event = '' AND note = '' "
                              "AND share_cents IS NULL AND repayment = 0")

    # ------------------------------------------------------------ split transfers
    def split_rules(self) -> list:
        from .splits import SplitRule, parts_from_json, rates_from_json
        return [SplitRule(r["id"], r["name"], r["pattern"], parts_from_json(r["parts"]), r["account"], r["currency"],
                          rates_from_json(r["rates"]))
                for r in self.conn.execute("SELECT * FROM split_rules ORDER BY id")]

    def add_split_rule(self, name: str, pattern: str, account: str, currency: str, parts, rates=()) -> int:
        from .splits import rates_to_json
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO split_rules(name, pattern, account, currency, parts, rates, created_at) VALUES (?,?,?,?,?,?,?)",
                (name, pattern, account, currency, json.dumps([p.to_json() for p in parts]), rates_to_json(rates),
                 datetime.now(timezone.utc).isoformat(timespec="seconds")))
        return cur.lastrowid

    def set_split_rates(self, rule_id: int, rates) -> None:
        from .splits import rates_to_json
        with self.conn:
            self.conn.execute("UPDATE split_rules SET rates = ? WHERE id = ?", (rates_to_json(rates), rule_id))

    def delete_split_rule(self, rule_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM split_rules WHERE id = ?", (rule_id,))

    def manual_splits(self) -> dict:
        from .splits import pieces_from_json
        return {r["txn_id"]: pieces_from_json(r["parts"]) for r in self.conn.execute("SELECT * FROM txn_splits")}

    def set_manual_split(self, txn_id: int, pieces) -> None:
        """Store a split for one transaction; None removes it (the rule applies again)."""
        from .splits import pieces_to_json
        with self.conn:
            if pieces is None:
                self.conn.execute("DELETE FROM txn_splits WHERE txn_id = ?", (txn_id,))
            else:
                self.conn.execute("INSERT INTO txn_splits(txn_id, parts) VALUES (?,?) "
                                  "ON CONFLICT(txn_id) DO UPDATE SET parts = excluded.parts", (txn_id, pieces_to_json(pieces)))

    # ------------------------------------------------------------ context profile (B4)
    def profile_items(self) -> list:
        from .profile import ProfileItem
        return [ProfileItem(r["id"], r["type"], r["name"], r["pattern"], r["category"], r["kind"],
                            from_cents(r["amount_cents"]) if r["amount_cents"] is not None else None, r["tolerance_pct"],
                            r["day_from"], r["day_to"], r["account"], r["person_id"])
                for r in self.conn.execute("SELECT * FROM profile_items ORDER BY type, id")]

    def add_profile_item(self, type_: str, name: str, pattern: str, category: str, kind: str, amount: Decimal | None,
                         tolerance_pct: float, day_from: int | None, day_to: int | None, account: str, person_id: int | None) -> int:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO profile_items(type, name, pattern, category, kind, amount_cents, tolerance_pct, day_from, day_to, "
                "account, person_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (type_, name, pattern, category, kind, to_cents(amount) if amount is not None else None, tolerance_pct,
                 day_from, day_to, account, person_id, now))
        return int(cur.lastrowid)

    def delete_profile_item(self, item_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM profile_items WHERE id = ?", (item_id,))

    def investing_target(self) -> Decimal | None:
        r = self.conn.execute("SELECT value FROM meta WHERE key = 'investing_target_cents'").fetchone()
        return from_cents(int(r["value"])) if r else None

    def set_investing_target(self, amount: Decimal | None) -> None:
        with self.conn:
            if amount is None:
                self.conn.execute("DELETE FROM meta WHERE key = 'investing_target_cents'")
            else:
                self.conn.execute("INSERT INTO meta(key, value) VALUES ('investing_target_cents', ?) "
                                  "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(to_cents(amount)),))

    # ------------------------------------------------------------ rules made in the app
    def user_rules(self) -> list[Rule]:
        """Rules created in the app, newest first. They are checked before the rules in rules.toml."""
        out = []
        for r in self.conn.execute("SELECT * FROM rules WHERE origin = 'user' ORDER BY priority, id DESC"):
            entry = {**json.loads(r["match_json"]), "category": r["category"], "merchant": r["merchant"], "kind": r["kind"],
                     "direction": r["direction"], "sources": json.loads(r["sources"])}
            out.append(_compile(entry, "your rules", f"user:{r['id']}"))
        return out

    def add_user_rule(self, match: dict, category: str, kind: str, merchant: str = "", direction: str = "") -> int:
        """`match` is {"counterparty": name} or {"match": [text]}. The newest rule wins over older ones."""
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO rules(priority, match_json, category, merchant, kind, direction, sources, created_at, origin) "
                "VALUES ((SELECT COALESCE(MIN(priority), 0) - 1 FROM rules WHERE origin = 'user'), ?, ?, ?, ?, ?, '[]', ?, 'user')",
                (json.dumps(match), category, merchant, kind, direction, now))
        return int(cur.lastrowid)

    def delete_rule(self, rule_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM rules WHERE id = ? AND origin = 'user'", (rule_id,))

    def files(self) -> list[FileInfo]:
        return [FileInfo(r["filename"], r["source"], r["rows"], r["sha256"])
                for r in self.conn.execute("SELECT * FROM imports ORDER BY filename")]

    def unmapped_accounts(self) -> set[str]:
        """Masked (last 4) tails of accounts that were not found in the env file."""
        return {"…" + r["alias"].split("_", 1)[1] for r in
                self.conn.execute("SELECT alias FROM accounts WHERE alias LIKE 'UNMAPPED\\_%' ESCAPE '\\'")}

    def summary(self) -> tuple[int, str | None, str | None]:
        r = self.conn.execute("SELECT COUNT(*), MIN(date), MAX(date) FROM transactions").fetchone()
        return r[0], r[1], r[2]
