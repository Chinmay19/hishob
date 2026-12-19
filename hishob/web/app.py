"""Web app: dashboard and import page. Everything runs on this machine; nothing is fetched from or sent to the internet.

Security basics even though it is local: loopback-only Host/Origin check (DNS rebinding), a per-process CSRF token on every POST,
a strict Content-Security-Policy, no caching, upload size limit. Console/log output never contains transaction content.
"""
from __future__ import annotations

import hmac
import secrets
import tempfile
from collections import Counter
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from .. import corrections as fixes
from .. import events as evs
from .. import inbox as needs
from .. import integrity
from .. import oneoffs as once
from .. import profile as prof
from .. import splits as spl
from ..accounts import AccountRegistry
from ..analysis import EVERYTHING, HABITS, analyse, pieces
from ..config import Settings, load_settings
from ..core.life import Life, LifeError
from ..models import SPENDING
from ..parsers import load_directory
from ..reclassify import labelled_rows, labelled_transactions, reclassify
from ..store import Store, WrongKeyError
from . import widgets as viz

HERE = Path(__file__).parent
LOOPBACK = {"127.0.0.1", "localhost", "[::1]"}
MAX_UPLOAD = 20 * 1024 * 1024                      # bytes per file; a year of bank exports is well under 1 MB
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")


def _host_ok(value: str) -> bool:
    return urlsplit("//" + value).hostname in {h.strip("[]") for h in LOOPBACK} if value else False


def eur(x: Decimal | int | float) -> str:
    x = Decimal(x).quantize(Decimal(1))                       # round first, so a tiny negative is "€0", not "-€0"
    return f"{'-' if x < 0 else ''}€{abs(x):,}"


def eur2(x: Decimal | int | float) -> str:
    x = Decimal(x).quantize(Decimal("0.01"))
    return f"{'-' if x < 0 else ''}€{abs(x):,.2f}"


_RULE_FILES = {"rules.toml": "built-in rule", "rules.local.toml": "your rules file"}
_REASONS = {"own-account": "your own account", "owner-name": "your name", "default": "no rule matched", "manual": "set by you"}


def why(reason: str) -> str:
    """A label's reason in a few words for the Why column; the page keeps the exact reason in a tooltip."""
    if reason.startswith("rule:user:"):
        return "your rule"
    if reason.startswith("rule:"):
        file = reason[5:].rsplit(":", 1)[0]
        return _RULE_FILES.get(file, "rule file")
    if reason.startswith("context:"):
        return "profile"
    return _REASONS.get(reason, reason)


def _biggest(txs, fixed: set[str], habits: bool, n: int = 6) -> list:
    """The month's biggest spending payments (your counted part), leaving out fixed costs: merchants that recur across
    all your data. One month alone cannot tell rent from a big purchase."""
    counted = [x for t in txs if not t.repayment and not (habits and t.one_off) for x in pieces(t)]
    return sorted((t for t in counted if t.kind == SPENDING and t.amount < 0 and t.merchant not in fixed), key=lambda t: t.amount)[:n]


def _year_cost(trips, year: int) -> Decimal:
    """What events that ended in `year` cost you."""
    return sum((m.yours for _, m, _ in trips if m.last and m.last.year == year), Decimal(0))


class CorrectionIn(BaseModel):
    scope: Literal["this", "merchant", "contains"]
    category: str = Field(max_length=200)
    txn_ids: list[int] = Field(min_length=1, max_length=20_000)      # an inbox group can hold every row of one merchant
    text: str = Field("", max_length=200)
    new_kind: Literal["spending", "income"] = "spending"


class UndoIn(BaseModel):
    token: str = Field(max_length=64)


class TrackIn(BaseModel):
    txn_ids: list[int] = Field(min_length=1, max_length=20_000)
    one_off: bool = False
    note: str = Field("", max_length=400)
    event: str = Field("", max_length=200)
    share: Literal["all", "split", "amount"] = "all"
    people: int = Field(0, ge=0, le=1000)
    share_amount: Decimal | None = Field(None, ge=0, le=10_000_000)
    repayment: bool = False
    category: str = Field("", max_length=200)          # optional: move these transactions to this category too ("only this")


