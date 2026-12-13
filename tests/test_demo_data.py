"""The generator itself: deterministic, shaped like the real exports, and contains no real-looking IBANs."""
import csv
import re

from hishob.demo_data import generate

IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z]{4}\d{10}\b")


def test_deterministic_for_a_seed(tmp_path):
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    generate(a, 42)
    generate(b, 42)
    generate(c, 7)
    names = sorted(p.name for p in a.glob("*") if p.is_file())
    assert names == sorted(p.name for p in b.glob("*") if p.is_file())
    assert all((a / n).read_bytes() == (b / n).read_bytes() for n in names)
    assert (a / "truth.json").read_bytes() != (c / "truth.json").read_bytes()


def test_only_obviously_fake_ibans(demo):
    for p in demo.dir.rglob("*"):
        if p.is_file():
            for m in IBAN.findall(p.read_text()):
                assert m[2:4] == "00", f"{p.name}: {m} looks like a real IBAN"


def test_abn_balance_chain_is_continuous(demo):
    chain: dict[str, str] = {}
    with (demo.dir / "salary_and_current_accounts.csv").open(newline="") as fh:
        rows = list(csv.reader(fh, delimiter=";"))[1:]
    for acct, *_rest, start, end, _amount, _desc in rows:
        if acct in chain:
            assert chain[acct] == start, f"balance chain broken for {acct}"
        chain[acct] = end
    assert len(chain) == 2


def test_abn_uses_plain_account_numbers(demo):
    first = (demo.dir / "salary_and_current_accounts.csv").read_text().splitlines()[1]
    assert first.split(";")[0].isdigit()


def test_awkward_shapes_are_present(demo):
    # identical rows on the same day
    dup = [t for t in demo.loaded.transactions if t.account == "EVERYDAY" and str(t.date) == "2025-03-15" and "Albert Heijn 1342" in t.counterparty_name and str(t.amount) == "-7.00"]
    assert len(dup) == 2
    # multi-line quoted cells in the extended Amex export
    ext = (demo.dir / "card_statement_september.csv").read_text()
    assert ext.startswith("Datum,Omschrijving,Bedrag,Aanvullende informatie") and '"UBER EATS\nSOMESTREET 1\nAMSTERDAM"' in ext
    # header-only bunq file
    assert (demo.dir / "spare_account.csv").read_text().count("\n") == 1
