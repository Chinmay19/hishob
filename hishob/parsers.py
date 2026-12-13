"""Readers for the three export formats. Format is detected from the header row, not the filename.

  ABN AMRO : ';' separated, YYYYMMDD dates, decimal comma, both accounts in one file
  bunq     : ',' separated, ISO dates, "1,234.56" amounts, one file per account
  Amex     : ',' separated, MM/DD/YYYY, decimal comma, charges positive (flipped here)
"""
from __future__ import annotations

import csv
import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .accounts import AccountRegistry, mask
from .models import Transaction

ABN, BUNQ, AMEX = "abn", "bunq", "amex"


@dataclass
class FileInfo:
    name: str
    source: str
    rows: int
    sha256: str = ""


@dataclass
class LoadResult:
    transactions: list[Transaction] = field(default_factory=list)
    files: list[FileInfo] = field(default_factory=list)
    unrecognised: list[str] = field(default_factory=list)
    unmapped_accounts: set[str] = field(default_factory=set)   # masked, last 4 only


# ----------------------------------------------------------------- helpers
def parse_amount(text: str) -> Decimal:
    """Handles '1.159,51', '1159,51', '-1,174.96', '-16.99'. The right-most separator is the decimal one."""
    s = (text or "").strip().replace(" ", "").replace("€", "")
    if not s:
        raise InvalidOperation("empty amount")
    last_comma, last_dot = s.rfind(","), s.rfind(".")
    if last_comma > last_dot:      # decimal comma
        s = s.replace(".", "").replace(",", ".")
    else:                          # decimal point (or none)
        s = s.replace(",", "")
    return Decimal(s)


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def detect_format(header_line: str) -> str | None:
    h = header_line.strip().lower().lstrip("﻿")
    if h.startswith("accountnumber;") and "transactiondate" in h:
        return ABN
    if "interest date" in h and "counterparty" in h:
        return BUNQ
    if h.startswith("datum,") and "omschrijving" in h and "bedrag" in h:
        return AMEX
    return None


def _account_alias(raw: str, reg: AccountRegistry, out: LoadResult) -> str:
    alias = reg.resolve(raw)
    if alias:
        return alias
    out.unmapped_accounts.add(mask(raw))
    return f"UNMAPPED_{mask(raw).lstrip('…')}"


# ---------------------------------------------------------------------- ABN
_ABN_LABELS = re.compile(
    r"(IBAN|BIC|Naam|Omschrijving|Kenmerk|Machtiging ID|Incassant ID|Betalingskenm\.):\s*"
)
_ABN_CARD = re.compile(
    r"^(BEA|GEA)\b.*?\d{2}\.\d{2}\.\d{2}/\d{2}\.\d{2}\s+(.+?)(?:,\s*PAS\s?\d+.*)?$", re.I
)


def parse_abn_description(raw: str) -> tuple[str, str, str, str]:
    """-> (type, counterparty_name, counterparty_account, text)."""
    d = _clean(raw)
    m = _ABN_CARD.match(d)                       # debit-card / ATM:  BEA ... dd.mm.yy/hh.mm Merchant,PAS123
    if m:
        return m.group(1).upper(), m.group(2).strip(), "", d
    if d.startswith("/TRTP/"):                   # SEPA structured:   /TRTP/iDEAL/IBAN/../NAME/../REMI/..
        kv = dict(re.findall(r"/([A-Z]{3,4})/([^/]*)", d))
        return kv.get("TRTP", ""), kv.get("NAME", "").strip(), kv.get("IBAN", ""), kv.get("REMI", "").strip() or d
    labels = list(_ABN_LABELS.finditer(d))      # "SEPA Overboeking IBAN: .. BIC: .. Naam: .. Omschrijving: .."
    if labels:
        fields: dict[str, str] = {}
        for i, lab in enumerate(labels):
            end = labels[i + 1].start() if i + 1 < len(labels) else len(d)
            fields.setdefault(lab.group(1), d[lab.end():end].strip())
        return (d[: labels[0].start()].strip(), fields.get("Naam", ""),
                fields.get("IBAN", ""), fields.get("Omschrijving", ""))
    return "", "", "", d                         # foreign payments, fees ...


