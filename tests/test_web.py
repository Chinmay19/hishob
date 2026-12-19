"""A4: the local web app. Synthetic data only; the app is driven through FastAPI's test client."""
import json
from decimal import Decimal as D
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hishob.web.app import MAX_UPLOAD, create_app

HOST = "http://127.0.0.1:8000"


@pytest.fixture
def web(demo, tmp_path):
    app = create_app(tmp_path / "w.db", demo.dir / "demo.env", rules=lambda: demo.rules)
    client = TestClient(app, base_url=HOST)
    token = client.get("/imports").text.split('name="csrf-token" content="')[1].split('"')[0]
    return SimpleNamespace(client=client, token=token, demo=demo, db=tmp_path / "w.db")


from types import SimpleNamespace  # noqa: E402


def upload(web, path: Path, name=None, token=None, **headers):
    h = {"X-CSRF-Token": web.token if token is None else token, "X-Filename": path.name if name is None else name, "Content-Type": "text/csv", **headers}
    return web.client.post("/imports/upload", content=path.read_bytes(), headers=h)


def a_csv(web) -> Path:
    return sorted(web.demo.dir.glob("*.csv"))[0]


def test_empty_database_pages_render(web):
    assert "No transactions yet" in web.client.get("/").text
    r = web.client.get("/imports")
    assert r.status_code == 200 and "Drop your CSV exports here" in r.text and "Nothing imported yet" in r.text


def test_upload_imports_reports_per_file_and_shows_on_the_dashboard(web):
    r = upload(web, a_csv(web))
    assert r.status_code == 200
    body = r.json()
    f = body["files"][0]
    assert f["new"] > 0 and f["new"] + f["duplicates"] == f["rows"] and not f["seen_before"]
    assert not body["unrecognised"]

    again = upload(web, a_csv(web)).json()["files"][0]                 # the same file again: nothing new
    assert again["new"] == 0 and again["seen_before"] is True

    dash = web.client.get("/").text
    assert "Spending by category" in dash and "Income" in dash and "No transactions yet" not in dash
    assert "transactions" in web.client.get("/imports").text


def test_all_demo_files_import_with_labels_and_the_dashboard_matches_the_analysis(web):
    for p in sorted(web.demo.dir.glob("*.csv")):
        assert upload(web, p).status_code == 200
    from hishob.store import Store
    with Store(web.db) as s:
        n = s.summary()[0]
        assert len(s.labels()) == n                                    # every uploaded row was labelled
    assert n == web.demo.truth["n_transactions"]
    dash = web.client.get("/?tab=lifetime").text
    assert f"{n:,} transactions" in dash
    assert f"€{web.demo.analysis.spending:,.0f}" in dash
    assert 'id="trends"' in dash and dash.count('class="trend g-') == 8                # category trends: top 8 tiles


def test_unrecognised_file_is_reported_and_nothing_is_stored(web, tmp_path):
    junk = tmp_path / "notes.csv"
    junk.write_text("hello,world\n1,2\n")
    body = upload(web, junk).json()
    assert body["unrecognised"] is True and body["files"] == []
    from hishob.store import Store
    with Store(web.db) as s:
        assert s.summary()[0] == 0


@pytest.mark.parametrize("name", ["report.txt", "../../etc/passwd", ".hidden.csv", "", "a%00b.csv", "a%0Ab.csv"])
def test_only_plain_csv_names_are_accepted(web, name):
    r = upload(web, a_csv(web), name=name)
    assert r.status_code == 400


def test_a_path_in_the_filename_is_reduced_to_its_basename(web):
    r = upload(web, a_csv(web), name="../../evil/" + a_csv(web).name)
    assert r.status_code == 200 and r.json()["name"] == a_csv(web).name


def test_oversized_uploads_are_refused(web, monkeypatch):
    import hishob.web.app as app_mod
    monkeypatch.setattr(app_mod, "MAX_UPLOAD", 100)
    assert upload(web, a_csv(web)).status_code == 413
    assert MAX_UPLOAD == 20 * 1024 * 1024


def test_posts_need_the_csrf_token(web):
    assert upload(web, a_csv(web), token="").status_code == 403
    assert upload(web, a_csv(web), token="wrong").status_code == 403
    assert upload(web, a_csv(web), token="tøken".encode()).status_code == 403           # non-ASCII must be a clean 403, not a crash
    assert upload(web, a_csv(web)).status_code == 200