class ProfileIn(BaseModel):
    type: Literal["income", "transfer", "person"]
    name: str = Field(max_length=200)
    pattern: str = Field(max_length=200)
    category: str = Field(max_length=200)
    kind: Literal["spending", "income", "transfer", "investment"]
    amount: Decimal | None = Field(None, gt=0, lt=10_000_000)
    tolerance_pct: float = Field(10.0, ge=0, le=100)
    day_from: int | None = Field(None, ge=1, le=31)
    day_to: int | None = Field(None, ge=1, le=31)
    account: str = Field("", max_length=40)


class SplitIn(BaseModel):
    name: str = Field(max_length=200)
    pattern: str = Field(max_length=200)
    account: str = Field("", max_length=40)
    currency: str = Field("", max_length=10)
    rate: str = Field("", max_length=30)                 # units of the currency per 1 EUR (optional)
    rate_from: str = Field("", max_length=10)            # yyyy-mm-dd
    parts: list[dict] = Field(min_length=1, max_length=10)


class RateIn(BaseModel):
    rate: str = Field(max_length=30)
    rate_from: str = Field(max_length=10)


class ManualSplitIn(BaseModel):
    parts: list[dict] | None = Field(None, max_length=10)     # None: back to the rule


class TargetIn(BaseModel):
    amount: Decimal | None = Field(None, ge=0, lt=10_000_000)


class TransferIn(BaseModel):
    txn_ids: list[int] = Field(min_length=1, max_length=2_000)


PAGE_SIZE = 50


