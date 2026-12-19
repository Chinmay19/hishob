# hishob

[![CI](https://github.com/Chinmay19/hishob/actions/workflows/ci.yml/badge.svg)](https://github.com/Chinmay19/hishob/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Reads your ABN AMRO, bunq and Amex CSV exports and builds a PDF report on your spending habits.
**Everything runs locally.** No network calls, nothing is uploaded, nothing is logged except file names and counts.

## One-time setup

```bash
uv sync                      # installs reportlab + matplotlib (Python 3.11+)
cp .env.example .env         # then put YOUR account numbers in .env
cp rules.local.example.toml rules.local.toml   # optional: personal categorisation rules
```

`.env` maps your account numbers to friendly names. Every account listed there counts as *yours*, so a transfer
between two of them is treated as an internal move (not spending, not income):

```
ACCOUNT_ABN_SALARY=NL..ABNA..........
ACCOUNT_ABN_CURRENT=NL..ABNA..........
ACCOUNT_BUNQ_MAIN=NL..BUNQ..........
ACCOUNT_BUNQ_SAVINGS=NL..BUNQ..........     # round-up / savings pot: list it even without an export file
OWNER_NAMES=First Last,F. Last
```

The credit-card export carries no account number, so it is named by `CARD_ALIAS` (default `AMEX`).
An ABN account can be given as IBAN and/or the old numeric number (`ACCOUNT_ABN_CURRENT=NL..ABNA..,0123456789`).
The report only ever shows the last 4 characters of an account number.

## Try it with synthetic data (no bank files needed)

```bash
./run_demo.sh          # writes demo/ (fake exports in all three formats) and reports/demo-report.pdf
```

`docs/sample-report.pdf` is the result. The demo persona, accounts and merchants are invented; the generator
(`hishob/demo_data.py`) also writes `truth.json`, the answer key the tests compare the pipeline against.
`python -m hishob demo-data --out demo --seed 7 --overlap` makes other variants.

## Run on your real files (manually, monthly)

1. Export the files from the banks and drop them in a folder, e.g. `csvfiles/` (top-level `*.csv` only; sub-folders such as `samples/` are ignored).
2. Run:

```bash
uv run python -m hishob --input csvfiles --env .env
# -> reports/spending-report-<today>.pdf
```

Options: `--out file.pdf`, `--from 2026-06-01 --to 2026-11-30`, `--rules extra.toml` (repeatable).
The format of each file is detected from its header row, so file names do not matter.

| Source | Expected export |
|---|---|
| ABN AMRO | one CSV with both accounts (`accountNumber;mutationcode;transactiondate;...`) |
| bunq | one CSV per account (`"Date","Interest Date","Amount","Account","Counterparty",...`) |
| Amex | monthly activity CSV (`Datum,Omschrijving,Bedrag,...`), either the short or the extended export |

## How the numbers are built

- **Spending** = money out to the outside world, net of refunds. **Income** = salary, gifts, interest, other money in.
- **Excluded**: transfers between your own accounts (including bunq round-ups), and credit-card repayments
  (the individual card purchases are already counted as spending, so counting the repayment would double it).
- **Invested** (e.g. Trading 212) is reported separately, not as spending.
- The first/last month are **partial** if the data does not reach the month boundary; they are shaded and left out of monthly averages.
- Recurring payments = same merchant in at least half the months with a steady monthly total.
- **Events, shared payments and one-offs** are separate choices (web app, **Event & sharing** on any transaction):
  - an **event** (e.g. "Lisbon trip") only groups transactions; it changes no number by itself, so trips stay part of your
    normal spending;
  - a **shared payment** counts only **your share** (an even split or a fixed amount); the rest is shown as owed to you;
  - a **repayment** (a friend paying you back) settles what you are owed and is never counted as income;
  - a **one-off** is left out of the Habits view.
  The Events page and the dashboard show what each event cost you, what you paid and what is still owed to you.
- **Split transfers** (Profile page): one payment that is several things, e.g. a monthly transfer abroad that pays an EMI
  fixed in rupees, a fee, and invests the rest. Each part has its own category and kind (spending, investment, transfer),
  so the investment counts in Invested and your investing target while the EMI counts as a fixed cost. A foreign-currency
  part is converted at the rate you enter, valid from a date (earlier payments keep their rate); nothing is fetched online.
  Any single payment can be adjusted by hand. A payment smaller than its fixed parts is not split and keeps its label.

## Improving categories

Every transaction is matched against `rules.toml` (defaults) after `rules.local.toml` (yours, checked first). First match wins.
The last page of the report lists the biggest **Uncategorised** merchants: add a rule for them:

```toml
[[rule]]
match = ["SOME SHOP"]          # substring; also: words = [...] (whole word), regex = [...]
category = "Shopping"
merchant = "Some Shop"         # optional tidy name
# kind = "income"|"investment"|"spending" (default) ; direction = "in"|"out" ; sources = ["amex"]
```

In the web app, the **Profile** page holds what is normal for you: income sources, recurring transfers and people you pay,
each matched by text and optionally an expected amount (± a tolerance) and days of the month. Rules come first; a profile
item labels what they leave over (reason `context:<id>`). Manual labels are never changed. The page also tracks a monthly
investing target and exports the profile as TOML for a backup. The **Inbox** asks about large bank transfers nothing
explained, and proposes pairs of equal in- and outflows between your accounts as internal transfers (one click to confirm).

## Privacy

- `.env`, `csvfiles/`, `demo/`, `reports/`, `rules.local.toml`, databases and PDFs are gitignored (the only PDF allowed is the synthetic `docs/sample-report.pdf`).
- Console output never prints transaction content (there is a test for it). Tests use only synthetic data.
- **Commit guard:** `git config core.hooksPath .githooks` (already set by `git init` here) runs `scripts/check_privacy.py` before every commit.
  It blocks bank exports, env files, PDFs, IBAN-like numbers with real check digits, and any term in your local, gitignored `.privacy-denylist`
  (one name/merchant per line). Run it by hand any time: `python3 scripts/check_privacy.py --all`.
- Personal merchants and people belong in `rules.local.toml`, never in `rules.toml`.
- Heads-up: a generated PDF contains merchant names and amounts, so treat your real reports as sensitive.

### Keep a history in a local database (recommended)

```bash
uv run python -m hishob import --input csvfiles --env .env     # add exports; safe to repeat, overlaps never duplicate
uv run python -m hishob serve --demo                           # try the web app on synthetic data first (nothing of yours is used)
uv run python -m hishob serve --env .env                       # local web app at http://127.0.0.1:8000: drop CSVs, see the dashboard
uv run python -m hishob reclassify --env .env [--dry-run]       # re-label stored transactions from the current rules (manual labels are kept)
uv run python -m hishob report --env .env                      # PDF from the stored labels
```

The database lives in `data/hishob.db` (gitignored; override with `--db`). Money is stored as integer cents, full account numbers are never written
(counterparties are kept as keyed hashes, key in `data/.secret`), and re-importing the same or overlapping exports adds nothing.
Back up `data/.secret` together with the database: the database refuses to open with any other key, because a different key
would make every re-imported row look new.
If you fix your `.env` after a first import, run `reclassify` (or import again): stored rows are re-linked to your accounts
from their keyed hashes, so the original CSVs are not needed, and nothing is duplicated.
One exception: an account you add as a plain number (no IBAN) is only linked to rows that list it as an IBAN when you
import those CSVs again, because the IBAN cannot be worked out from the plain number.

### Run a stable copy in Docker (optional)

`compose.yaml` builds the app from the `main` branch on GitHub, never from your working copy, so you can keep a stable
version running while you change the code. It mounts `data/`, `.env` and `rules.local.toml` from `HISHOB_DIR`
(default: the folder that holds `compose.yaml`). The image itself contains only the app (see `.dockerignore`).

```bash
make update     # back up data/, rebuild from the latest main, restart, wait until healthy
make status     # state, health and app version
make logs       # what it is doing
make backup     # copy data/ to backups/ (stops the app for the copy)
make stop       # stop
make help       # every target; make where shows the folders it uses
open http://127.0.0.1:8100          # this computer only: the port is published on 127.0.0.1
```

The targets use `~/hishob-prod` if it holds a `compose.yaml` (with `HISHOB_DIR` in its `.env`), otherwise this repo.
Override with `make update PROD_DIR=/some/folder`. Without make: `docker compose up -d --build` does the update, but
does not back up first.

- **One app per database.** Do not run `serve` on the same `data/` while the container is running.
- **Back up `data/` before updating** (copy the folder, `.secret` included). A newer `main` may migrate the database, and an
  older version then refuses to open it.
- `.env` and `rules.local.toml` must exist (`rules.local.toml` may be empty), or Docker mounts an empty folder in their place.
- On Linux, make `data/` writable for the container's user: `sudo chown -R 10001 data` (Docker Desktop on a Mac needs nothing).
- Compose gives the app a network of its own; do not attach other containers to it (the app has no login).
- Inside the container the app listens on all of the container's interfaces; this is the only exception to "loopback only",
  allowed when `HISHOB_IN_CONTAINER=1` is set *and* it runs in a container. The Host check still refuses non-loopback names.

## Tests

```bash
uv run pytest          # synthetic data only; also runs tests/private/ if you have it locally
```

## Roadmap

The full backlog, scoping and architecture (a unified finance / group trips / pantry suite) are in [`docs/ROADMAP.md`](docs/ROADMAP.md).
The live backlog (epics, stories, tasks) is in [Issues](https://github.com/Chinmay19/hishob/issues), grouped by [release milestones](https://github.com/Chinmay19/hishob/milestones).
Done so far: CSV parsing for three banks, classification, PDF report, synthetic demo data, SQLite store with de-duplication.
Next: a labels layer so category fixes re-run the analysis instantly, then the local web app.

## Contributing and license

See [`CONTRIBUTING.md`](CONTRIBUTING.md) (workflow, conventional commits, and the one rule: synthetic data only) and [`SECURITY.md`](SECURITY.md).
Released under the [MIT License](LICENSE).
