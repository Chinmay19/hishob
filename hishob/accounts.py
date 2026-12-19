"""Resolve raw account numbers found in the files to the aliases defined in .env."""
from __future__ import annotations

import re

_IBAN_TAIL = re.compile(r"(\d{6,})$")


def normalize(raw: str) -> str:
    return re.sub(r"\s+", "", raw or "").upper()


def mask(raw: str) -> str:
    """Never print a full account number anywhere: keep only the last 4 characters."""
    n = normalize(raw)
    return f"…{n[-4:]}" if n else ""


def _numeric_key(n: str) -> str:
    """Digits-only key so an ABN numeric account number matches its IBAN."""
    if n.isdigit():
        return n.lstrip("0")
    m = _IBAN_TAIL.search(n)
    return m.group(1).lstrip("0") if m else ""


def account_key(raw: str) -> str:
    """Stable identity of an account across exports: the numeric tail (so a plain ABN number and its IBAN agree), else the text."""
    n = normalize(raw)
    return _numeric_key(n) or n


class AccountRegistry:
    def __init__(self, mapping: dict[str, list[str]], card_alias: str = "AMEX"):
        self.card_alias = card_alias       # name shown for the credit-card export (it carries no account number)
        self._exact: dict[str, str] = {}
        self._digits_to_alias: dict[str, str] = {}   # registered as a plain number
        self._iban_to_alias: dict[str, str] = {}     # registered as an IBAN, keyed by its numeric tail
        self.aliases = list(mapping)
        for alias, values in mapping.items():
            for v in values:
                n = normalize(v)
                if not n:
                    continue
                self._exact[n] = alias
                key = _numeric_key(n)
                if len(key) >= 6:
                    target = self._digits_to_alias if n.isdigit() else self._iban_to_alias
                    target.setdefault(key, alias)

    def __bool__(self) -> bool:
        return bool(self._exact)

    def known_forms(self) -> dict[str, str]:
        """Every normalised account-number string that `resolve` maps to an alias, as far as it can be listed: each
        registered value, plus the plain-number forms of a registered IBAN (with and without leading zeros). The IBAN
        form of a number registered as plain digits cannot be listed, because the bank code is not known."""
        forms: dict[str, str] = {}
        for n, alias in self._exact.items():
            forms.setdefault(n, alias)
        for key, alias in self._iban_to_alias.items():
            for width in range(len(key), 19):                  # any zero padding up to 18 digits
                forms.setdefault(key.zfill(width), alias)
        return forms

    def numbers(self, alias: str) -> list[str]:
        """The account numbers registered for an alias (normalised), in the order they were given."""
        return [n for n, a in self._exact.items() if a == alias]

    def plain_number_aliases(self) -> set[str]:
        """Aliases with a value registered as plain digits: their IBAN form cannot be listed by `known_forms`."""
        return set(self._digits_to_alias.values())

    def resolve(self, raw: str) -> str | None:
        n = normalize(raw)
        if not n:
            return None
        if n in self._exact:
            return self._exact[n]
        # Fallback only bridges "plain account number" <-> IBAN (ABN exports can use
        # either). Two different IBANs are never fuzzy-matched.
        key = _numeric_key(n)
        if len(key) < 6:
            return None
        return (self._iban_to_alias if n.isdigit() else self._digits_to_alias).get(key)


def pretty(alias: str) -> str:
    return alias.replace("_", " ").title().replace("Abn", "ABN").replace("Amex", "Amex")
