"""Demo mode: a throw-away database filled with the synthetic exports, so the app can be tried without touching real data.

Never reads your .env, your rules.local.toml or your real database; everything lives in a temp folder that is deleted on exit.
"""
from __future__ import annotations

import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from ..classify import Classifier, load_rules
from ..config import load_settings
from ..demo_data import generate
from ..parsers import load_directory
from ..reclassify import reclassify
from ..store import Store

ROOT = Path(__file__).resolve().parent.parent.parent


@dataclass
class Demo:
    folder: Path
    db: Path
    env: Path
    rules: list

    def cleanup(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)


def sweep_stale(older_than_s: float = 86400, tmp: Path | None = None) -> None:
    """A demo killed by SIGTERM cannot clean up after itself (Ctrl+C does): remove leftovers from earlier runs (a day old, so a running demo is safe)."""
    root = tmp or Path(tempfile.gettempdir())
    for d in root.glob("hishob-demo-*"):
        try:
            if d.is_dir() and time.time() - d.stat().st_mtime > older_than_s:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def build_demo() -> Demo:
    sweep_stale()
    folder = Path(tempfile.mkdtemp(prefix="hishob-demo-"))
    try:
        exports = folder / "exports"
        generate(exports, seed=42)
        env = exports / "demo.env"
        settings = load_settings(env)
        rules = load_rules([ROOT / "examples" / "rules.demo.toml", ROOT / "rules.toml"])   # explicit files: never rules.local.toml
        db = folder / "demo.db"
        with Store(db) as store:
            store.import_loaded(load_directory(exports, settings.registry), settings.registry)
            reclassify(store, Classifier(rules, settings.registry, settings.owner_names))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return Demo(folder, db, env, rules)