def create_app(db_path: Path, env_path: Path, rules: Callable[[], list] | None = None, demo: bool = False) -> FastAPI:
    """`rules` returns the classifier rules (default: the project's rules.toml plus your rules.local.toml)."""
    if rules is None:
        from ..cli import _rules
        rules = lambda: _rules([])                       # noqa: E731

    app = FastAPI(title="hishob", docs_url=None, redoc_url=None, openapi_url=None)
    templates = Jinja2Templates(directory=str(HERE / "templates"))
    templates.env.filters["eur"] = eur
    templates.env.filters["eur2"] = eur2
    templates.env.filters["monthname"] = lambda ym: viz.month_label(ym).split()[0]
    templates.env.filters["why"] = why
    templates.env.globals.update(group_of=viz.group_of, icon_of=viz.icon_of, icons=viz.ICONS)
    token = secrets.token_urlsafe(32)                    # per process: a page from another origin cannot read it

    def settings() -> Settings | None:
        try:
            return load_settings(env_path)
        except FileNotFoundError:
            return None

    def classifier(s: Settings | None, store: Store, extra: list | None = None):
        """Rules made in the app first, then the rule files (see corrections.classifier_for)."""
        return fixes.classifier_for(store, rules(), s.registry if s else AccountRegistry({}), s.owner_names if s else [], extra)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not _host_ok(request.headers.get("host", "")):
            return PlainTextResponse("Bad host", status_code=400)
        origin = request.headers.get("origin")
        if origin and not _host_ok(urlsplit(origin).netloc):
            return PlainTextResponse("Bad origin", status_code=403)
        if request.method not in ("GET", "HEAD") and not hmac.compare_digest(request.headers.get("x-csrf-token", "").encode(), token.encode()):
            return PlainTextResponse("Missing or wrong CSRF token", status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(WrongKeyError)
    async def wrong_key(request: Request, exc: WrongKeyError):
        return PlainTextResponse(str(exc), status_code=500)    # names files only, never data

    def page(request: Request, name: str, status: int = 200, **ctx):
        return templates.TemplateResponse(request, name, {"csrf": token, "demo": demo, **ctx}, status_code=status)

    life_path = db_path.with_name("life.db")             # the shared core (G1): reached only through its service API

    @app.get("/")
    def dashboard(request: Request, view: str = EVERYTHING, tab: str = "month", month: str = ""):
        view = HABITS if view == HABITS else EVERYTHING
        tab = "lifetime" if tab == "lifetime" else "month"
        s = settings()
        with Store(db_path) as store:
            rows = labelled_rows(store, classifier(s, store))
            files = store.files()
            notes = store.annotations()
            cats = sorted(fixes.category_kinds(store), key=str.casefold)
        if not rows:
            return page(request, "dashboard.html", analysis=None, unlabelled=0)
        unlabelled = sum(1 for r in rows if not r.stored)
        a = analyse([r.tx for r in rows], files, view=view)
        with Life(life_path) as life:
            names = {e.id: e.name for e in life.events()}
            ev_of = {t: names.get(e, "") for t, e in once.events_by_txn(life).items()}
            trips = [x for x in evs.summaries(life, rows) if x[2]]
        ids = {id(r.tx): r.txn_id for r in rows}
        one_offs = [(ids[id(t)], t, ev_of.get(ids[id(t)], "")) for t in a.one_offs]
        recurring = {r.merchant for r in analyse([r.tx for r in rows], view=HABITS).recurring}
        by_id = {r.txn_id: r for r in rows}
        suggestions = [(by_id[x.txn_id], x.reason) for x in
                       once.suggest(rows, recurring, s.one_off_min if s else once.MIN_AMOUNT, s.one_off_factor if s else once.FACTOR)][:10]
        habits = view == HABITS
        nav = viz.month_nav(a, month) if tab == "month" else None
        tab = "month" if nav is not None else "lifetime"            # no month to show: the lifetime view
        common = dict(analysis=a, unlabelled=unlabelled, view=view, tab=tab, events=sorted(set(names.values()), key=str.casefold),
                      track={i: (ev_of.get(i, ""), notes[i].note if i in notes else "") for i in set(notes) | set(ev_of)}, categories=cats)
        if nav is not None:
            in_month = [r.tx for r in rows if r.tx.month == nav.month]
            ma = analyse(in_month, view=view) if any(not (habits and t.one_off) for t in in_month) else None
            slices = viz.donut(a, nav.month)
            slice_of = {c: sl.key for sl in slices for c in sl.categories}
            return page(request, "dashboard.html", **common, nav=nav, mkpis=viz.month_kpis(a, nav.month, eur),
                        pace=viz.pace(rows, a, habits, nav.month), slices=slices, wins=viz.windows(a, nav.month, slices, eur),
                        mcats=viz.month_categories(a, nav.month, eur), slice_of=slice_of,
                        payments=viz.month_payments(rows, nav.month, habits),
                        merchants=[(m, viz.group_of(m.category), viz.icon_of(m.category)) for m in ma.top_merchants[:6]] if ma else [],
                        largest=_biggest(in_month, {r.merchant for r in a.recurring}, habits), income_cats=ma.income_by_category if ma else [],
                        one_offs=[x for x in one_offs if x[1].month == nav.month])
        top = a.spend_by_category                              # all of them: each one links to its drill-down
        biggest = max((v for _, v in top), default=Decimal(1)) or Decimal(1)
        top_merchants = [(m, viz.group_of(m.category), viz.icon_of(m.category)) for m in a.top_merchants[:6]]
        fixed_rows = [(r, viz.group_of(r.category), viz.icon_of(r.category)) for r in a.recurring[:8]]
        return page(request, "dashboard.html", **common, top=top, biggest=biggest,
                    kpis=viz.kpis(a, eur), cash=viz.cashflow(a, eur), trends=viz.trends(a, eur), segments=viz.where(a), pace=viz.pace(rows, a, habits),
                    cal=viz.calendar(rows, a, eur, habits), merchants=top_merchants, fixed=fixed_rows,
                    fixed_total=sum((r.monthly for r in a.recurring), Decimal(0)),
                    one_offs=one_offs, suggestions=suggestions, trips=trips[:6], trips_year=_year_cost(trips, a.end.year), owed=evs.owed_overall(rows),
                    months=a.months[-24:], month_max=max((max(m.income, m.spending) for m in a.months[-24:]), default=Decimal(1)) or Decimal(1))

    @app.get("/inbox")
    def inbox_page(request: Request):
        return page(request, "inbox.html")

    @app.get("/inbox/items")
    def inbox_items():
        """The queue as JSON; the page builds its DOM from it with textContent only."""
        s = settings()
        with Store(db_path) as store:
            rows = labelled_rows(store, classifier(s, store))
            ib = needs.build(rows)
            pairs = prof.transfer_pairs(rows)
            by_id = {r.txn_id: r for r in rows}
            categories = fixes.category_kinds(store)
        return {
            "uncategorised_total": str(ib.uncategorised_total), "uncategorised_eur": eur(ib.uncategorised_total),
            "share": round(ib.share * 100, 1), "categories": categories,
            "groups": {c: viz.group_of(c) for c in categories},
            "items": [{"key": i.key, "kind": i.kind, "merchant": i.merchant, "count": i.count, "total": eur2(i.total),
                       "txn_ids": i.txn_ids, "example_id": i.example_id, "has_name": i.has_name, "first": i.first,
                       "last": i.last, "sample": i.sample, "suggestions": i.suggestions} for i in ib.items],
            "pairs": [{"key": f"pair|{p.out_id}|{p.in_id}", "txn_ids": [p.out_id, p.in_id], "date": p.date, "amount": eur2(p.amount),
                       "from_account": p.from_account, "to_account": p.to_account,
                       **prof.pair_details(p, by_id, s.registry if s else None)} for p in pairs],
        }

    @app.post("/inbox/transfer")
    def mark_transfer(body: TransferIn):
        """The user says: these are moves between my own accounts. A manual (locked) label, undoable like a correction."""
        ids = sorted(set(body.txn_ids))
        with Store(db_path) as store:
            known = {i for i, _ in store.load_with_ids()}
            if not set(ids) <= known:
                raise HTTPException(422, "Some of these transactions no longer exist; reload the page.")
            prev = store.labels()
            if any(prev[i].locked for i in ids if i in prev):          # a stale page must not overwrite a label set by hand
                raise HTTPException(409, "One of these already has a label you set by hand; reload the page.")
            store.set_manual_labels(ids, prof.TRANSFER, prof.INTERNAL, prof.INTERNAL)
        app.state.last = {"token": secrets.token_urlsafe(12), "restore": [(i, prev.get(i)) for i in ids]}
        return {"lines": [f"{len(ids)} transaction{'s' if len(ids) != 1 else ''} marked as a move between your own accounts."],
                "undo": app.state.last["token"]}

    def _reclassified(store: Store, s: Settings | None, only_reason: str | None = None) -> list[str]:
        return reclassify(store, classifier(s, store), only_reason=only_reason).describe()

    @app.get("/profile")
    def profile_page(request: Request):
        s = settings()
        with Store(db_path) as store:
            items = store.profile_items()
            target = store.investing_target()
            rows = labelled_rows(store, classifier(s, store))
            categories = fixes.category_kinds(store)
        with Life(life_path) as life:
            people = life.people()
        used = {}
        for r in rows:
            if r.label.reason.startswith("context:"):
                used[r.label.reason] = used.get(r.label.reason, 0) + 1
        with Store(db_path) as store:
            split_rules, manual = store.split_rules(), store.manual_splits()
        return page(request, "profile.html", items=[(it, used.get(f"context:{it.id}", 0), people.get(it.person_id, "")) for it in items],
                    splits=[(rule, _split_matches(rule, rows, manual)) for rule in split_rules],
                    target=target, investing=prof.investing_by_month(rows, target),
                    running=bool(rows) and max(r.tx.date for r in rows).strftime("%Y-%m") == date.today().strftime("%Y-%m"), categories=sorted(categories, key=str.casefold),
                    accounts=sorted({r.tx.account for r in rows if r.tx.account}),
                    payers=_names_seen(rows, incoming=True), payees=_names_seen(rows, incoming=False))

    def _names_seen(rows, *, incoming: bool, n: int = 60) -> list[str]:
        """Counterparty names as the bank writes them, most frequent first: what "Text on the bank line" can pick from."""
        seen = Counter(r.tx.counterparty_name.strip() for r in rows if (r.tx.amount > 0) == incoming and r.tx.counterparty_name.strip())
        return [name for name, _ in seen.most_common(n)]

    def _split_matches(rule, rows, manual, n: int = 6):
        """The latest payments a split rule matches: (row, pieces or None, problem, set by hand)."""
        out = []
        for r in sorted((r for r in rows if rule.matches(r.tx) and r.tx.share is None and not r.tx.repayment),
                        key=lambda r: (r.tx.date, r.txn_id), reverse=True)[:n]:
            if r.txn_id in manual:
                out.append((r, manual[r.txn_id], "", True))
                continue
            try:
                out.append((r, rule.split(r.tx), "", False))
            except spl.SplitError as e:
                out.append((r, None, str(e), False))
        return out

    @app.post("/splits")
    def split_add(body: SplitIn):
        try:
            name, pattern, account, currency, parts = spl.validate_rule(body.name, body.pattern, body.account, body.currency, body.parts)
            rates = [spl.validate_rate(body.rate_from, body.rate)] if body.rate.strip() else []
            if any(p.unit == "fx" for p in parts) and not rates:
                raise spl.SplitError(f"Add the {currency} rate (how many {currency} for 1 euro) and the date it applies from.")
        except spl.SplitError as e:
            raise HTTPException(422, str(e)) from None
        with Store(db_path) as store:
            if account and account not in {tx.account for _, tx in store.load_with_ids()}:
                raise HTTPException(422, "Unknown account.")
            store.add_split_rule(name, pattern, account, currency, parts, rates)
        return {"lines": [f"Split rule \u201c{name}\u201d saved. Every matching payment now counts as its parts."]}

    @app.post("/splits/{rule_id}/rates")
    def split_rate(rule_id: int, body: RateIn):
        try:
            day, rate = spl.validate_rate(body.rate_from, body.rate)
        except spl.SplitError as e:
            raise HTTPException(422, str(e)) from None
        with Store(db_path) as store:
            rule = next((r for r in store.split_rules() if r.id == rule_id), None)
            if rule is None:
                raise HTTPException(404, "No such split rule.")
            store.set_split_rates(rule_id, {**dict(rule.rates), day: rate}.items())
        return {"lines": [f"Rate saved: {rate} {rule.currency} = 1 euro from {day}. Payments before then keep their rate."]}

    @app.post("/splits/{rule_id}/delete")
    def split_delete(rule_id: int):
        with Store(db_path) as store:
            rule = next((r for r in store.split_rules() if r.id == rule_id), None)
            if rule is None:
                raise HTTPException(404, "No such split rule.")
            manual = store.manual_splits()
            adjusted = [i for i, t in store.load_with_ids() if i in manual and rule.matches(t)]
            for i in adjusted:                         # otherwise they would stay split with no page to reset them
                store.set_manual_split(i, None)
            store.delete_split_rule(rule_id)
        return {"lines": ["Split rule deleted. Matching payments count as one amount again"
                          + (f" ({len(adjusted)} adjusted by hand reset too)." if adjusted else ".")]}

    @app.post("/splits/txn/{txn_id}")
    def split_manual(txn_id: int, body: ManualSplitIn):
        with Store(db_path) as store:
            tx = dict(store.load_with_ids()).get(txn_id)
            if tx is None:
                raise HTTPException(404, "Unknown transaction.")
            if body.parts is None:
                store.set_manual_split(txn_id, None)
                return {"lines": ["This payment follows its split rule again."]}
            try:
                pieces = spl.validate_manual(tx, body.parts)
            except spl.SplitError as e:
                raise HTTPException(422, str(e)) from None
            store.set_manual_split(txn_id, pieces)
        return {"lines": [f"Split for {tx.date} saved."]}

    @app.post("/profile/items")
    def profile_add(body: ProfileIn):
        try:
            name, pattern, category = prof.validate(body.type, body.name, body.pattern, body.category, body.kind, body.amount,
                                                    body.tolerance_pct, body.day_from, body.day_to)
        except prof.ProfileError as e:
            raise HTTPException(422, str(e)) from None
        s = settings()
        if body.account:
            with Store(db_path) as store:
                if body.account not in {tx.account for _, tx in store.load_with_ids()}:
                    raise HTTPException(422, "Unknown account.")
        person_id = None
        if body.type == "person":
            try:
                with Life(life_path) as life:
                    person_id = life.create_person(name)
            except LifeError as e:
                raise HTTPException(422, str(e)) from None
        with Store(db_path) as store:
            store.add_profile_item(body.type, name, pattern, category, body.kind, body.amount, body.tolerance_pct,
                                   body.day_from, body.day_to, body.account, person_id)
            return {"lines": _reclassified(store, s)}

    @app.post("/profile/items/{item_id}/delete")
    def profile_delete(item_id: int):
        s = settings()
        with Store(db_path) as store:
            if item_id not in {it.id for it in store.profile_items()}:
                raise HTTPException(404, "No such profile item.")
            store.delete_profile_item(item_id)
            return {"lines": _reclassified(store, s, only_reason=f"context:{item_id}")}

    @app.post("/profile/target")
    def profile_target(body: TargetIn):
        amount = body.amount if body.amount else None
        if amount is not None and amount != amount.quantize(Decimal("0.01")):
            raise HTTPException(422, "Give the target in euros and cents.")
        with Store(db_path) as store:
            store.set_investing_target(amount)
        return {"lines": ["Investing target saved." if amount else "Investing target removed."]}

    @app.get("/profile.toml")
    def profile_export():
        with Store(db_path) as store:
            text = prof.to_toml(store.profile_items(), store.investing_target(), store.split_rules())
        return PlainTextResponse(text, media_type="application/toml",
                                 headers={"Content-Disposition": 'attachment; filename="hishob-profile.toml"'})

    @app.post("/track")
    def track(body: TrackIn):
        s, moved = settings(), []
        try:
            with Store(db_path) as store, Life(life_path) as life:
                make = lambda extra: classifier(s, store, extra)           # noqa: E731
                applied = _recategorise(store, make, body.txn_ids, body.category)
                try:
                    evs.track(store, life, body.txn_ids, event=body.event, one_off=body.one_off, note=body.note,
                              share=evs.Share(body.share, body.people, body.share_amount), repayment=body.repayment)
                except Exception:
                    if applied:
                        fixes.undo(store, make, applied)              # all or nothing
                    raise
                moved = applied.lines if applied else []
            if applied:
                app.state.last = None                     # an older undo could now overwrite this label
        except (evs.TrackError, LifeError, fixes.CorrectionError) as e:
            raise HTTPException(422, str(e)) from None
        n = len(body.txn_ids)
        what = [w for w, on in (("one-off", body.one_off), ("shared", body.share != "all"), ("a repayment", body.repayment)) if on]
        return {"lines": [f"{n} transaction{'s' if n != 1 else ''} saved"
                          + (f" as {', '.join(what)}" if what else "")
                          + (f" in {body.event.strip()}" if body.event.strip() else "") + "."] + moved}

    def _recategorise(store: Store, make, txn_ids: list[int], category: str):
        """The dialog's category: move the transactions not already in it, as "only this" would. None if nothing moves."""
        if not category.strip():
            return None
        labels, by_id = store.labels(), dict(store.load_with_ids())
        want = fixes.clean_category(category).casefold()
        ids = [i for i in txn_ids if i in by_id and not (i in labels and labels[i].label.category.casefold() == want)]
        if not ids:
            return None
        rules, manual = store.split_rules(), store.manual_splits()
        if any(spl.pieces_for(by_id[i], i, rules, manual)[0] for i in ids):              # only payments that really split
            raise fixes.CorrectionError("A split transfer's parts carry the categories; change them on the Profile page.")
        if any(by_id[i].amount > 0 for i in ids) and any(by_id[i].amount < 0 for i in ids):
            raise fixes.CorrectionError("Money in and money out cannot share a new category; change them separately.")
        return fixes.apply(store, make, fixes.Correction("this", category, ids, new_kind="income" if by_id[ids[0]].amount > 0 else "spending"))

    @app.get("/events")
    def events_page(request: Request):
        with Store(db_path) as store:
            rows = labelled_rows(store, classifier(settings(), store))
        with Life(life_path) as life:
            items = evs.summaries(life, rows)
        return page(request, "events.html", events=items, overall=evs.owed_overall(rows))

    @app.get("/events/{event_id}")
    def event_page(request: Request, event_id: int):
        with Life(life_path) as life:
            ev = life.event(event_id)
            ids = set(once.event_txn_ids(life, event_id)) if ev else set()
            names = sorted({e.name for e in life.events()}, key=str.casefold)
        if not ev:
            return page(request, "missing.html", status=404, category_name="that event")
        with Store(db_path) as store:
            rows = [r for r in labelled_rows(store, classifier(settings(), store)) if r.txn_id in ids]
            notes = store.annotations()
            cats = sorted(fixes.category_kinds(store), key=str.casefold)
        rows.sort(key=lambda r: (r.tx.date, r.txn_id))
        return page(request, "event.html", event=ev, rows=rows, money=evs.money(rows), events=names, categories=cats,
                    track={r.txn_id: (ev.name, notes[r.txn_id].note if r.txn_id in notes else "") for r in rows})

    @app.get("/category/{name:path}")
    def category(request: Request, name: str, month: str = "", account: str = "", q: str = "", page_no: int = 1):
        with Store(db_path) as store:
            rows = [r for r in labelled_rows(store, classifier(settings(), store))
                    if (any(p.category == name for p in r.tx.parts) if r.tx.parts else r.tx.category == name)]
            categories = fixes.category_kinds(store)
            notes = store.annotations()
        with Life(life_path) as life:
            names = {e.id: e.name for e in life.events()}
            events = sorted(set(names.values()), key=str.casefold)
            ev_of = {t: names.get(e, "") for t, e in once.events_by_txn(life).items()}
        track = {r.txn_id: (ev_of.get(r.txn_id, ""), notes[r.txn_id].note if r.txn_id in notes else "") for r in rows}
        part_of = {r.txn_id: (-sum((p.amount for p in r.tx.parts if p.category == name), Decimal(0)),   # a split transfer:
                              ", ".join(p.name for p in r.tx.parts if p.category == name))            # only its parts here
                   for r in rows if r.tx.parts}
        if not rows:
            return page(request, "missing.html", status=404, category_name=name)
        months = sorted({r.tx.date.strftime("%Y-%m") for r in rows}, reverse=True)
        accounts = sorted({r.tx.account for r in rows})
        needle = q.strip().lower()
        shown = [r for r in rows
                 if (not month or r.tx.date.strftime("%Y-%m") == month) and (not account or r.tx.account == account)
                 and (not needle or needle in f"{r.tx.merchant} {r.tx.counterparty_name} {r.tx.description}".lower())]
        shown.sort(key=lambda r: (r.tx.date, r.txn_id), reverse=True)
        pages = max(1, -(-len(shown) // PAGE_SIZE))
        page_no = min(max(page_no, 1), pages)
        return page(request, "category.html", category_name=name, track=track, events=events, rows=shown[(page_no - 1) * PAGE_SIZE:page_no * PAGE_SIZE], count=len(shown),
                    part_of=part_of, months=months, accounts=accounts,
                    total=sum((part_of[r.txn_id][0] if r.txn_id in part_of else r.tx.counted for r in shown if not r.tx.repayment), Decimal(0)),
                    categories=categories, f={"month": month, "account": account, "q": q}, page_no=page_no, pages=pages,
                    query=lambda p: urlencode({k: v for k, v in {"month": month, "account": account, "q": q, "page_no": p}.items() if v}))

    def run_correction(body: CorrectionIn, action: str):
        s = settings()
        c = fixes.Correction(body.scope, body.category, body.txn_ids, body.text, body.new_kind)
        try:
            with Store(db_path) as store:
                make = lambda extra: classifier(s, store, extra)           # noqa: E731
                if action == "preview":
                    p = fixes.preview(store, make, c)
                    return {"count": p.count, "total": eur2(p.total),
                            "rows": [{**r, "amount": eur2(r["amount"])} for r in p.rows]}
                applied = fixes.apply(store, make, c)
        except fixes.CorrectionError as e:
            raise HTTPException(422, str(e)) from None
        app.state.last = {"token": secrets.token_urlsafe(12), "applied": applied}
        return {"lines": applied.lines, "undo": app.state.last["token"]}

    @app.post("/corrections/preview")
    def corrections_preview(body: CorrectionIn):
        return run_correction(body, "preview")

    @app.post("/corrections/apply")
    def corrections_apply(body: CorrectionIn):
        return run_correction(body, "apply")

    @app.post("/corrections/undo")
    def corrections_undo(body: UndoIn):
        last = getattr(app.state, "last", None)
        if not last or not hmac.compare_digest(last["token"].encode(), body.token.encode()):
            raise HTTPException(409, "Nothing to undo (only the last change can be undone).")
        s = settings()
        with Store(db_path) as store:
            if "restore" in last:                                  # a transfer confirm: put each label back as it was
                for txn_id, prev in last["restore"]:
                    store.restore_label(txn_id, prev)
            else:
                fixes.undo(store, lambda extra: classifier(s, store, extra), last["applied"])
        app.state.last = None
        return {"ok": True}

    @app.get("/imports")
    def imports(request: Request):
        with Store(db_path) as store:
            total, first, last = store.summary()
            files = store.files()
            txs, _ = labelled_transactions(store, classifier(settings(), store)) if total else ([], 0)
            unmapped = store.unmapped_accounts()
        checks = integrity.check(txs, unmapped)
        return page(request, "imports.html", total=total, first=first, last=last, files=files, checks=checks,
                    env_ok=demo or settings() is not None)

    @app.post("/imports/upload")
    async def upload(request: Request):
        """One CSV per request (raw body, name in X-Filename): the page sends the dropped files one after another."""
        if demo:
            raise HTTPException(403, "Uploads are disabled in demo mode, so none of your own files can end up in the temporary demo database.")
        name = Path(unquote(request.headers.get("x-filename", ""))).name
        if not name.lower().endswith(".csv") or name.startswith(".") or len(name) > 150 or any(ord(c) < 32 for c in name):
            raise HTTPException(400, "Only .csv files with a reasonable name are accepted.")
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_UPLOAD:
            raise HTTPException(413, "File too large.")
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_UPLOAD:
                raise HTTPException(413, "File too large.")
            chunks.append(chunk)
        s = settings()
        if s is None:
            raise HTTPException(409, "No .env file with your ACCOUNT_* numbers was found; copy .env.example to .env first.")
        data = b"".join(chunks)

        def work():                                              # parsing + SQLite + relabelling: off the event loop
            with tempfile.TemporaryDirectory(prefix="hishob-upload-") as tmp:
                (Path(tmp) / (name[:-4] + ".csv")).write_bytes(data)       # the loader globs "*.csv": normalise ".CSV"
                try:
                    loaded = load_directory(Path(tmp), s.registry)
                except Exception:                                # noqa: BLE001 - say nothing about the content, not even in logs
                    raise HTTPException(422, "This file looks like a supported export but could not be read. Check that it is the unmodified CSV from your bank.") from None
            with Store(db_path) as store:
                try:
                    results = store.import_loaded(loaded, s.registry)
                except ValueError:                               # e.g. a sub-cent amount; the import was rolled back
                    raise HTTPException(422, "This file looks like a supported export but could not be read. Check that it is the unmodified CSV from your bank.") from None
                reclassify(store, classifier(s, store), relink=True)   # new rows get labels, an .env fix re-links; manual (locked) labels stay
            return loaded, results

        loaded, results = await run_in_threadpool(work)
        return JSONResponse({
            "name": name,
            "unrecognised": bool(loaded.unrecognised),
            "unmapped_accounts": sorted(loaded.unmapped_accounts),
            "files": [{"source": r.source, "rows": r.rows, "new": r.new, "duplicates": r.duplicates,
                       "relinked": r.relinked, "seen_before": r.seen_before} for r in results],
        })

    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
    return app
