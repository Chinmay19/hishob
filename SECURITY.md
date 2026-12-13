# Security policy

hishob handles sensitive financial data, so please report vulnerabilities **privately**:
use *Security -> Report a vulnerability* on the GitHub repository (private advisory). Do not open a public issue.

Please never include real bank exports or account numbers in a report; a description or synthetic example is enough.

Design principles that a report should be measured against:
- bank data never leaves the machine the app runs on; there are no third-party calls with real data
- raw account numbers are not stored (counterparties are keyed hashes)
- guest/trip access (planned) can never reach the finance database