def test_foreign_hosts_and_origins_are_refused(web):
    assert web.client.get("/", headers={"host": "evil.example"}).status_code == 400          # DNS rebinding
    assert web.client.get("/", headers={"host": "127.0.0.1.evil.example"}).status_code == 400
    assert upload(web, a_csv(web), Origin="https://evil.example").status_code == 403           # cross-site post
    assert upload(web, a_csv(web), Origin="http://localhost:8000").status_code == 200
    assert web.client.get("/", headers={"host": "localhost:8000"}).status_code == 200


def test_security_headers_and_no_external_resources(web):
    r = web.client.get("/imports")
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert r.headers["cache-control"] == "no-store" and r.headers["x-content-type-options"] == "nosniff"
    for page in (web.client.get("/").text, r.text):
        assert "http://" not in page.replace("http://www.w3.org", "") and "https://" not in page          # nothing fetched from outside
        assert "style=" not in page and "<script>" not in page                                          # allowed by CSP only via files


def test_docs_and_openapi_are_not_exposed(web):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert web.client.get(path).status_code == 404


def test_missing_env_file_is_explained(demo, tmp_path):
    app = create_app(tmp_path / "x.db", tmp_path / "no.env", rules=lambda: demo.rules)
    c = TestClient(app, base_url=HOST)
    page = c.get("/imports").text
    assert "No <code>.env</code> file found" in page
    token = page.split('name="csrf-token" content="')[1].split('"')[0]
    r = c.post("/imports/upload", content=b"x", headers={"X-CSRF-Token": token, "X-Filename": "a.csv"})
    assert r.status_code == 409 and ".env" in json.loads(r.text)["detail"]


def test_pages_never_echo_file_names_unescaped(web, tmp_path):
    evil = tmp_path / "<img src=x onerror=alert(1)>.csv"
    evil.write_bytes(a_csv(web).read_bytes())
    r = upload(web, evil)
    assert r.status_code == 200
    assert "<img" not in web.client.get("/imports").text            # the files table escapes it
    assert "&lt;img" in web.client.get("/imports").text
    js = (Path(__file__).parent.parent / "hishob" / "web" / "static" / "imports.js").read_text()
    assert "innerHTML" not in js                                    # and the results list uses textContent


def test_very_long_names_and_unreadable_files_get_clean_errors(web, tmp_path, monkeypatch):
    assert upload(web, a_csv(web), name="a" * 300 + ".csv").status_code == 400
    import hishob.web.app as m
    monkeypatch.setattr(m, "load_directory", lambda *a, **k: (_ for _ in ()).throw(ValueError("secret cell value 1234")))
    r = upload(web, a_csv(web))
    assert r.status_code == 422 and "1234" not in r.text


def test_uppercase_extension_works_and_the_streamed_size_limit_applies(web, monkeypatch):
    assert upload(web, a_csv(web), name=a_csv(web).name.replace(".csv", ".CSV")).status_code == 200
    import hishob.web.app as m
    monkeypatch.setattr(m, "MAX_UPLOAD", 100)
    def chunks():
        yield b"x" * 60
        yield b"y" * 60                                              # no Content-Length: the stream itself is counted
    r = web.client.post("/imports/upload", content=chunks(), headers={"X-CSRF-Token": web.token, "X-Filename": "a.csv"})
    assert r.status_code == 413


def test_money_formatting():
    from hishob.web.app import eur
    assert [eur(1234.6), eur(-0.3), eur(-35), eur(0), eur(1000000)] == ["€1,235", "€0", "-€35", "€0", "€1,000,000"]


def test_demo_mode_builds_a_populated_throwaway_app_and_never_touches_real_files(monkeypatch, tmp_path):
    from hishob.web.demo import build_demo
    opened = []
    real_read = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (opened.append(self.name), real_read(self, *a, **k))[1])
    d = build_demo()
    try:
        assert ".env" not in opened and "rules.local.toml" not in opened                     # personal files are never read
        assert d.db.parent == d.folder and d.folder.name.startswith("hishob-demo-")
        c = TestClient(create_app(d.db, d.env, rules=lambda: d.rules, demo=True), base_url=HOST)
        page = c.get("/").text
        assert "Demo mode" in page and "Spending by category" in page and "No transactions yet" not in page
        assert "Demo mode" not in create_and_get(tmp_path, d)
    finally:
        d.cleanup()
    assert not d.folder.exists()


