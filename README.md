# IT Service Desk & Asset Management

A local, single-operator IT support training application. It models the work of a help desk: record user issues, assess impact and urgency, assign responsibility, escalate, record investigation notes, resolve, close and report on service tickets. Assets are registered and linked to tickets.

**Stack:** Python 3.10+ standard library, SQLite, HTML/CSS. No packages, accounts or billing required. Flask was intentionally omitted to simplify local installation and testing.

## Run

```bash
python3 -m unittest -v test_desk.py
python3 desk.py --db data/demo.sqlite3 --demo
```

Open http://127.0.0.1:8070. Demo data is fictional; the demo command requires an empty database. Use a different path for another run. For a clean workspace run simply `python3 desk.py`. Stop with Ctrl+C. Export ticket CSV from the UI or use `python3 desk.py --export reports/tickets.csv --no-serve`. Choose an unused port with --port if necessary.

## Workflow

```text
User request -> Ticket (impact + urgency) -> Assign L1
                                             |
                                      In Progress
                                       /       \
                               Escalated       Resolved
                                  |                 |
                               L2 / Resume         Closed
```

Only defined status transitions are permitted. An operator must assign an owner before investigation; escalation, resolution and closure require a reason. Resolved tickets can be reopened; closed tickets cannot be edited. Notes and transitions are recorded in an append-only application event history. Reopening retains the original due time and clears prior resolution time.

| Impact + urgency | Priority | Training resolution target |
|---:|:---:|---:|
| 6 | P1 | 1 elapsed hour |
| 5 | P2 | 4 elapsed hours |
| 4 | P3 | 24 elapsed hours |
| 2–3 | P4 | 72 elapsed hours |

These targets are illustrative and not a company's SLA. Breaches depend on timestamps; no working-hours calendar, pausing, first-response SLA or escalation automation is implemented.

## Screens and features

- Dashboard: active, breached and resolved tickets; asset count.
- Ticket queue: category, priority, status, owner and SLA state; click a ticket for its timeline.
- Asset registration: unique tag, type, location, user and lifecycle status.
- Reports: CSV escaping for formula-like text.
- Service operations: update status, assign owner, escalate and append notes.

## Workplace simulation

A fictional employee cannot access a shared printer. Register their laptop, create a Network ticket and explain impact/urgency. Assign a technician and investigate the cause. Log the tests (IP address, DNS, ping, print queue); escalate if a shared device is unavailable to multiple users. Use simulated results and label them as such. Reopen if a result is unconfirmed. Close only after verification, export the CSV and document the ticket timeline.

Second exercise: log a P1 outage; test how the SLA state changes as its due time passes. Do not enter real employee records, passwords or employer information.

## Verification

`test_desk.py` covers priority/SLA, asset integrity, workflow, HTML and CSV escaping, and actual local HTTP GET/POST/export plus rejection of an invalid form token. See evidence.txt for the real test output and a reproducible fictional demonstration. sample-dashboard.html is a static export from the local test application; it is not interactive when opened as a file.

## Limitations

This is a local portfolio prototype, not ITIL-certified or production ITSM. It listens on loopback, has basic CSRF protection and escapes displayed text, but has no authentication, role-based permissions, multi-tenant access, email integration, enterprise identity or tamper-proof audit logs. Do not expose it on a LAN or internet. Device status is recorded at registration; lifecycle edit/decommission workflows are future work. No real employee incidents are claimed. Personal mastery requires your own test run and independent changes.

**Independent improvement:** implement a read-only asset detail view with related tickets, tests and a migration plan. AI-assisted starting implementation; describe personal contributions accurately.
