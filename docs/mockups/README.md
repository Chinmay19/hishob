# Mockups

One clickable HTML file per PR that changes what a person sees or does, named after the PR's branch
(`docs/mockups/feature-42-transactions-page.html`). Open it in a browser: it needs no server and no network.

Rules (also in `CLAUDE.md` and the PR template):
- Show the whole flow: start, action, preview or confirmation, result, and any new error or empty state.
- One standalone file: inline CSS and vanilla JS, no CDNs, fonts or network calls.
- Reuse the look of `hishob/web/static/app.css`. Phone changes are shown in a phone-sized frame.
- Synthetic data only (`Alice Example`, `NL00…` IBANs, amounts from `demo_data`).
- A merged PR's mockup is never edited; a later change gets its own file.