def create_and_get(tmp_path, d):
    c = TestClient(create_app(tmp_path / "real.db", d.env, rules=lambda: d.rules), base_url=HOST)
    return c.get("/imports").text


def test_serve_demo_refuses_to_mix_with_real_paths(capsys):
    from hishob import cli
    with pytest.raises(SystemExit):
        cli.main(["serve", "--demo", "--db", "x.db"])
    assert "do not combine" in capsys.readouterr().err


def test_stale_demo_folders_are_swept_but_fresh_ones_and_other_folders_stay(tmp_path):
    import os
    import time

    from hishob.web.demo import sweep_stale
    old, fresh, other = tmp_path / "hishob-demo-old", tmp_path / "hishob-demo-new", tmp_path / "keep-me"
    for d in (old, fresh, other):
        d.mkdir()
    past = time.time() - 3 * 86400
    os.utime(old, (past, past))
    os.utime(other, (past, past))
    sweep_stale(tmp=tmp_path)
    assert not old.exists() and fresh.exists() and other.exists()


def test_demo_mode_refuses_uploads_and_hides_the_drop_zone(demo, tmp_path):
    c = TestClient(create_app(tmp_path / "d.db", demo.dir / "demo.env", rules=lambda: demo.rules, demo=True), base_url=HOST)
    page = c.get("/imports").text
    assert "Importing is off in demo mode" in page and 'id="drop"' not in page and "imports.js" not in page
    token = page.split('name="csrf-token" content="')[1].split('"')[0]
    r = c.post("/imports/upload", content=sorted(demo.dir.glob("*.csv"))[0].read_bytes(),
               headers={"X-CSRF-Token": token, "X-Filename": "a.csv"})
    assert r.status_code == 403
    from hishob.store import Store
    with Store(tmp_path / "d.db") as store:
        assert store.summary()[0] == 0                              # nothing was stored


def import_all(web):
    for p in sorted(web.demo.dir.glob("*.csv")):
        assert upload(web, p).status_code == 200


def test_dashboard_categories_link_to_their_transaction_table(web):
    import_all(web)
    dash = web.client.get("/?tab=lifetime").text
    assert 'href="/category/Groceries"' in dash and 'href="/category/Bank%20%26%20card%20fees"' in dash
    assert web.client.get("/category/Bank%20%26%20card%20fees").status_code == 200


def test_category_page_lists_every_transaction_of_that_category_with_why(web):
    import_all(web)
    from hishob.store import Store
    with Store(web.db) as s:
        want = [lab for lab in s.labels().values() if lab.label.category == "Groceries"]
    page = web.client.get("/category/Groceries").text
    assert f"{len(want)} transactions" in page
    assert "rule:" in page and "<th>Why</th>" in page


def test_category_filters_by_month_account_and_search_and_pages(web):
    import_all(web)
    full = web.client.get("/category/Groceries").text
    month = full.split('<option value="')[1].split('"')[0] or full.split('<option value="')[2].split('"')[0]
    n_all = int(full.split("<small>")[1].split(" transaction")[0])
    in_month = web.client.get("/category/Groceries", params={"month": month}).text
    assert 0 < int(in_month.split("<small>")[1].split(" transaction")[0]) < n_all
    assert "No transactions match" in web.client.get("/category/Groceries", params={"q": "zzzz-nothing-matches"}).text
    assert "No transactions match" in web.client.get("/category/Groceries", params={"account": "NO_SUCH"}).text
    assert "Page 1 of" in web.client.get("/category/Dining out").text                  # more than one page of 50
    assert "Page 2 of" in web.client.get("/category/Dining out", params={"page_no": 2}).text
    assert "Page 2 of" in web.client.get("/category/Dining out", params={"page_no": 999}).text   # clamped, not an error


def test_unknown_category_is_404_and_names_are_escaped(web):
    import_all(web)
    assert web.client.get("/category/Nope").status_code == 404
    assert "<main>" in web.client.get("/category/Nope").text and "No transactions in this category" in web.client.get("/category/Nope").text
    r = web.client.get("/category/<script>alert(1)</script>")
    assert r.status_code == 404 and "<script>alert" not in r.text


def test_manual_labels_show_as_set_by_you(web):
    import_all(web)
    from hishob.store import Store
    with Store(web.db) as s:
        labels = s.labels()
        txn_id = max((i for i, t in s.load_with_ids() if labels[i].label.category == "Groceries"), key=lambda i: (dict(s.load_with_ids())[i].date, i))   # newest: page 1
        s.set_manual_label(txn_id, "spending", "Groceries", "Hand picked shop")
    page = web.client.get("/category/Groceries").text
    assert "set by you" in page and "Hand picked shop" in page


