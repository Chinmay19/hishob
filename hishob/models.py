from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

# Transaction kinds. Only SPENDING and INCOME feed the headline numbers.
SPENDING = "spending"          # money out (or a refund coming back in)
INCOME = "income"              # salary, gifts, interest ...
TRANSFER = "transfer"          # between your own accounts: excluded everywhere
CARD_PAYMENT = "card_payment"  # paying off the credit card: excluded (the card purchases are the spending)
INVESTMENT = "investment"      # money moved to a broker: reported separately, not "spending"


@dataclass
class Transaction:
    date: date
    amount: Decimal              # signed: negative = money out / charged, positive = money in
    account: str                 # alias from .env, e.g. "BUNQ_MAIN", or "AMEX"
    source: str                  # "abn" | "bunq" | "amex"
    counterparty_name: str = ""
    counterparty_account: str = ""   # raw number from the file ("" if none); never stored, so "" once loaded from the database
    counterparty_numbered: bool = False   # loaded from the database: the bank line had a counterparty account number (stored only as a hash)
    description: str = ""
    txn_type: str = ""           # e.g. "SEPA Overboeking", "BEA", "GEA"
    source_file: str = ""
    account_number: str = field(default="", repr=False)   # raw number from the file; used only to build the dedup fingerprint, never stored
    ref: str = ""               # bank-provided reference/balance if the export has one (ABN end balance, Amex Referentie)
    # filled in by the classifier
    kind: str = ""
    category: str = ""
    merchant: str = ""
    counterparty_own: str = ""   # alias if the counterparty is one of your own accounts
    one_off: bool = False         # flagged by you (B3): left out of the Habits view
    share: Decimal | None = None  # G3: money out shared with others; only this part is yours (None = all of it)
    repayment: bool = False       # G3: money in from someone paying you back; settles what you are owed, never income
    parts: list | None = None     # split transfers: the pieces (splits.Piece) this payment really is, else None

    @property
    def counted(self) -> Decimal:
        """The amount your numbers use: your share of a shared payment, else the amount itself."""
        return -self.share if self.share is not None and self.amount < 0 else self.amount

    @property
    def month(self) -> str:
        return f"{self.date.year:04d}-{self.date.month:02d}"