def _parse_abn(path: Path, text: str, reg: AccountRegistry, out: LoadResult) -> int:
    n = 0
    reader = csv.reader(text.splitlines(keepends=True), delimiter=";")
    next(reader)  # header
    for row in reader:
        if len(row) < 8 or not row[2].strip():
            continue
        desc = ";".join(row[7:])
        ttype, name, cp_acct, body = parse_abn_description(desc)
        out.transactions.append(Transaction(
            date=datetime.strptime(row[2].strip(), "%Y%m%d").date(),
            amount=parse_amount(row[6]),
            account=_account_alias(row[0], reg, out),
            source=ABN,
            counterparty_name=name,
            counterparty_account=cp_acct,
            description=body if (name or ttype) else _clean(desc),
            txn_type=ttype,
            source_file=path.name,
            account_number=row[0],
            ref=_clean(row[5]),          # end balance after this row
        ))
        n += 1
    return n


# --------------------------------------------------------------------- bunq
def _parse_bunq(path: Path, text: str, reg: AccountRegistry, out: LoadResult) -> int:
    n = 0
    for row in csv.DictReader(text.splitlines(keepends=True)):
        if not (row.get("Date") or "").strip():
            continue
        out.transactions.append(Transaction(
            date=datetime.strptime(row["Date"].strip(), "%Y-%m-%d").date(),
            amount=parse_amount(row["Amount"]),
            account=_account_alias(row.get("Account", ""), reg, out),
            source=BUNQ,
            counterparty_name=_clean(row.get("Name", "")),
            counterparty_account=(row.get("Counterparty") or "").strip(),
            description=_clean(row.get("Description", "")),
            source_file=path.name,
            account_number=row.get("Account", ""),
        ))
        n += 1
    return n


# --------------------------------------------------------------------- Amex
def _parse_amex(path: Path, text: str, reg: AccountRegistry, out: LoadResult) -> int:
    n = 0
    # csv module copes with the multi-line quoted cells of the extended export.
    for row in csv.DictReader(text.splitlines(keepends=True)):
        if not (row.get("Datum") or "").strip():
            continue
        out.transactions.append(Transaction(
            date=datetime.strptime(row["Datum"].strip(), "%m/%d/%Y").date(),
            amount=-parse_amount(row["Bedrag"]),     # Amex: charge is positive -> flip to "money out"
            account=reg.card_alias,
            source=AMEX,
            account_number="AMEX",        # stable identity for de-duplication, independent of the display name
            # Amex pads the merchant to a fixed width, then the city: keep just the merchant part.
            counterparty_name=_clean(re.split(r"\s{2,}", (row.get("Omschrijving") or "").strip())[0]),
            description=_clean(row.get("Omschrijving", "")),
            source_file=path.name,
            ref=_clean(row.get("Referentie", "")),   # only in the extended export
        ))
        n += 1
    return n


_PARSERS = {ABN: _parse_abn, BUNQ: _parse_bunq, AMEX: _parse_amex}


def load_directory(directory: Path, reg: AccountRegistry) -> LoadResult:
    """Reads every top-level *.csv in `directory` (not sub-folders)."""
    out = LoadResult()
    for path in sorted(directory.glob("*.csv")):
        text = _read_text(path)
        fmt = detect_format(text.split("\n", 1)[0])
        if fmt is None:
            out.unrecognised.append(path.name)
            continue
        rows = _PARSERS[fmt](path, text, reg, out)
        out.files.append(FileInfo(path.name, fmt, rows, hashlib.sha256(path.read_bytes()).hexdigest()))
    return out