def test_money_with_cents():
    from hishob.web.app import eur2
    assert [eur2(1234.5), eur2(-0.004), eur2(-35)] == ["€1,234.50", "€0.00", "-€35.00"]


def post_json(web, path, body, token=None):
    return web.client.post(path, json=body, headers={"X-CSRF-Token": web.token if token is None else token})


def a_grocery(web):
    from hishob.store import Store
    with Store(web.db) as s:
        labels = s.labels()
        return next(i for i, tx in s.load_with_ids() if labels[i].label.category == "Groceries" and tx.counterparty_name.strip())


def test_corrections_need_csrf_and_valid_input(web):
    import_all(web)
    body = {"scope": "this", "category": "Hobby", "txn_ids": [a_grocery(web)]}
    assert post_json(web, "/corrections/apply", body, token="bad").status_code == 403
    assert post_json(web, "/corrections/apply", {**body, "scope": "weird"}).status_code == 422
    assert post_json(web, "/corrections/apply", {**body, "txn_ids": []}).status_code == 422
    assert post_json(web, "/corrections/apply", {**body, "category": " "}).status_code == 422
    assert post_json(web, "/corrections/apply", {**body, "txn_ids": [10**9]}).json()["detail"] == "Unknown transaction."


def test_correct_preview_apply_and_undo_loop(web):
    import_all(web)
    i = a_grocery(web)
    base = web.client.get("/category/Groceries").text
    n = int(base.split("<small>")[1].split(" transaction")[0])
    body = {"scope": "merchant", "category": "Weekly shop", "txn_ids": [i]}

    p = post_json(web, "/corrections/preview", body).json()
    assert p["count"] >= 1 and p["rows"][0]["to"] == "Weekly shop"
    assert p["total"].startswith("-€") and p["rows"][0]["amount"].startswith("-€")    # formatted, signed
    assert int(web.client.get("/category/Groceries").text.split("<small>")[1].split(" transaction")[0]) == n   # preview saved nothing

    out = post_json(web, "/corrections/apply", body).json()
    assert out["lines"] and out["undo"]
    after = int(web.client.get("/category/Groceries").text.split("<small>")[1].split(" transaction")[0])
    assert after == n - p["count"]
    assert "your rule" in web.client.get("/category/Weekly%20shop").text
    assert "Weekly shop" in web.client.get("/").text                                  # the dashboard follows at once

    assert post_json(web, "/corrections/undo", {"token": "wrong"}).status_code == 409
    assert post_json(web, "/corrections/undo", {"token": out["undo"]}).status_code == 200
    assert int(web.client.get("/category/Groceries").text.split("<small>")[1].split(" transaction")[0]) == n
    assert web.client.get("/category/Weekly%20shop").status_code == 404
    assert post_json(web, "/corrections/undo", {"token": out["undo"]}).status_code == 409        # only once


def test_bulk_change_sets_manual_labels_and_a_new_category_is_created_inline(web):
    import_all(web)
    from hishob.store import Store
    with Store(web.db) as s:
        ids = [i for i, sl in s.labels().items() if sl.label.category == "Groceries"][:3]
    r = post_json(web, "/corrections/apply", {"scope": "this", "category": "Brand new", "txn_ids": ids, "new_kind": "spending"})
    assert r.status_code == 200
    page = web.client.get("/category/Brand%20new").text
    assert "3 transactions" in page and page.count("set by you") == 3


def test_category_page_has_the_dialog_and_wiring_without_inline_script(web):
    import_all(web)
    page = web.client.get("/category/Groceries").text
    assert 'id="fix"' in page and "corrections.js" in page and 'class="link chg"' in page
    assert 'type="checkbox"' not in page.split('<dialog')[0] and 'id="bulkbar"' not in page        # no row checkboxes: Change does it
    assert "<script>" not in page and "onclick=" not in page
    js = (Path(__file__).parent.parent / "hishob" / "web" / "static" / "corrections.js").read_text()
    assert "innerHTML" not in js


def test_category_names_with_slashes_work(web):
    import_all(web)
    i = a_grocery(web)
    assert post_json(web, "/corrections/apply", {"scope": "this", "category": "Gifts/Cards", "txn_ids": [i]}).status_code == 200
    assert web.client.get("/category/Gifts/Cards").status_code == 200
    assert 'href="/category/Gifts/Cards"' in web.client.get("/?tab=lifetime").text


