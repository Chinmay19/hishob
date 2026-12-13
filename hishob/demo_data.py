"""Synthetic bank exports for tests, demos and screenshots. Nothing here is real data.

Persona: "Alex Example", Dutch resident, calendar year 2025. The generator writes the same three
formats as the real banks (ABN AMRO, bunq and Amex layouts; every name in the data is made up), plus:

  demo.env     account mapping for the fake account numbers
  truth.json   what the *generator* intended (kind + category of every row), so tests can check
               the pipeline against an independent source of truth

Deliberately awkward cases: identical rows on the same day, multi-line Amex cells (extended export),
a header-only bunq file, ABN balance chain, a plain account number in the ABN file, a refund, a one-off
laptop, a trip, a gift, merchants no rule knows (so the "uncategorised" screens have content), and
(optionally) an overlapping ABN export for the de-duplication work.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import json
import random
import zlib
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

from .models import CARD_PAYMENT, INCOME, INVESTMENT, SPENDING, TRANSFER

D = Decimal
OWNER = "Alex Example"
YEAR = 2025
CARD = "TRAVEL_CARD"       # display name of the credit card (CARD_ALIAS in demo.env)

# alias -> IBAN (obviously fake: check digits 00). ABN accounts are exported as plain numbers.
ACCOUNTS = {
    "SALARY": "NL00EXMP0100000011",
    "CURRENT": "NL00EXMP0200000022",
    "EVERYDAY": "NL00EXMP2000000031",
    "FUN_MONEY": "NL00EXMP2000000032",
    "INVESTING": "NL00EXMP2000000033",
    "SAVINGS_POT": "NL00EXMP2000000034",      # round-up pot: listed in .env, no export file
    "SPARE": "NL00EXMP2000000035",        # exists, no transactions (header-only file)
}
FILE_ACCOUNTS = {"SALARY", "CURRENT", "EVERYDAY", "FUN_MONEY", "INVESTING", "SPARE", CARD}
ABN_NUMBER = {"SALARY": "100000011", "CURRENT": "200000022"}
OPENING = {"SALARY": D("9000.00"), "CURRENT": D("1200.00")}

MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTHS_NL = ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september", "oktober", "november", "december"]


def ext_iban(name: str, bank: str = "EXMB") -> str:
    return f"NL00{bank}{zlib.crc32(name.encode()) % 10**10:010d}"


@dataclass
class Tx:
    day: date
    amount: D                    # signed from the account's point of view
    account: str                 # alias, or CARD
    kind: str
    category: str
    name: str = ""
    cp_iban: str = ""
    desc: str = ""
    ttype: str = "SEPA Overboeking"
    city: str = ""


class Builder:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.txs: list[Tx] = []

    # -- helpers
    def money(self, lo: float, hi: float) -> D:
        return D(self.rng.randint(int(lo * 100), int(hi * 100))) / 100

    def day_in(self, y: int, m: int, lo: int = 1, hi: int = 28) -> date:
        return date(y, m, self.rng.randint(lo, min(hi, calendar.monthrange(y, m)[1])))

    @staticmethod
    def workday(d: date) -> date:
        return d - timedelta(days=max(d.weekday() - 4, 0))

    def add(self, **kw) -> Tx:
        kw["amount"] = D(kw["amount"]).quantize(D("0.01"))
        t = Tx(**kw)
        if t.account in FILE_ACCOUNTS:
            self.txs.append(t)
        return t

    def transfer(self, day: date, amount: D, src: str, dst: str, desc: str = "") -> None:
        """A move between two of my own accounts: one leg per account that has an export."""
        for acct, sign, other in ((src, -1, dst), (dst, 1, src)):
            self.add(day=day, amount=sign * amount, account=acct, kind=TRANSFER, category="Internal transfer",
                     name=OWNER, cp_iban=ACCOUNTS[other], desc=desc)

    def card(self, day: date, acct: str, merchant: str, amount: D, category: str, round_up: bool = True) -> None:
        """bunq card payment (+ the round-up to the savings pot)."""
        self.add(day=day, amount=-amount, account=acct, kind=SPENDING, category=category, name=merchant)
        ru = amount.to_integral_value(rounding=ROUND_CEILING) - amount
        if round_up and ru > 0:
            self.add(day=day, amount=-ru, account=acct, kind=TRANSFER, category="Internal transfer",
                     name=OWNER, cp_iban=ACCOUNTS["SAVINGS_POT"])


# ------------------------------------------------------------------ the year
def build(seed: int = 42) -> list[Tx]:
    b = Builder(seed)
    rng = b.rng
    groceries = ["Albert Heijn 1342 Amsterdam", "Jumbo Zuid", "Lidl Amsterdam", "Picnic", "Albert Heijn XL"]
    dining = ["Restaurant De Gouden Lepel", "Cafe Het Hoekje", "Pizzeria Napoli", "Sushi Bar Kita", "Burger King Centrum"]

    for m in range(1, 13):
        y = YEAR
        # --- income and moves between my own accounts
        pay = b.workday(date(y, m, 25))
        b.add(day=pay, amount=D("4215.60"), account="SALARY", kind=INCOME, category="Salary",
              name="Northwind Consulting B.V.", cp_iban=ext_iban("northwind", "EXMC"), desc=f"Salary {MONTHS_EN[m-1]} {y}")
        b.transfer(pay + timedelta(days=1), D("3800.00"), "SALARY", "CURRENT")
        b.transfer(pay + timedelta(days=2), D("3000.00"), "CURRENT", "EVERYDAY")
        b.transfer(date(y, m, 2), D("200.00"), "EVERYDAY", "FUN_MONEY")

        # --- fixed costs
        b.add(day=date(y, m, 1), amount=-D("1350.00"), account="EVERYDAY", kind=SPENDING, category="Housing",
              name="Harbor Residential B.V.", cp_iban=ext_iban("harbor"), desc=f"Huur {MONTHS_NL[m-1]} {y} Keizersgracht 12")
        b.add(day=date(y, m, 1), amount=-D("142.30"), account="EVERYDAY", kind=SPENDING, category="Insurance",
              name="Vitalis Zorgverzekeraar", cp_iban=ext_iban("vitalis"), desc=f"Zorgverzekering {MONTHS_NL[m-1]} {y} polis 4455667")
        b.add(day=date(y, m, 5), amount=-D("96.00"), account="CURRENT", kind=SPENDING, category="Utilities",
              name="Eneco Retail B.V.", cp_iban=ext_iban("eneco"), desc=f"Termijnbedrag {MONTHS_NL[m-1]}",
              ttype="SEPA Incasso algemeen doorlopend")
        b.add(day=date(y, m, 8), amount=-D("29.00"), account="CURRENT", kind=SPENDING, category="Utilities",
              name="Odido Netherlands B.V.", cp_iban=ext_iban("odido"), desc=f"Factuur {MONTHS_NL[m-1]}",
              ttype="SEPA Incasso algemeen doorlopend")
        b.add(day=date(y, m, 3), amount=-D("200.00"), account="CURRENT", kind=SPENDING, category="Family transfers",
              name="Jamie Example", cp_iban=ext_iban("jamie"), desc="Shared groceries")
        b.card(date(y, m, 12), "EVERYDAY", "Basic-Fit Amsterdam", D("34.99"), "Health & personal care")

        # --- investing: EVERYDAY -> INVESTING -> broker
        inv_day = date(y, m, rng.randint(2, 6))
        amt = D("250.00") if m == 1 else D("300.00")
        b.transfer(inv_day, amt, "EVERYDAY", "INVESTING")
        b.add(day=inv_day + timedelta(days=1), amount=-amt, account="INVESTING", kind=INVESTMENT, category="Investments",
              name="Trading 212 Markets Limited", cp_iban=ext_iban("t212", "EXMD"), desc="Payment reference - 7070707")

        # --- everyday card spending (bunq)
        for _ in range(rng.randint(6, 9)):
            b.card(b.day_in(y, m), "EVERYDAY", rng.choice(groceries), b.money(12, 85), "Groceries")
        for _ in range(rng.randint(2, 3)):
            b.card(b.day_in(y, m), "EVERYDAY", "NS Reizigers", b.money(8, 26), "Transport")
        b.card(b.day_in(y, m), "EVERYDAY", "GVB Amsterdam", b.money(3, 12), "Transport")
        if rng.random() < 0.6:
            b.card(b.day_in(y, m), "EVERYDAY", rng.choice(["Etos Amsterdam", "Apotheek Centrum", "Kruidvat 8841"]), b.money(6, 28), "Health & personal care")
        for _ in range(rng.randint(3, 5)):
            b.card(b.day_in(y, m), "FUN_MONEY", rng.choice(dining), b.money(18, 75), "Dining out")
        for _ in range(rng.randint(2, 3)):
            b.card(b.day_in(y, m), "FUN_MONEY", "Starbucks Centraal", b.money(3, 8), "Dining out")
        if rng.random() < 0.5:
            b.card(b.day_in(y, m), "FUN_MONEY", rng.choice(["Pathe Amsterdam", "Kinepolis Utrecht", "Theater Aan de Rijn"]), b.money(11, 36), "Entertainment")

    # identical rows on the same day (must NOT be collapsed by any de-duplication)
    for _ in range(2):
        b.card(date(YEAR, 3, 15), "EVERYDAY", "Albert Heijn 1342 Amsterdam", D("7.00"), "Groceries")

    # --- one-offs and special events
    b.add(day=date(YEAR, 4, 15), amount=D("412.00"), account="CURRENT", kind=INCOME, category="Benefits & tax refunds",
          name="Belastingdienst", cp_iban=ext_iban("bd"), desc="Teruggaaf inkomstenbelasting 2024")
    b.add(day=date(YEAR, 6, 12), amount=D("1000.00"), account="CURRENT", kind=INCOME, category="Gifts received",
          name="Pat Example", cp_iban=ext_iban("pat"), desc="Birthday gift")
    b.add(day=date(YEAR, 10, 9), amount=D("156.50"), account="CURRENT", kind=SPENDING, category="Shared costs (Tikkie)",
          name="Sam Jansen", cp_iban=ext_iban("sam"), desc="Lisbon trip settle up")

    # --- Amex statements (28th -> 27th). Statement 0 only exists to produce January's repayment.
    stm_total: dict[int, D] = {}
    for k in range(0, 13):
        end = date(YEAR, k, 27) if k else date(YEAR - 1, 12, 27)
        prev_m = (end.replace(day=1) - timedelta(days=1))
        start = date(prev_m.year, prev_m.month, 28)
        rows: list[Tx] = []

        def amex(day: date, name: str, amount: D, category: str, city: str = "", kind: str = SPENDING) -> None:
            rows.append(Tx(day=day, amount=-D(amount).quantize(D("0.01")), account=CARD, kind=kind, category=category, name=name, city=city))

        def in_period(dom: int) -> date:
            for off in range((end - start).days + 1):
                d = start + timedelta(days=off)
                if d.day == dom:
                    return d
            return end

        def rnd_day() -> date:
            return start + timedelta(days=rng.randint(0, (end - start).days))

        amex(in_period(3), "SPOTIFY", D("11.99"), "Subscriptions", "STOCKHOLM")
        amex(in_period(9), "AMZNPRIMENL*" + "AB12CD3EF"[: 9], D("4.99"), "Subscriptions", "WWW.AMAZON.NL")
        amex(in_period(14), "NETFLIX.COM", D("13.99"), "Subscriptions", "LOS GATOS")
        amex(in_period(20), "APPLE.COM/BILL", D("2.99"), "Subscriptions", "CORK")
        amex(end, "MAANDELIJKSE KAARTLIDMAATSCHAPSBIJDRAGE", D("6.50"), "Bank & card fees")
        for _ in range(rng.randint(3, 5)):
            amex(rnd_day(), "UBER EATS", b.money(18, 48), "Food delivery", "HTTPS://HELP.UB")
        for _ in range(rng.randint(0, 2)):
            amex(rnd_day(), "THUISBEZORGD.NL", b.money(20, 42), "Food delivery", "AMSTERDAM")
        for _ in range(rng.randint(1, 2)):
            amex(rnd_day(), "AMZN MKTP NL*" + "".join(rng.choices("ABCDEFGHJKLMNPQRSTUVWXYZ0123456789", k=8)), b.money(8, 70), "Shopping", "AMAZON.NL")
        if rng.random() < 0.5:
            amex(rnd_day(), rng.choice(["BOL.COM", "ZALANDO", "HEMA AMSTERDAM", "DECATHLON AMSTERDAM"]), b.money(15, 90), "Shopping", "UTRECHT")
        if k >= 1:
            stm_total[k] = D(0)
        # special events (only for statements inside the data window)
        if k == 3:
            amex(date(YEAR, 3, 8), "COOLBLUE", D("1349.00"), "Shopping", "ROTTERDAM")           # one-off: laptop
        if k == 6:
            rows.append(Tx(day=date(YEAR, 6, 5), amount=D("24.99"), account=CARD, kind=SPENDING, category="Shopping",
                           name="AMZN MKTP NL*RF1A2B3C4", city="AMAZON.NL"))                    # refund
        if k == 9:                                                                               # Lisbon trip, 12-19 Sep
            amex(date(YEAR, 9, 1), "BOOKING.COM B.V.", D("712.00"), "Travel", "AMSTERDAM")
            for d, nm, amt, cat in [
                (date(YEAR, 9, 13), "RESTAURANTE O MARISQUEIRO", "58.40", "Dining out"),
                (date(YEAR, 9, 14), "UBER *TRIP", "14.20", "Transport"),
                (date(YEAR, 9, 14), "TIME OUT MARKET", "32.10", "Uncategorised"),
                (date(YEAR, 9, 15), "PASTELARIA BELEM", "9.60", "Uncategorised"),
                (date(YEAR, 9, 16), "BOLT.EU/O/2509160", "11.80", "Transport"),
                (date(YEAR, 9, 17), "LOJA DO MERCADO", "44.00", "Uncategorised"),
                (date(YEAR, 9, 18), "RESTAURANTE CERVEJARIA", "71.30", "Dining out"),
            ]:
                amex(d, nm, D(amt), cat, "LISBOA")
        if k == 8:
            amex(date(YEAR, 8, 18), "KLM ROYAL DUTCH AIRLINES", D("386.40"), "Travel", "AMSTELVEEN")
        if k == 11:
            amex(date(YEAR, 11, 4), "GEMEENTE AMSTERDAM", D("59.50"), "Government & taxes", "AMSTERDAM")
            amex(date(YEAR, 11, 19), "PEARLE OPTICIENS 126", D("30.00"), "Health & personal care", "AMSTERDAM")

        # real purchases inside the data window are emitted; statement 0 only contributes its total
        total = -sum((r.amount for r in rows if r.kind == SPENDING), D(0))
        stm_total[k] = total
        if k >= 1:
            b.txs.extend(rows)
        if k >= 1:                              # repayment of the previous statement on the 2nd of this period's end month
            pay_day = date(end.year, end.month, 2)
            b.txs.append(Tx(day=pay_day, amount=stm_total[k - 1], account=CARD, kind=CARD_PAYMENT,
                            category="Credit card payment", name="HARTELIJK BEDANKT VOOR UW BETALING"))
            b.add(day=pay_day, amount=-stm_total[k - 1], account="EVERYDAY", kind=CARD_PAYMENT, category="Credit card payment",
                  name="Example Card Services B.V.", cp_iban=ext_iban("card"), desc="Card payment")
    return b.txs


# ------------------------------------------------------------------ writers
def _bic(iban: str) -> str:
    return f"{iban[4:8]}NL2A"


def _abn_desc(t: Tx) -> str:
    parts = [f"{t.ttype:<33}"]
    if t.cp_iban:
        parts.append(f"IBAN: {t.cp_iban:<22}BIC: {_bic(t.cp_iban):<30}")
    if t.name:
        parts.append(f"Naam: {t.name:<30}")
    if t.desc:
        parts.append(f"Omschrijving: {t.desc}   ")
    if "Incasso" in t.ttype:
        parts.append("Machtiging ID: M0001234   Incassant ID: NL00ZZZ000000000000   ")
    parts.append("Kenmerk: NOTPROVIDED")
    return "".join(parts)


def _dec_comma(x: D) -> str:
    return f"{x:.2f}".replace(".", ",")


def write_abn(txs: list[Tx], path: Path) -> int:
    n = 0
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, delimiter=";", lineterminator="\r\n")
        w.writerow(["accountNumber", "mutationcode", "transactiondate", "valuedate", "startsaldo", "endsaldo", "amount", "description"])
        for acct in ("CURRENT", "SALARY"):
            bal = OPENING[acct]
            for t in sorted((t for t in txs if t.account == acct), key=lambda t: t.day):
                end = bal + t.amount
                w.writerow([ABN_NUMBER[acct], "EUR", t.day.strftime("%Y%m%d"), t.day.strftime("%Y%m%d"),
                            _dec_comma(bal), _dec_comma(end), _dec_comma(t.amount), _abn_desc(t)])
                bal, n = end, n + 1
    return n


def write_bunq(txs: list[Tx], acct: str, path: Path) -> int:
    rows = sorted((t for t in txs if t.account == acct), key=lambda t: t.day)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, quoting=csv.QUOTE_ALL, lineterminator="\n")
        w.writerow(["Date", "Interest Date", "Amount", "Account", "Counterparty", "Name", "Description"])
        for t in rows:
            w.writerow([t.day.isoformat(), t.day.isoformat(), f"{t.amount:,.2f}", ACCOUNTS[acct], t.cp_iban, t.name, t.desc])
    return len(rows)


def write_amex(rows: list[Tx], path: Path, extended: bool = False) -> int:
    def descr(t: Tx) -> str:
        return f"{t.name[:23]:<24}{t.city}" if t.city else t.name
    rows = sorted(rows, key=lambda t: t.day, reverse=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        if extended:
            w.writerow(["Datum", "Omschrijving", "Bedrag", "Aanvullende informatie", "Vermeld op uw rekeningoverzicht als",
                        "Adres", "Plaats", "Postcode", "Land", "Referentie", "Categorie"])
        else:
            w.writerow(["Datum", "Omschrijving", "Bedrag"])
        for i, t in enumerate(rows):
            base = [t.day.strftime("%m/%d/%Y"), descr(t), _dec_comma(-t.amount)]
            if extended:
                extra = "Route: Van: AMSTERDAM\nNaar: LISBON\nPassagier: Example Alex" if "KLM" in t.name else ""
                addr = f"{t.name}\nSOMESTREET 1\nAMSTERDAM" if t.city else ""
                base += [extra, descr(t), addr, "", "1000 AA" if t.city else "", "NETHERLANDS (THE)" if t.city else "",
                         f"'AT26000000000001{i:04d}'", "Miscellaneous-Other" if t.kind == SPENDING else ""]
            w.writerow(base)
    return len(rows)


def env_text() -> str:
    lines = ["# Synthetic demo accounts (generated by `hishob demo-data`)"]
    for alias, iban in ACCOUNTS.items():
        extra = f",{ABN_NUMBER[alias]}" if alias in ABN_NUMBER else ""
        lines.append(f"ACCOUNT_{alias}={iban}{extra}")
    lines.append(f"CARD_ALIAS={CARD}")
    lines.append(f"OWNER_NAMES={OWNER},A. Example")
    return "\n".join(lines) + "\n"


def generate(out: Path, seed: int = 42, overlap: bool = False) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    txs = build(seed)
    files: dict[str, int] = {}

    files["salary_and_current_accounts.csv"] = write_abn(txs, out / "salary_and_current_accounts.csv")
    for acct, name in (("EVERYDAY", "everyday_account"), ("FUN_MONEY", "fun_money_account"),
                       ("INVESTING", "investing_account"), ("SPARE", "spare_account")):
        fn = f"{name}.csv"
        files[fn] = write_bunq(txs, acct, out / fn)

    amex = [t for t in txs if t.account == CARD]
    for k in range(1, 13):
        end = date(YEAR, k, 27)
        start_m = end.replace(day=1) - timedelta(days=1)
        start = date(start_m.year, start_m.month, 28)
        stm = [t for t in amex if start <= t.day <= end]
        fn = f"card_statement_{calendar.month_name[end.month].lower()}.csv"       # named after the month the statement closes
        files[fn] = write_amex(stm, out / fn, extended=(k == 9))      # the Sept statement uses the extended export

    if overlap:   # last two months of ABN again, for the de-duplication tests (sub-folder: not read by default)
        sub = out / "overlap"
        sub.mkdir(exist_ok=True)
        late = [t for t in txs if t.account in ABN_NUMBER and t.day >= date(YEAR, 11, 1)]
        write_abn(late, sub / "salary_and_current_accounts_late.csv")

    (out / "demo.env").write_text(env_text())

    def total(pred) -> D:
        return sum((t.amount for t in txs if pred(t)), D(0))

    by_cat_spend: dict[str, D] = {}
    for t in txs:
        if t.kind == SPENDING:
            by_cat_spend[t.category] = by_cat_spend.get(t.category, D(0)) - t.amount
    by_cat_income: dict[str, D] = {}
    for t in txs:
        if t.kind == INCOME:
            by_cat_income[t.category] = by_cat_income.get(t.category, D(0)) + t.amount
    card = [t for t in txs if t.kind == CARD_PAYMENT and t.account == CARD]
    truth = {
        "seed": seed,
        "date_from": min(t.day for t in txs).isoformat(),
        "date_to": max(t.day for t in txs).isoformat(),
        "n_transactions": len(txs),
        "files": files,
        "income": str(total(lambda t: t.kind == INCOME)),
        "spending": str(-total(lambda t: t.kind == SPENDING)),
        "invested": str(-total(lambda t: t.kind == INVESTMENT)),
        "income_by_category": {k: str(v) for k, v in by_cat_income.items()},
        "spend_by_category": {k: str(v) for k, v in by_cat_spend.items()},
        "transfer_count": sum(1 for t in txs if t.kind == TRANSFER and t.amount < 0),
        "transfer_volume": str(-total(lambda t: t.kind == TRANSFER and t.amount < 0)),
        "card_payment_count": len(card),
        "card_payment_volume": str(sum((abs(t.amount) for t in card), D(0))),
        "rows": [{"date": t.day.isoformat(), "account": t.account, "amount": str(t.amount), "kind": t.kind, "category": t.category,
                  "name": t.name} for t in txs],
    }
    (out / "truth.json").write_text(json.dumps(truth, indent=1))
    return truth


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="hishob demo-data", description="Write synthetic bank exports (no real data).")
    ap.add_argument("--out", "-o", type=Path, default=Path("demo"))
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--overlap", action="store_true", help="also write an overlapping ABN export in overlap/")
    args = ap.parse_args(argv)
    truth = generate(args.out, args.seed, args.overlap)
    print(f"Wrote {len(truth['files'])} files, {truth['n_transactions']} transactions, "
          f"{truth['date_from']} to {truth['date_to']} -> {args.out}/")
    print(f"Run:  uv run python -m hishob --input {args.out} --env {args.out}/demo.env --rules examples/rules.demo.toml")
    return 0
