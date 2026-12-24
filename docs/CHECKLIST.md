# Engineering checklist: ARGOS app (checked 24 Dec 2026)

Checked by reading the code, running the test suite and clicking through every page locally. Nothing was tested on the live
deployment, and no penetration test was done.

## Fixed in this update
- **Workspace creation:** pressing Enter after the name no longer creates the workspace. A brand name is now required.
- **Forms:** brand and competitor forms no longer submit half-filled on Enter.
- **Workspace switching:** typed text and results no longer carry over into another workspace.
- **Spend limits:** monthly caps now apply to "Run measurement", "Quick Test" and content briefs, not only to Autopilot.
- **Freezes:** a long dotted string or a page with thousands of unclosed tags could stall the app for minutes.
- **Page scoring:** a paragraph inside a list item was counted twice.
- **Unsafe text:** more places that show user, model or website text are now escaped.
- **Messages:** "Saved" and "Imported" confirmations were wiped before they could be read.
- **Login:** opening a new tab no longer resets the wrong-password slow-down.
- **Crashes:** a deeply nested backup file and two sessions saving one setting at once.
- **Errors:** visitors no longer see tracebacks (`showErrorDetails = "type"`).

## In place
| Topic | How |
|---|---|
| SQL injection | Bound parameters (SQLAlchemy Core) |
| XSS / Markdown injection | `e()` and `md()` escaping; report HTML has a strict CSP |
| CSRF | Streamlit XSRF protection is on |
| SSRF, open redirects | Private addresses blocked, every redirect re-checked |
| CSV formula injection | Cells are neutralised |
| Secrets, environment variables | From env or Streamlit secrets; none found in the files |
| Input validation, server side | Lengths, domains, URLs |
| File upload security | Backup type, size, columns and checksum checked |
| Timeouts, retries, exponential backoff | Web fetches and AI calls |
| Rate limiting | Crawler delay, per-minute, per-day and monthly AI caps (no per-visitor limit) |
| Caching | AI response cache and short score cache |
| Database indexes, constraints, transactions | Yes |
| Migrations | Schema version with additive upgrades only |
| Backups | Manual export and restore |
| Race conditions | Spend ledger and counters locked; approvals cannot run twice |
| Time zones | Stored in UTC |
| Accessibility, mobile | Labelled fields, reduced motion, no sideways scroll at 390 px (not screen-reader tested) |
| Health check | Streamlit's `/_stcore/health` |
| Automated tests | pytest suite, plus `.github/workflows/tests.yml` (not yet run on GitHub) |

## Missing or only partly there
| Topic | State |
|---|---|
| Authentication | One optional shared password. **Check that `ARGOS_APP_PASSWORD` is set on the public app.** |
| Accounts, 2FA, SSO, passkeys, magic links, password reset, RBAC, row-level security, sessions per user | None: there are no user accounts |
| Monitoring, error tracking, uptime checks, alerting | None |
| Structured logging, audit logs | Plain logs only; approvals record who decided |
| Automatic backups, disaster recovery | None. On Streamlit Cloud without `DATABASE_URL` the data is lost on reboot |
| Encryption at rest | Depends on your database host |
| Security headers, clickjacking protection | The app cannot set them; they depend on the host |
| Staging environment, load testing, penetration testing | Not done |
| Soft deletes | No: deleting a workspace is permanent (name must be typed) |
| Circuit breaker, message queue, background jobs, cron | None; agents run when you press "Run Due Agents" |
| Dependency vulnerabilities | One open: `pillow` 13.0.0 (CVE-2026-137940), no fixed release yet |
| Data privacy (GDPR) | Export and delete exist; no privacy notice |

## Not needed at this size
Load balancing, API gateway, reverse proxy, horizontal scaling, read replicas, distributed tracing, infrastructure as code,
webhooks.