def test_emptying_a_category_leaves_a_page_the_script_can_refresh(web):
    import_all(web)
    from hishob.store import Store
    with Store(web.db) as s:
        ids = [i for i, sl in s.labels().items() if sl.label.category == "Travel"]
    out = post_json(web, "/corrections/apply", {"scope": "this", "category": "Elsewhere", "txn_ids": ids}).json()
    r = web.client.get("/category/Travel")
    assert r.status_code == 404 and "<main>" in r.text                     # corrections.js swaps this in, then shows the Undo toast
    assert post_json(web, "/corrections/undo", {"token": out["undo"]}).status_code == 200
    assert web.client.get("/category/Travel").status_code == 200


def test_the_dashboard_opens_on_the_latest_month_and_steps_through_months(web):
    import_all(web)
    a = web.demo.analysis
    last, before = a.months[-1], a.months[-2]
    dash = web.client.get("/").text
    assert 'aria-current="page">Month</a>' in dash and 'class="monthbar"' in dash
    assert f'<option value="{last.month}" selected>' in dash and f'month={before.month}"' in dash       # a link to the month before
    assert f"€{last.spending:,.0f}" in dash                                                             # that month's spending, not the total
    assert 'class="donut"' in dash and 'id="catlist"' in dash and 'id="trend"' in dash and 'class="chart daily"' not in dash
    import re
    keys = set(re.findall(r'<path class="slice c-\w+" d="[^"]*" data-slice="(\w+)"', dash))
    rows = re.findall(r'<li data-slice="(\w+)" data-amount="(-?[\d.]+)"', dash)
    assert keys and {k for k, _ in rows} <= keys | {"none"}          # every payment belongs to a slice that can select it...
    assert sum(D(x) for k, x in rows if k == "none") <= 0             # ...except a category of net refunds, which has no slice
    assert set(re.findall(r'data-win="(\w+)"', dash)) == keys | {"all"}  # and every slice has its trend
    assert abs(sum(D(x) for _, x in rows) - last.spending) < 1        # the list adds up to the month's spending
    assert f'/category/Groceries?month={last.month}' in dash                                            # categories open that month's payments
    biggest = dash.split("Biggest payments")[1].split("</section>")[0]
    assert "Rent" not in biggest and "Housing" not in biggest                                          # a fixed cost is not a "biggest payment"

    mid = web.client.get(f"/?month={before.month}&view=habits").text
    assert f'<option value="{before.month}" selected>' in mid
    assert 'href="/?tab=month&view=habits&month=' in mid                                                # the view sticks while stepping
    assert web.client.get("/?month=1999-01").status_code == 200                                         # unknown month: the latest

    life = web.client.get("/?tab=lifetime").text
    assert 'aria-current="page">Lifetime</a>' in life and f"€{a.spending:,.0f}" in life
    assert f'data-href="/?tab=month&view=everything&month={last.month}"' in life                        # a cash-flow column opens its month


def test_charts_use_data_tips_and_a_script_not_inline_titles(web):
    import_all(web)
    for page in (web.client.get("/").text, web.client.get("/?tab=lifetime").text):
        assert "<title>" not in page.split("</head>")[1]                  # native SVG titles would double the tooltip
        assert "data-tip=" in page and '<script src="/static/charts.js"></script>' in page
    js = web.client.get("/static/charts.js").text
    assert "innerHTML" not in js and "textContent" in js


@pytest.mark.parametrize("reason, short", [
    ("rule:rules.toml:17", "built-in rule"), ("rule:rules.local.toml:1", "your rules file"), ("rule:rules.demo.toml:3", "rule file"),
    ("rule:user:7", "your rule"), ("context:4", "profile"), ("own-account", "your own account"), ("default", "no rule matched"),
    ("something-new", "something-new"),
])
def test_why_column_shows_a_short_reason(reason, short):
    from hishob.web.app import why
    assert why(reason) == short


def test_category_table_fits_its_card_and_keeps_the_exact_reason_in_a_tooltip(web):
    import_all(web)
    page = web.client.get("/category/Groceries").text
    assert '<div class="scroll"><table class="txns fit">' in page
    assert '<span title="rule:' in page and '<td class="acts">' in page
    assert 'class="muted small acc-inline"' in page and '<td class="acc">' in page   # narrow: Account folds under the merchant
