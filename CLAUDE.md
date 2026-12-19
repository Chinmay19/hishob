# hishob: notes for coding agents

Read `CONTRIBUTING.md` first: no real data ever, Conventional Commits, one PR per change, and the door rules.

## Every change ships a clickable HTML mockup

Each PR that changes what a person sees or does in hishob includes a clickable HTML mockup that shows how the change works.

- **Where:** `docs/mockups/<branch-name>.html`, one file per PR. Update the file when the PR changes; never edit the mockup of a merged PR.
- **What it shows:** the flow, not one still screen. Every state a person passes through is clickable: the starting page, the action, the preview or confirmation, the result, and any error or empty state the change adds.
- **Standalone:** one HTML file with inline CSS and vanilla JS. No CDNs, web fonts, images from the web, analytics or network calls, the same as the app.
- **Looks like the app:** reuse the design tokens and patterns in `hishob/web/static/app.css` (dark studio style, category colour slots, 24-pixel stroke icons). A phone change is shown in a phone-sized frame.
- **Synthetic data only:** names like `Alice Example` and `Landlord BV`, IBANs like `NL00…`, amounts from `demo_data`. The privacy check runs on mockups too.
- **The PR description links the file** under "How to check". The agent also publishes the mockup as a private Claude artifact and gives the owner the link.
- **No visible change** (refactor, tests, CI, schema only): no mockup. The PR description says "No mockup: no visible change".
