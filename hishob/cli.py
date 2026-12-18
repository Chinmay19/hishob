"""Command line entry point.

  python -m hishob --input DIR --env FILE [--out report.pdf]      one-shot: CSVs -> PDF (no database)
  python -m hishob import --input DIR --env FILE [--db FILE] [--rules F]  add exports to the SQLite store and label them (safe to repeat)
  python -m hishob reclassify --env FILE [--db FILE] [--dry-run]  re-label stored transactions from the current rules
  python -m hishob report --env FILE [--db FILE] [--out ...]      PDF from the stored labels
  python -m hishob serve [--db FILE] [--env FILE] [--port N]      local web app at http://127.0.0.1:8000 (this computer only)
  python -m hishob serve --demo [--port N]                        the same app on throw-away synthetic data (touches nothing of yours)
  python -m hishob demo-data --out DIR                            synthetic exports
"""
from __future__ import annotations

import argparse
import secrets
import sys
from datetime import date, datetime
from pathlib import Path

from . import integrity
from .analysis import analyse
from .classify import Classifier, load_rules
from .config import load_settings
from .corrections import classifier_for
from .parsers import load_directory
from .reclassify import labelled_transactions, reclassify
from .report_pdf import build_pdf
from .store import Store, WrongKeyError

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "hishob.db"


def _date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def _load_env(path: Path):
    try:
        settings = load_settings(path)
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        return None
    for w in settings.warnings:
        print(f"Warning: {w}", file=sys.stderr)
    if not settings.registry:
        print(f"Warning: no ACCOUNT_* entries in {path}; transfers between your own accounts cannot be recognised.", file=sys.stderr)
    return settings


def _rules(extra: list[Path]):
    rule_files = list(extra)
    local = ROOT / "rules.local.toml"
    if local.is_file() and local not in rule_files:
        rule_files.append(local)
    return load_rules(rule_files + [ROOT / "rules.toml"])   # personal rules first so they win


def _make_report(txs, files, unrecognised, unmapped, out: Path | None, view: str = "everything") -> int:
    """`txs` must already carry kind / category / merchant."""
    analysis = analyse(txs, files, unrecognised, unmapped, view=view)
    out = out or ROOT / "reports" / f"spending-report-{date.today():%Y-%m-%d}.pdf"
    build_pdf(analysis, out)
    # Console output is deliberately aggregate-only: file names and counts, never transaction content.
    print(f"{len(txs)} transactions, {analysis.start} to {analysis.end}")
    print(f"Report written to {out}")
    return 0


def _dedupe(loaded, registry) -> list:
    """Drop the rows that overlapping exports list twice, with exactly the rules the database uses on import.
    The throw-away database lives in memory only, under a random key."""
    with Store(":memory:", secret=secrets.token_bytes(32)) as mem:
        mem.import_loaded(loaded, registry)
        return mem.load_transactions()


def _classifier(settings, extra_rules: list[Path], store: Store) -> Classifier:
    return classifier_for(store, _rules(extra_rules), settings.registry, settings.owner_names)   # rules made in the app count too


def _add_common(ap: argparse.ArgumentParser, with_input: bool) -> None:
    if with_input:
        ap.add_argument("--input", "-i", type=Path, required=True, help="folder with the exported CSV files (top level only)")
    ap.add_argument("--env", "-e", type=Path, default=ROOT / ".env", help="env file with your ACCOUNT_* numbers (default: .env)")


def _print_load(loaded) -> None:
    for name in loaded.unrecognised:
        print(f"  skipped {name}: unrecognised format")
    if loaded.unmapped_accounts:
        print("  warning: account numbers not in env file (last 4): " + ", ".join(sorted(loaded.unmapped_accounts)))


