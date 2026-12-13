from pathlib import Path
from types import SimpleNamespace

import pytest

from hishob.analysis import analyse
from hishob.classify import Classifier, load_rules
from hishob.config import load_settings
from hishob.demo_data import generate
from hishob.parsers import load_directory

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def demo(tmp_path_factory):
    """Synthetic exports + the generator's own ground truth, run through the whole pipeline."""
    out = tmp_path_factory.mktemp("demo")
    truth = generate(out, seed=42, overlap=True)
    settings = load_settings(out / "demo.env")
    loaded = load_directory(out, settings.registry)
    # explicit rule files only: the developer's personal rules.local.toml must not leak into tests
    rules = load_rules([ROOT / "examples" / "rules.demo.toml", ROOT / "rules.toml"])
    Classifier(rules, settings.registry, settings.owner_names).classify_all(loaded.transactions)
    analysis = analyse(loaded.transactions, loaded.files, loaded.unrecognised, loaded.unmapped_accounts)
    return SimpleNamespace(dir=out, truth=truth, loaded=loaded, analysis=analysis, settings=settings, rules=rules)
