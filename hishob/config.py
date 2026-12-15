"""Settings come from an env file (and, optionally, real environment variables)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .accounts import AccountRegistry


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        values[key.strip()] = val
    return values


@dataclass
class Settings:
    registry: AccountRegistry
    owner_names: list[str] = field(default_factory=list)
    one_off_min: Decimal = Decimal(500)       # ONE_OFF_MIN: suggest one-offs from this amount up ...
    one_off_factor: Decimal = Decimal(3)      # ONE_OFF_FACTOR: ... and from this multiple of the category's median


def _decimal(values: dict[str, str], key: str, default: Decimal) -> Decimal:
    try:
        v = Decimal(values.get(key, "").strip() or default)
    except InvalidOperation:
        raise ValueError(f"{key} must be a number") from None
    if v <= 0:
        raise ValueError(f"{key} must be above 0")
    return v


def load_settings(env_path: Path) -> Settings:
    if not env_path.is_file():
        raise FileNotFoundError(
            f"Env file not found: {env_path}\n"
            "Copy .env.example to .env and fill in your account numbers."
        )
    values = parse_env_file(env_path)
    for k, v in os.environ.items():  # real env vars win (handy for Docker later)
        if k.startswith("ACCOUNT_") or k in ("OWNER_NAMES", "CARD_ALIAS", "ONE_OFF_MIN", "ONE_OFF_FACTOR"):
            values[k] = v

    mapping: dict[str, list[str]] = {}
    for key, val in values.items():
        if key.startswith("ACCOUNT_") and val.strip():
            alias = key[len("ACCOUNT_"):]
            mapping[alias] = [p.strip() for p in val.split(",") if p.strip()]
    owners = [n.strip() for n in values.get("OWNER_NAMES", "").split(",") if n.strip()]
    card = re.sub(r"\W+", "_", values.get("CARD_ALIAS", "").strip()).strip("_").upper() or "AMEX"
    return Settings(registry=AccountRegistry(mapping, card_alias=card), owner_names=owners,
                    one_off_min=_decimal(values, "ONE_OFF_MIN", Decimal(500)), one_off_factor=_decimal(values, "ONE_OFF_FACTOR", Decimal(3)))