def cmd_import(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="hishob import", description="Add exports to the local database. Re-running or overlapping exports never create duplicates.")
    _add_common(ap, True)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB, help=f"database file (default: {DEFAULT_DB.relative_to(ROOT)})")
    ap.add_argument("--rules", "-r", type=Path, action="append", default=[],
                    help="extra rules TOML, as for `reclassify`; given, every unlocked label is refreshed, otherwise only new and re-linked rows are labelled; repeatable")
    args = ap.parse_args(argv)
    settings = _load_env(args.env)
    if settings is None:
        return 2
    if not args.input.is_dir():
        print(f"Input folder not found: {args.input}", file=sys.stderr)
        return 2
    loaded = load_directory(args.input, settings.registry)
    with Store(args.db) as store:
        results = store.import_loaded(loaded, settings.registry)
        relabel = reclassify(store, _classifier(settings, args.rules, store), relink=True, only_unlabelled=not args.rules,
                             relinked_ids=[i for r in results for i in r.relinked_ids])   # label new rows, apply an .env fix; --rules refreshes all
        total, first, last = store.summary()
        unmapped = store.unmapped_accounts()
        checks = integrity.check(labelled_transactions(store, _classifier(settings, args.rules, store))[0])
    for r in results:
        note = "already imported, nothing new" if r.seen_before and not r.new else f"{r.new} new, {r.duplicates} already stored"
        extra = f", {r.relinked} re-linked after .env change" if r.relinked else ""
        print(f"  {r.name}: {r.source}, {r.rows} rows: {note}{extra}")
    for name in loaded.unrecognised:
        print(f"  skipped {name}: unrecognised format")
    if unmapped:
        print("  warning: account numbers not in env file (last 4): " + ", ".join(sorted(unmapped)))
    for line in relabel.describe():                     # aggregate-only, like `reclassify`
        print(f"  {line}")
    print(f"Database now holds {total} transactions" + (f", {first} to {last}" if total else ""))
    if checks.findings:                                 # counts only: the details are on the imports page and in the PDF
        print(f"  integrity: {len(checks.warnings)} warning(s), {len(checks.findings) - len(checks.warnings)} note(s); "
              "see the imports page (`serve`) or the PDF report")
    return 0 if results or loaded.unrecognised else 1


def cmd_reclassify(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="hishob reclassify", description="Re-label every stored transaction from the current rules. "
                                 "Labels you set by hand (locked) are never changed. Transactions are not modified, except that "
                                 "links to your own accounts are refreshed from the current env file.")
    _add_common(ap, False)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--rules", "-r", type=Path, action="append", default=[])
    ap.add_argument("--dry-run", action="store_true", help="show what would change without saving")
    args = ap.parse_args(argv)
    if not args.db.is_file():
        print(f"No database at {args.db}. Run:  python -m hishob import --input <folder> --env <file>", file=sys.stderr)
        return 2
    settings = _load_env(args.env)
    if settings is None:
        return 2
    with Store(args.db) as store:
        result = reclassify(store, _classifier(settings, args.rules, store), dry_run=args.dry_run, relink=True)
    print(f"{result.total} transactions" + (" (dry run, nothing saved)" if args.dry_run else ""))
    for line in result.describe():                      # aggregate-only: counts and category names, never descriptions
        print(f"  {line}")
    return 0


def cmd_report(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="hishob report", description="Build the PDF from everything in the local database.")
    _add_common(ap, False)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--out", "-o", type=Path, default=None)
    ap.add_argument("--rules", "-r", type=Path, action="append", default=[])
    ap.add_argument("--from", dest="date_from", type=_date)
    ap.add_argument("--to", dest="date_to", type=_date)
    ap.add_argument("--view", choices=["everything", "habits"], default="everything",
                    help="habits: leave out the transactions you marked one-off (they are still listed)")
    args = ap.parse_args(argv)
    if not args.db.is_file():
        print(f"No database at {args.db}. Run:  python -m hishob import --input <folder> --env <file>", file=sys.stderr)
        return 2
    settings = _load_env(args.env)
    if settings is None:
        return 2
    with Store(args.db) as store:
        txs, unlabelled = labelled_transactions(store, _classifier(settings, args.rules, store), args.date_from, args.date_to)
        files, unmapped = store.files(), store.unmapped_accounts()
    if not txs:
        print("No transactions in the database for that date range.", file=sys.stderr)
        return 1
    if unlabelled:
        print(f"  {unlabelled} transactions have no stored label yet and were classified on the fly; run `reclassify` to save them.")
    return _make_report(txs, files, [], unmapped, args.out, args.view)


def bind_host(env: dict | None = None, in_container: bool | None = None) -> str:
    """127.0.0.1, always, outside a container. Inside one, loopback cannot be reached from the host, so the image sets
    HISHOB_IN_CONTAINER=1 and listens on all of the container's interfaces; compose.yaml publishes the port on the host's
    127.0.0.1 only, and the app still refuses any Host header that is not loopback. Both conditions are needed, so the
    variable alone never opens the app on a normal machine."""
    import os
    env = os.environ if env is None else env
    if in_container is None:
        in_container = Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()
    return "0.0.0.0" if env.get("HISHOB_IN_CONTAINER") == "1" and in_container else "127.0.0.1"


