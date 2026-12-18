# hishob roadmap: local-first, privacy by design

Goal: understand my finances better, with data that never leaves my machine unless I decide otherwise.
Phase 1 (done): CLI that turns bank CSVs into a PDF report.
This document covers everything up to a **fully working local web app**; hosting, email ingestion and delivery come after.

Sizes: **S** ~ an evening, **M** ~ a weekend, **L** ~ several sessions.

## Design principles (apply to every feature)

1. **Local by default.** Binds to `127.0.0.1`. No CDNs, fonts, analytics or telemetry: every asset is vendored.
2. **Data minimisation.** The DB stores account *aliases* and a keyed hash of counterparty account numbers, never full IBANs.
   Full numbers live only in `.env`.
3. **Raw is immutable, labels are derived.** Imported rows never change; categories, one-off flags and exclusions are separate
   rows that can be recomputed at any time. Manual decisions are *locked* and survive every recompute.
4. **Explainable.** Every label records *why* (`rule:Uber Eats`, `manual`, `context:monthly investment`, `default`) and a confidence.
5. **No real data in the repo, ever.** Tests, demo and screenshots use synthetic data.
6. **Zones.** Bank data lives in its own database that guest-facing code cannot reach; modules share only ids (people, events, links).
7. **AI never does arithmetic.** Anything that uses an LLM only translates a question into a structured query; code computes and shows the numbers, with a link to the underlying transactions.

## Suite architecture: one app, three modules

