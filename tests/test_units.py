from decimal import Decimal as D

import pytest

from hishob.accounts import AccountRegistry, mask
from hishob.config import load_settings, parse_env_file
from hishob.parsers import ABN, AMEX, BUNQ, detect_format, parse_abn_description, parse_amount


@pytest.mark.parametrize("text,expected", [
    ("1.159,51", "1159.51"), ("1159,51", "1159.51"), ("-454,38", "-454.38"),
    ("-1,174.96", "-1174.96"), ("-16.99", "-16.99"), ("8920,49", "8920.49"), ("6,50", "6.50"),
])
def test_parse_amount(text, expected):
    assert parse_amount(text) == D(expected)


def test_detect_format():
    assert detect_format("accountNumber;mutationcode;transactiondate;valuedate;startsaldo;endsaldo;amount;description") == ABN
    assert detect_format('"Date","Interest Date","Amount","Account","Counterparty","Name","Description"') == BUNQ
    assert detect_format("Datum,Omschrijving,Bedrag") == AMEX
    assert detect_format("Datum,Omschrijving,Bedrag,Aanvullende informatie,Categorie") == AMEX
    assert detect_format("a,b,c") is None


def test_abn_sepa_description():
    raw = ("SEPA Overboeking                 IBAN: NL00BUNQ2000000031        BIC: BUNQNL2A"
           "                    Naam: alex example              Kenmerk: NOTPROVIDED")
    assert parse_abn_description(raw) == ("SEPA Overboeking", "alex example", "NL00BUNQ2000000031", "")


def test_abn_sepa_with_description():
    raw = "SEPA Overboeking   IBAN: NL00INGB1   BIC: INGBNL2A   Naam: Northwind   Omschrijving: Salary Jan 2025   Kenmerk: X1"
    assert parse_abn_description(raw)[1:] == ("Northwind", "NL00INGB1", "Salary Jan 2025")


def test_abn_other_known_shapes():
    t, name, acct, _ = parse_abn_description("BEA   NR:XB1234 01.02.26/12.30 Albert Heijn 1234 UTRECHT,PAS123")
    assert (t, name) == ("BEA", "Albert Heijn 1234 UTRECHT")
    t, name, acct, text = parse_abn_description("/TRTP/iDEAL/IBAN/NL00ABNA0000000001/BIC/ABNANL2A/NAME/Shop BV/REMI/order 5/EREF/x")
    assert (t, name, acct, text) == ("iDEAL", "Shop BV", "NL00ABNA0000000001", "order 5")


def test_registry_bridges_plain_number_and_iban_but_not_two_ibans():
    reg = AccountRegistry({"ABN_CURRENT": ["NL00 ABNA 0417 1643 00"], "BUNQ_A": ["NL00BUNQ2000000001"]})
    assert reg.resolve("nl00abna0417164300") == "ABN_CURRENT"
    assert reg.resolve("417164300") == "ABN_CURRENT"           # plain account number
    assert reg.resolve("NL00INGB0417164300") is None           # different IBAN, same tail: no fuzzy match
    assert reg.resolve("") is None
    assert mask("NL00ABNA0417164300") == "…4300"


def test_env_parsing(tmp_path):
    f = tmp_path / ".env"
    f.write_text('# c\nACCOUNT_A="NL1, 123456"\nOWNER_NAMES=A B, C D\nEMPTY=\n')
    assert parse_env_file(f)["ACCOUNT_A"] == "NL1, 123456"
    s = load_settings(f)
    assert s.owner_names == ["A B", "C D"]
    assert s.registry.resolve("123456") == "A"


def test_missing_env_file_is_a_clear_error(tmp_path):
    with pytest.raises(FileNotFoundError, match=".env.example"):
        load_settings(tmp_path / "nope")