def cmd_serve(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="hishob serve", description="Local web app. It listens on 127.0.0.1 only; there is deliberately no --host option "
                                 "(a container is the one exception, see bind_host).")
    _add_common(ap, False)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--demo", action="store_true", help="try the app on synthetic data in a temporary database (deleted on exit); "
                    "never reads your .env, rules.local.toml or real database")
    args = ap.parse_args(argv)
    if args.demo and (args.db != DEFAULT_DB or args.env != ROOT / ".env"):
        ap.error("--demo uses its own throw-away data; do not combine it with --db or --env")
    import uvicorn

    from .web.app import create_app
    demo = None
    try:
        if args.demo:
            from .web.demo import build_demo
            demo = build_demo()
            app = create_app(demo.db, demo.env, rules=lambda: demo.rules, demo=True)
            print("DEMO MODE: synthetic data in a temporary database; your real data is not used. It is deleted when you stop the app.")
        else:
            app = create_app(args.db, args.env)
        host = bind_host()
        if host == "127.0.0.1":
            print(f"hishob is running at http://127.0.0.1:{args.port}  (Ctrl+C to stop; reachable from this computer only)")
        else:
            print(f"hishob is running in a container on port {args.port}; publish it on 127.0.0.1 only (see compose.yaml)")
        uvicorn.run(app, host=host, port=args.port, log_level="warning")
    finally:
        if demo:
            demo.cleanup()
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except WrongKeyError as e:
        print(e, file=sys.stderr)
        return 2


def _main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "demo-data":          # python -m hishob demo-data --out demo
        from .demo_data import main as demo_main
        return demo_main(argv[1:])
    if argv and argv[0] == "import":
        return cmd_import(argv[1:])
    if argv and argv[0] == "serve":
        return cmd_serve(argv[1:])
    if argv and argv[0] == "reclassify":
        return cmd_reclassify(argv[1:])
    if argv and argv[0] == "report":
        return cmd_report(argv[1:])

    ap = argparse.ArgumentParser(prog="hishob", description="Local spending report from ABN AMRO / bunq / Amex exports.")
    _add_common(ap, True)
    ap.add_argument("--out", "-o", type=Path, default=None, help="PDF path (default: reports/spending-report-<today>.pdf)")
    ap.add_argument("--rules", "-r", type=Path, action="append", default=[], help="extra rules TOML (checked before defaults); repeatable")
    ap.add_argument("--from", dest="date_from", type=_date, help="only transactions on/after YYYY-MM-DD")
    ap.add_argument("--to", dest="date_to", type=_date, help="only transactions on/before YYYY-MM-DD")
    args = ap.parse_args(argv)

    settings = _load_env(args.env)
    if settings is None:
        return 2
    if not args.input.is_dir():
        print(f"Input folder not found: {args.input}", file=sys.stderr)
        return 2
    loaded = load_directory(args.input, settings.registry)
    if not loaded.transactions:
        print("No transactions found. Check --input (only top-level *.csv files are read).", file=sys.stderr)
        return 1
    try:
        deduped = _dedupe(loaded, settings.registry)
    except ValueError:                                  # e.g. a sub-cent amount; say nothing about the content
        print("An export could not be read: it holds an amount the bank format does not allow. Check the CSV is unmodified.", file=sys.stderr)
        return 2
    if len(deduped) < len(loaded.transactions):
        print(f"  skipped {len(loaded.transactions) - len(deduped)} rows that overlapping exports list twice")
    txs = [t for t in deduped
           if (not args.date_from or t.date >= args.date_from) and (not args.date_to or t.date <= args.date_to)]
    if not txs:
        print("No transactions inside the requested date range.", file=sys.stderr)
        return 1
    for f in loaded.files:
        print(f"  read {f.name}: {f.source}, {f.rows} rows")
    _print_load(loaded)
    Classifier(_rules(args.rules), settings.registry, settings.owner_names).classify_all(txs)
    return _make_report(txs, loaded.files, loaded.unrecognised, loaded.unmapped_accounts, args.out)