hishob becomes the umbrella ("hisab" = reckoning). One codebase, one installable web app, one home screen; three modules:
**Finance** (today's work), **Trips** (group expenses), **Pantry** (inventory + shopping list).

```
hishob/
  core/       shell + navigation, people, events, links, settings, auth (later), design tokens
  finance/    parsers, classifier, analysis, reports        (current code moves here in A4)
  trips/      trips, members, expenses, splits, settlements
  pantry/     items, stock, shopping list
```

**Modular monolith.** Modules register routes, nav entries and home-screen widgets with `core`. They never join each other's tables;
they talk through `core` services and a generic `links` table. Any module can later be extracted without a rewrite.

**What makes it seamless (shared concepts living in `core`, not in a module):**

| Shared concept | Used by |
|---|---|
| **People** (one record per person: "Sam") | Trips members; Finance counterparties ("transfers to Sam", Tikkie requests) |
| **Events** ("Lisbon trip, 12-19 Sep") | Trips; Finance one-off flag (B3) and trip tagging; Pantry "use-up list before leaving" |
| **Links** `(from_type, from_id, to_type, to_id, kind)` | bank transaction ↔ trip expense; settlement ↔ incoming transfer; grocery transaction ↔ shopping trip |
| **Categories & currency** | Finance categories; trip expense categories; pantry item groups |
| **Home screen ("Today")** | uncategorised count, open trip balances, items running low, upcoming expiries |

Cross-module value (this is the point of unifying):
1. **Trip ↔ Finance, "my real spending".** If I pay €800 for the hotel for four people, my spending is my share (€200); the rest is money I'm owed.
   Linking the Booking.com transaction to a trip expense books only my share into habits and shows the remainder as a receivable until
   friends settle. When a friend's transfer arrives it is matched to the settlement instead of being counted as income.
2. **Trip = event.** A trip creates an event; every bank transaction in its date range is offered for tagging; the whole trip can be viewed (or excluded from habits) as one block.
3. **Pantry ↔ Finance.** Grocery transactions (Picnic, supermarkets) are matched to a shopping trip so "checked off" items and the amount spent live together.
   Bank data only has totals, so per-item prices are optional manual input.
4. **Shared people.** The "Sam" who owes me from the trip is the same "Sam" I send money to in Finance.

**Privacy zones (enforced, not just promised):**
- `finance.db` (private zone: all bank data) and `life.db` (shared zone: people, events, trips, pantry, links) are **separate SQLite files**.
  Links hold ids only, so a trip never contains bank data.
- Two access tiers: **Owner** (everything; auth added in E1) and **Guest** (a per-trip capability link: unguessable token, can view and add expenses
  for that one trip, nothing else). Guest routes cannot import the finance module; a test asserts that a guest token gets 403/404 on every non-trip route.
- Entry points: `serve` (owner, everything, loopback only) and later `serve --profile guest` (trips only, no access to `finance.db`).

**Honest trade-off.** "No login for friends" needs a server friends can reach. Until hosting (E1), trips work for me alone, or by
passing the phone around, or by JSON export/import. A tiny guest-only deployment later keeps finance off the public internet.
A purely on-device splitter would be more private for friends but could never link to bank data, so I chose integration.

## Backlog

| ID | Feature | Priority | Size | Depends on |
|---|---|---|---|---|
| A0 | ~~Scrub personal data from the repo, then `git init`~~ **done** | **P0** | S | |
| A1 | ~~SQLite store + idempotent import + de-duplication~~ **done** | **P0** | M | |
| A2 | Labels layer + re-classification engine (reason, confidence, locking) | **P0** | M | A1 |
| A3 | ~~Synthetic data generator (fixtures, demo, screenshots)~~ **done** | **P0** | S-M | |
| A4 | Local web app shell + import page | **P0** | M | A1 |
| B1 | Category drill-down with inline correction | **P1** | M | A2, A4 |
| B2 | ~~Uncategorised inbox, "make a rule", live re-analysis~~ **done** | **P1** | M | B1 |
| B3 | ~~One-off marking, "habits" vs "everything" view~~ **done** | **P1** | S-M | A2, A4 |
| B4 | ~~Context profile (income, investing, recurring transfers) feeding the classifier~~ **done** | **P1** | M | A2 |
| B5 | ~~Integrity checks (balance chain, card reconciliation, unmapped accounts)~~ **done** | **P1** | S | A1 |
| C1 | Web dashboard (parity with PDF) + month-over-month trends | P2 | M | A4 |
| C2 | PDF export from the DB (per month / custom range) | P2 | S | A1, B3 |
| C3 | Chat v1: deterministic question answering | P2 | M | A2, C1 |
| C4 | Chat v2: optional local LLM as a question translator | P2 | M | C3 |
| C5 | Anomaly & subscription-change alerts | P2 | S-M | B3 |
| C6 | Dashboard and app visual design refresh (design system, charts, responsive, screenshots) | P2 | M | A4, B1 |
| D1 | GitHub readiness (README, CI, screenshots, licence, secret scanning) | P2 | S-M | A0, A3 |
| E1 | Docker + auth + encryption at rest + hosting | P3 | L | local app stable |
| E2 | Email ingestion (forward CSVs to a mailbox) | P3 | M | E1 |
| E3 | Report delivery (email / Google Drive) | P3 | S-M | E1, C2 |
| E4 | Budgets, cash-flow forecast, net worth | P3 | M | C1 |
| G1 | ~~Shared core: people, events, links (built as part of B3/B4, not retrofitted)~~ **done (minimal)** | **P1** | S-M | A4 |
| G2 | Trips module: group expenses, splits, settlements | Suite | L | G1 |
| G3 | Trip ↔ Finance links: "my share" accounting, receivables, settlement matching — **minimal done on events** (no trips module yet) | Suite | M | G2, B3 |
| G4 | Pantry module: items, stock levels, expiry, shopping list | Suite | L | G1 |
| G5 | Pantry ↔ Finance link + unified "Today" home screen | Suite | M | G4, C1 |
| G6 | Guest access to a trip via capability link (guest profile of the server) | Suite, with E1 | M | G2, E1 |

Suggested order: **A0 → A3 → A1 → A2 → A4 → B1 → B2 → B3+G1 → B4 → B5 → C1 → C2 → C3 → D1 → C4 → C5**, then **G2 → G3 → G4 → G5**, then P3 (G6 ships with E1).
A0 and A3 come first because they are cheap and make everything after them safe to publish.
Finance stays first: it is the deepest feature and the other modules reuse its patterns (rules, labels, review queue).

---

## Platform stories (R)
Repo, CI and release engineering. IDs are **R1-R11**; they are not priorities (priorities are the labels P0-P3). Tracked under the
Platform epic (#12).

| ID | Story | Issue | Priority | Status |
|---|---|---|---|---|
| R1 | CI: privacy guard, lint, tests on 3.11 and 3.13, demo report | #39 | P1 | done |
| R2 | Door flag: label and comment each PR as one-way or two-way; two-way PRs from the owner and Dependabot auto-merge on green CI, one-way PRs wait for a manual merge (since replaced: a clean local AI review gates auto-merge, sensitive files are merged by hand) | #40 | P1 | done (simplified: no approval environment) |
| R3 | Branch protection, security scanning, project board | #41 | P1 | done |
| R4 | Release automation and the v0.1.0 tag | #42 | P1 | open |
| R5 | Project site on GitHub Pages | #43 | P2 | open |
| R6 | Devcontainer and Codespaces demo | #44 | P2 | open |
| R7 | CodeQL code scanning | #45 | P2 | open |
| R8 | Claude GitHub Action (`@claude`) | #46 | P2 | open |
| R9 | Environment stamp: dev, staging and prod databases cannot be mixed | #47 | P1 | open |
| R10 | Public repository setup and first import | #49 | P2 | done |
| R11 | Move the AI review to CI with a personal API key (retire the local hook); blocked on the key | #74 | P3 | open |

## A0. Scrub the repo, then `git init` (P0, S) — DONE

**Result:** personal rules moved to the gitignored `rules.local.toml`; shared files are generic; tests use synthetic data; `git init` done (no commits yet);
`scripts/check_privacy.py` + `.githooks/pre-commit` block exports, env files, PDFs, real-looking IBANs and anything in the local `.privacy-denylist`.

**Why first:** the project is not a git repo yet and the current files contain personal details that must never reach a public repo.
Known leaks to fix:
- `rules.local.example.toml` names real people (family transfers, a relative's name).
- `.env.samples` contains the owner's real name.
- `rules.toml` contains merchant names taken from the real data (specific restaurants, a landlord, an appliance-rental company).
- `tests/` depend on `csvfiles/samples`, which is gitignored, so a clone's tests would fail (and committing the samples would leak habits).

**Scope**
- Replace with generic examples (`Alice Example`, `Landlord BV`) and generic default rules (NL chains/categories only).
  Personal merchants move to the gitignored `rules.local.toml`.
- Tests switch to synthetic fixtures (A3). Keep running against `csvfiles/samples` only as an *optional* local test (`-m local_samples`, skipped if absent).
- `git init` fresh (no history to leak). Add a pre-commit hook: block `*.csv`, `*.pdf`, `*.db`, `.env*` (except `.example`), and run `gitleaks`.
- `.gitignore` already covers `csvfiles/`, `reports/`, `data/`, `.env`.

**Done when:** `git grep -i` for the owner's name, relatives' names, employer and landlord returns nothing; `uv run pytest` passes on a clean clone.

## A1. SQLite store + idempotent import (P0, M) — DONE

**Result:** `hishob/store.py`, CLI `import` / `report`, `tests/test_store.py` (39 tests, 99 in total). Built as specified, with these deliberate differences:
- **Dedup is a DB constraint**: `UNIQUE(fingerprint, seq)` with `INSERT ... ON CONFLICT DO NOTHING` (seq = n-th identical row in its file). Equivalent to the count-difference rule, but enforced by SQLite.
- **The fingerprint uses a keyed hash of the account's numeric tail, not the `.env` alias**, so a plain ABN number and its IBAN agree and fixing `.env` later *re-links* rows (`account`, `counterparty_own` are the only refreshable columns) instead of duplicating them.
- **Files are not skipped by sha256**: re-importing is cheap and also applies `.env` fixes; the sha only labels a file "already imported". `accounts` has no `last4`.
- `ref` column keeps the ABN end balance / Amex `Referentie` for the integrity checks (B5); it is not part of the key (the same row can appear in the short and extended Amex exports).
- Verified with mutation checks: collapsing `seq`, aliasing the fingerprint, or storing raw numbers each fail the intended tests. Property test: 25 random pairs of overlapping windows, both import orders, equal the union.
- **Known limit:** rows can only be linked to own accounts that exist in `.env` at import time (re-import after fixing `.env`); raw rows are never edited.

(Original scope below.)

**Goal:** import files once, any number of times, without duplicates; keep history for month-over-month analysis.

**Schema (sketch)**
```sql
imports(id, filename, sha256 UNIQUE, source, rows, date_from, date_to, imported_at)
transactions(id, import_id, account, source, date, amount_cents INTEGER, counterparty_name,
             counterparty_hash, counterparty_own, description, txn_type, fingerprint, seq)
  -- raw, never updated after insert
accounts(alias PRIMARY KEY, bank, last4)           -- no full numbers
```
- Money becomes **integer cents** (no Decimal/float drift in SQL aggregates).
- `counterparty_hash` = HMAC-SHA256(local secret key, normalised number), so rules can match "same counterparty account" without storing it.
  The key lives in `data/.secret` (generated on first run, gitignored).

**De-duplication** (the hard part: overlapping exports, identical rows on the same day e.g. two `-0.01` round-ups)
- File level: same `sha256` → skipped with a message.
- Row level: key = `(account, date, amount_cents, normalised description)`. For each key, compare *count in this file* with *count already stored* and insert only the difference. This keeps legitimate identical rows and drops overlap.
- ABN: `startsaldo/endsaldo` give an exact unique key and a continuity check (B5).
- Amex extended export: use `Referentie` when present.

**Out of scope:** editing raw rows. **Done when:** importing the same folder twice, and importing two overlapping ranges, both produce the same row count as importing the union once (property test on synthetic data).

## A2. Labels layer + re-classification engine (P0, M)

**Goal:** make "fix a category and redo the analysis" instant and safe.

```sql
labels(txn_id PRIMARY KEY, kind, category, merchant, reason, confidence REAL, locked INTEGER DEFAULT 0)
rules(id, priority, match_json, category, merchant, kind, direction, sources, created_at, origin)  -- origin: default|user
annotations(txn_id, one_off INTEGER, event TEXT, note TEXT)      -- B3
```
- `classify(raw, rules, profile, overrides) -> label` stays a pure function (the current `Classifier`, extended).
- `reclassify()` recomputes every **unlocked** label (thousands of rows → milliseconds) and returns a diff
  ("14 transactions moved from Uncategorised to Dining out").
- Manual edits set `locked = 1`. Deleting a user rule re-runs only labels with `reason = rule:<id>`.
- Default rules stay in `rules.toml` (versioned); user rules live in the DB; both are exportable to TOML for backup.
- Confidence: exact IBAN/own-account match 1.0; named rule 0.9; context match 0.7; heuristic 0.5; default 0.0. Below 0.6 feeds the review queue.

**Done when:** changing a rule changes labels, locked labels never change, and a golden test pins the sample classification.

**SQL layout (decision 9):** A2 adds the second table, so this is where real migrations start.
- Move the schema out of `store.py` into `hishob/finance/migrations/0001_init.sql` and add `0002_labels.sql`; a small runner (about 10 lines) applies files in order and records the version in `PRAGMA user_version`. Released migrations are never edited, only followed by a new one.
- Tests: (1) a fresh database equals a golden schema snapshot, (2) a database created at version N-1 with rows in it upgrades to latest without losing data.
- **A2.1 DONE:** `hishob/migrate.py` (runner) and `hishob/migrations/0001_init.sql`; the folder moves under `hishob/finance/` when the modules are split. Each migration runs in one transaction with its version bump, a newer database is refused, and `tests/golden/schema_latest.sql` pins the schema.

## A3. Synthetic data generator (P0, S-M) — DONE

**Result:** `hishob/demo_data.py` (`python -m hishob demo-data`), 809 transactions for 2025, `truth.json` answer key, 60 tests incl. row-by-row agreement with the truth.

`python -m hishob demo-data --out demo/` writes believable fake exports in all three formats (ABN with balance chain, bunq per account, Amex short + extended) for ~12 months: fake salary, rent, groceries, subscriptions, a holiday, a one-off gift, monthly investing, round-ups, Amex repayments that match statements.
- Seeded RNG, so tests are deterministic.
- Used by tests, the screenshots, and the public demo. Includes tricky cases on purpose: duplicate identical rows, multi-line Amex cells, header-only file, overlapping exports.

## A4. Local web app shell (P0, M)

Also does the **modular skeleton**: create `core/` (shell, nav, module registry, settings) and move the current code into `finance/`
without changing behaviour (tests stay green). Doing the split now is cheap; retrofitting it after trips and pantry exist is not.
Two DB files from day one: `finance.db` now, `life.db` created empty and used from B3.

**Stack (recommended):** FastAPI + Jinja + HTMX, server-rendered; charts as server-generated SVG (or vendored Chart.js). One process, no build step, reuses the Python we have, trivially Dockerised later.
Command: `uv run python -m hishob serve` → `http://127.0.0.1:8000`.

**Pages**: `/` dashboard · `/imports` · `/category/<name>` · `/inbox` · `/one-offs` · `/profile` · `/rules` · `/ask`.
**This feature delivers:** app skeleton, layout, `/imports` (drag-and-drop CSVs, per-file result: rows added / duplicates skipped / unrecognised / unmapped accounts), and a minimal dashboard reading from the DB.
**Security basics even locally:** bind to loopback, CSRF token on POSTs, strict `Content-Security-Policy` (`default-src 'self'`).

## B1. Category drill-down with inline correction (P1, M)

**Flow:** dashboard → click a category bar/row → table of its transactions (date, merchant, account, amount, *why*) with filters (month, account, search) →
change a row's category from a dropdown → dialog asks the scope:
1. **Only this transaction** (locked manual label)
2. **All from this merchant** (default; creates a rule; shows "will affect 7 transactions" with a preview list before saving)
3. **Contains "…"** (edit the pattern; same preview)

After saving, totals on the page update in place (HTMX swap) and a toast shows the diff. Undo is available for the last action.
Also: bulk select several rows → set category; create a new category inline.
**Done when:** the whole correct-and-recompute loop takes ≤3 clicks and no full page reload.

## B2. Uncategorised inbox (P1, M) — DONE

**Result:** `hishob/inbox.py` + `/inbox`. Skip is per browser session, Review later is kept in browser storage; ambiguous transfers arrive with B4.

A queue of "needs attention" items: uncategorised spending (largest first), low-confidence labels (<0.6), and ambiguous transfers (B4).
- Each item shows merchant, amount, date, description, and **suggested categories** (rules that almost matched; the category most used by merchants with similar names via simple token similarity).
- Keyboard-driven: `1-9` accept a suggestion, `n` skip, `r` make rule.
- Header counter: "23 items · €1,240 uncategorised (8% of spending)", ticking down as you work.
- Skipped items stay skipped for the session; "Not sure" parks them in a *Review later* list.

## G1. Shared core: people, events, links (P1, S-M, built together with B3 and B4) — DONE (minimal)

**Result:** `hishob/core/` with its own `life.db` and migrations; `Life` service API (events, links). People get their first use with B4.

The one place where the suite's seams are decided, so it must exist before B3/B4 rather than after:
- `people(id, display_name, notes)`; B4's "people I transfer to" are rows here, with optional counterparty hashes stored on the **finance** side only.
- `events(id, name, date_from, date_to, kind)`; B3's "event" is a row here (not free text).
- `links(from_type, from_id, to_type, to_id, kind)` with a small service API (`link()`, `links_for()`); ids only, no data copied.
- Each is exposed through a service interface so `finance` never queries `life.db` tables directly.
**Done when:** a finance one-off can be attached to an event and the event shows its linked transactions, with no module reaching into another's tables.

## B3. One-offs (P1, S-M) — DONE

**Result:** `hishob/oneoffs.py`; flag + note in `annotations`, event via a core link; dashboard toggle, one-offs panel, suggestions, `report --view habits`.

**Problem:** a €1,160 flight or an €8,900 gift distorts averages and "habits".
- Any transaction can be flagged **one-off**, with optional **event** (a core event, see G1, e.g. "Lisbon trip") and a note. Several transactions can share an event.
- Every dashboard has a toggle: **Habits** (one-offs excluded from averages, charts, recurring detection, savings rate) vs **Everything**. One-offs are always listed in their own panel with the total, so nothing is hidden.
- **Suggestions** (not automatic): flag candidates when amount ≥ max(€500, 3× the category's median) and the merchant is not recurring, or income that is a one-time large inflow. The thresholds are settings.
- Works for income too (the large gift), and for transfers you want to note.
**Done when:** toggling updates all numbers, the PDF export honours the toggle, and the one-off total reconciles with the difference between the two views.

## B4. Context profile (P1, M)

**Goal:** tell the app what is normal for me so it can classify ambiguous money movements and notice deviations.
Edited on `/profile`, stored in the DB, exportable to TOML.

- **Income sources:** name pattern, category, expected amount ± tolerance, expected day range (e.g. "Employer, €5,200 ± 5%, around the 28th–30th").
- **Recurring transfers:** from-account → to-account (or named person), approximate amount, label and kind
  (e.g. "bunq main → investment account, ~€300, 1st–5th, kind = investment contribution").
- **Investing:** monthly target. Insight: "invested €300 of your €400 target in November".
- **People:** names/accounts of people you transfer to (family, partner) with a default category.

**How the classifier uses it** (confidence 0.7, reason `context:<item>`): a transfer matching a profile item within tolerance gets that label;
an unmatched large transfer to an external account lands in the inbox as **ambiguous transfer** with the question "person, own account elsewhere, or a purchase?".
**Transfer pairing:** an outflow in one account and an inflow of the same amount (±1 day) in another loaded account is proposed as an internal move even if one IBAN is missing from `.env`. Proposal only, one-click confirm, never silent.
**Done when:** with the profile filled in, the synthetic data's monthly investing and salary are labelled with zero manual steps.

## B5. Integrity checks (P1, S) — DONE

**Result:** `hishob/integrity.py`; shown on `/imports`, in the PDF notes and as counts after `import`.

Cheap and builds trust in the numbers; shown on `/imports` and in the PDF notes.
- **ABN balance chain:** each row's `startsaldo` equals the previous row's `endsaldo` per account; a break means missing rows (flag the date range).
- **Card reconciliation:** each Amex repayment equals a statement's charges (verified on the samples: €1,038.37); mismatch → warning.
- **Coverage:** per account, first/last date and gaps longer than N days.
- **Unmapped accounts** (last 4 only) with a hint to add them to `.env`.

## C1. Web dashboard + trends (P2, M)

Everything the PDF shows, interactive, plus month-over-month: category vs its trailing 3-month average, new recurring merchants, merchants that disappeared, price changes in subscriptions. Date-range picker (month / quarter / custom).

## C2. PDF export from the DB (P2, S)

Same report as today but sourced from SQLite, with range and Habits/Everything options. `GET /report.pdf?from=&to=&view=habits`.

## C3. Chat v1: deterministic (P2, M)

A question box on `/ask` that answers common questions **without any AI model**.
- Intents: total spend (category / merchant / account, period), compare two periods, top N merchants/categories, biggest expense, income, invested, subscriptions list, "how many times did I order X".
- Parsing: regex + date phrases ("last month", "in October", "since June") + fuzzy match of entity names against the DB.
- Every answer = number + small table + **"show transactions"** link to the drill-down, so it is auditable. Unknown question → suggests the supported forms.
- Intent schema: `{intent, metric, filters:{category,merchant,account}, period, group_by, limit}`, the same schema C4 will target.

## C4. Chat v2: local LLM as translator (P2, M)

Optional. Run a small model locally (e.g. via Ollama); it **only** converts free text into the intent JSON from C3, which is validated and executed by the same code. The LLM never writes SQL, never does maths, and answers are still generated by code.
- Off by default; no cloud LLM is ever called with real data. A flag can allow it for *synthetic demo data only*.
- Fallback to C3's parser if the model is unavailable or returns invalid JSON.
- Eval set of ~50 questions with expected intents so model changes can be tested.

## C5. Alerts (P2, S-M)

Computed at import time, shown in a feed: a subscription's price changed; a new recurring charge appeared; a category is >X% above its 3-month average; an expected income source did not arrive (from B4).

## D1. GitHub readiness (P2, S-M)

README with problem statement, privacy model, architecture diagram, GIF of the correct-and-recompute loop (from synthetic data); `docs/` (this roadmap, ADRs for key decisions); GitHub Actions (ruff, pytest, gitleaks); licence; issue templates; "Why local-first" section.
Public repo checklist: A0 passed, no real data anywhere in history, demo data only.

---

## P3 (after the local app is solid)

**E1 Hosting.** Two profiles from one image: `owner` (all modules, behind auth) and `guest` (trips only, no finance data). Docker image, single volume for `data/`, reverse proxy with HTTPS. Because the data is sensitive: auth (passkey or password + TOTP), SQLCipher or an encrypted volume, per-session timeout, off-site encrypted backups, no third-party calls. Options to evaluate then: self-host on a small VPS, or run on demand locally and sync only the encrypted DB.
**E2 Email ingestion.** A dedicated mailbox; a poller accepts only allow-listed senders, only `.csv` attachments, size-limited, then runs the import. Risk to design for: spoofed senders (verify SPF/DKIM results), and the fact that the mail provider sees the attachments.
**E3 Delivery.** Monthly PDF by email or to Drive; consider a password-protected PDF.
**E4 Budgets, forecast, net worth.**

## Suite modules (after Finance P1/P2 works locally)

### G2. Trips: group expenses (L)
- **Model:** trip (links to a core event) → members (core people) → expenses `{paid_by, amount, currency, date, category, split}`.
  Splits: equal, by shares, exact amounts, or exclude some members. Soft-delete with an edit history, so a disputed entry can be explained.
- **Money:** integer minor units per currency; one trip base currency; manual exchange rate per expense (no rate API calls).
- **Balances:** who is owed / owes, and the **minimum set of settlements** (greedy match of largest creditor and debtor). Property test: applying the suggested settlements zeroes every balance.
- **UI (phone first):** big "add expense" button, last-used payer and split remembered, per-person view, running total per category.
- **Settle up:** record a settlement; export a summary (PDF / text to paste in a chat).
- **Done when:** a 5-person, 3-currency synthetic trip settles to zero in at most 4 transfers.

### G3. Trip ↔ Finance links (M)
**Minimal version done (without G2):** on any event, not only trips. An event no longer implies a one-off (a trip is part of your
lifestyle); a payment can be shared (even split or fixed share; only your share counts); an incoming payment can be marked a
repayment (settles the receivable, never income). Stored in `annotations.share_cents` / `annotations.repayment` (migration 0005);
event membership stays in `life.db`. The done-when below is a test (`tests/test_shared.py`). Still open: per-person balances,
proposing a repayment automatically from a known person, one transfer covering several events, flagging long-open receivables.

- On a trip, "link bank transaction": pick from Finance transactions in the trip's date range, mapped to a trip expense.
- **My-share accounting:** a linked transaction contributes only my share to Finance spending; the remainder is a **receivable** from the trip's members until settled.
- **Settlement matching:** an incoming transfer from a trip member is proposed as the settlement for that balance (confirm in one click) and is then not counted as income.
- Trip total and "what the trip cost me" appear in the one-off/events panel (B3).
- **Done when:** on synthetic data, paying €800 for four people shows €200 in habits and €600 receivable, and it clears when the three transfers arrive.

**Worked example** (hotel €800 on Booking.com, split four ways: Alex, Sam, Kim, Lee):

| Moment | Alex's habits | Alex's receivable | Alex's income |
|---|---|---|---|
| Before linking | Lodging -€800 (wrong) | 0 | 0 |
| After linking | Lodging -€200 | €600 | 0 |
| Sam pays €200 | -€200 | €400 | 0 (matched to the settlement) |
| Kim and Lee pay | -€200 | 0 | 0 |

Edge cases to handle: partial payments (reduce the receivable); one transfer covering several trips (split across open balances);
cash or an unrecognised sender (mark settled by hand); long-open receivables are flagged, never silently written off.

**Scenario 1: friends do not use the app.** Only the owner's side links to a bank. Friends see the trip through a guest link (G6) or a text/PDF
summary. An incoming transfer is matched through the person record for "Sam" (name or account they pay from); the owner confirms in one click.

**Scenario 2: friends use the app too (decision: shared ledger on one host, "option A").**
Each person keeps a private zone (their own `finance.db`); everyone points at one shared trip ledger. Nothing from `finance.db` is ever shared.
- Alex's habits show his share (€200) plus a receivable of €600. Sam's habits show his share (€200) plus a **payable** of €200 until he pays.
- Sam's €200 transfer to Alex is linked to the settlement on Sam's side, so it is not counted a second time as "money sent to a person".
- **Two-sided confirmation:** Sam marks "I paid Alex €200"; Alex's app sees the incoming transfer and confirms; only then is the ledger entry settled.
  This catches typos and payments that never arrived.
- Sam can add his own expenses (e.g. dinner) to the same ledger; balances are netted across everyone.
- Sam's app only needs the invite link to read the trip and then links his own bank transactions locally.

| In the shared ledger | Never shared |
|---|---|
| Expense description, amount, payer, split | IBANs, account numbers |
| "Sam paid Alex €200 on date X" | Other transactions, balances, categories |
| Display names, change log | Habits, income, investing profile |

**Option B (rejected for now): no server, each app keeps a full copy and trip files are exchanged by hand.** More private (no server at all) but sync is manual and
concurrent edits need merge logic; it would only work cleanly if the ledger is append-only (every edit is a new entry with a unique id, merge = union).
Revisit later as a serverless mode if wanted.

### G4. Pantry (L)
- **Model:** item (name, group, unit, location: fridge/pantry/freezer), stock quantity, minimum level, optional expiry/batch, preferred store.
- **Flows:** quick add; "I used some" (decrement); **running-low list = shopping list** (items below minimum, plus manual additions); check items off while shopping, then "restock" in one tap.
- **Expiry:** an "eat soon" list sorted by date; optional barcode scan (browser camera) with an offline name cache; online product lookup is **off by default** (it leaks what you buy).
- **Done when:** a weekly loop (use items → list generated → check off → stock updated) needs no typing beyond new items.

### G5. Pantry ↔ Finance + "Today" home screen (M)
- Link a grocery-category bank transaction to a shopping list ("order of 4 Dec, €63.45"), optionally with per-item prices to learn typical costs.
- Groceries insight in Finance: spend per month vs items consumed; "what you tend to run out of".
- **Today** screen (core): uncategorised items, trip balances you owe or are owed, running-low count, expiring soon, last import date.

### G6. Guest access (M, ships with E1)
Per-trip capability link (random 128-bit token, revocable, optional expiry) giving a friend the trip view and "add my expense"; nothing else. The guest profile process has no access to `finance.db`.
Rate-limited; no accounts or emails collected; guests are just a display name on the trip.

**Joining without accounts (the invite flow):**
1. The owner creates the trip and adds members (display names).
2. The server issues **one invite link per member** (long random token, revocable, optional expiry); the owner sends each one by chat.
3. Opening the link needs no signup or email: the person sees only that trip, acting as that member, and can add expenses or mark "I paid".
4. A friend who also runs the app uses "Add trip" and pastes the link; their app then reads the trip from the host and links their own bank transactions locally (G3, scenario 2).

Design notes:
- **Per-member links, not one trip-wide link:** the change log can attribute actions ("Sam marked paid"). Trade-off: a forwarded link lets someone act as that member, hence revocation and expiry.
- **Server stores:** trips, member display names, expenses and splits, settlements, change log. **Never:** bank data, IBANs, categories, habits.
- **Host visibility:** whoever runs the server can read the trip ledger (and only that).
- **Host:** the owner's own deployment (E1 guest profile). Friends run nothing; a friend's app is just a client of the host.
- **Tests:** a token for trip X gets 403/404 on trip Y and on every non-trip route; revoked and expired tokens are rejected; the guest profile cannot import the finance module.

## Open decisions (defaults in bold)

1. Web stack: **FastAPI + HTMX** vs a React SPA (more portfolio-flashy, more code, more build tooling).
2. Chat: **deterministic first, local LLM optional** vs LLM from the start.
3. Repo: **fresh `git init` after the A0 scrub** vs keeping any history (there is none).
4. Money in the DB: **integer cents**.
5. Rules storage: **defaults in TOML, user rules in the DB (exportable)**.
6. Name of the umbrella: **keep `hishob`** with modules `finance`, `trips`, `pantry` (or rename now, which is cheapest before the first commit).
7. Trips for friends: **link-based guest access once hosted** vs an on-device-only splitter with no integration.
8. Shared trip ledger when friends also use the app: **one host with per-member invite links (option A, decided)** vs peer-to-peer file exchange (option B, deferred).
9. Where SQL lives: **schema and migrations in numbered `.sql` files (from A2); reporting queries in `.sql` files once past about 10 lines or reused, each tested against `truth.json`; small statements and dynamic SQL stay inline in Python.** No ORM, no aiosql: a loader of about 10 lines is enough. Optional later: `sqlfluff` in CI.
