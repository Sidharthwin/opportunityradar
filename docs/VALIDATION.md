# Verification record

Verified on 10 November 2026 with Docker Desktop on macOS, n8n 2.46.7, Python 3.12 in the backend container, and Python 3.9 for host-side tests/scripts.

| Check | Outcome |
| --- | --- |
| Import credential and four workflows through the n8n CLI | Passed |
| Publish all four workflows and start n8n | Passed |
| Reimport packaged workflows, republish, and restart | Passed |
| Execute complete discovery through real authenticated n8n production webhook | Passed: 6 discovered, 2 eligible, 2 need information, 2 ineligible |
| Prepare application packets and pending reviews | Passed: 2 packets, 2 pending approvals; no submissions |
| Repeat actual n8n discovery | Passed: no duplicate opportunities, packets, approvals, or reminders |
| Read full tracker through n8n command webhook | Passed |
| Missing webhook credentials | Rejected: HTTP 403 from n8n |
| Unsupported command | Rejected: HTTP 422 preserved through n8n |
| Invalid profile year | Rejected: HTTP 422 preserved through n8n |
| Unknown approval ID | Rejected: HTTP 404 preserved through n8n |
| Inject all-source failure in fictional demo configuration | Passed: discovery failed, Error Trigger logged the execution and created an inbox notification; sources restored |
| Backend container restart / rebuild | Stored profile, opportunities, packets, and pending reviews retained |
| Live Remotive HTTP adapter | Endpoint responded successfully; returned 0 internship matches at verification time |
| Existing host local model | llama3.2:3b on Ollama; actual JSON-schema-constrained draft generation passed |
| Backend container to local AI | Passed through host.docker.internal; generated a reviewed-required draft from fictional approved facts |
| React production build | Passed using React 19.3.1 and Vite 8.3.7 |
| Frontend HTML and compiled assets | Served successfully from the Docker backend |
| Browser session boundary | HTTP-only cookie login, same-origin checks, rate limit, authenticated n8n proxy, and logout passed |
| Local document attachment/download | Passed from the running application; sample fictional text document persisted |
| Checklist mutation through app + n8n | Passed; original checkbox state restored after verification |
| Automated decision, API, persistence, and workflow checks | 19 passed |

The error-monitoring test exposed that this n8n version requires the error workflow to be published too. Startup now publishes it before the other workflows. The original service occupying host port 5678 was preserved; this stack runs on port 5680.

The test run intentionally creates failed execution entries and failure notifications. These are expected audit records, alongside successful runs. The final source configuration is restored to fictional demo enabled / Remotive disabled.

## Reproduce

```sh
python3 scripts/start.py
python3 scripts/demo.py
python3 scripts/verify.py
```

For the fictional demo only, this additional check temporarily injects a source failure and restores `config/sources.json` in a `finally` block:

```sh
python3 scripts/verify.py --inject-source-failure
```

Run source mutation tests sequentially. Unit tests use an isolated demo source configuration, independent of live source settings.

```sh
.venv/bin/python -m pytest -q
```

## Verification limits

The existing local llama3.2:3b model was run successfully on this machine. Generated drafts were tested with fictional facts from both the host and backend container. Consent guards, invalid output fallback, and template behavior also have automated coverage. The default demo profile retains its consent choice; real user facts are only sent to the configured model after consent.

The in-app browser access host was unavailable. A native Brave tab opened the production app and exposed the expected login page, but the user was actively switching the browser window during interaction checks. Further native automation was stopped to avoid interfering. Full visual/responsive and interactive browser QA was therefore not completed. Production build, asset serving, and actual application HTTP workflows were verified instead.

The first containerized npm installation encountered a connection reset. The final distribution uses a verified prebuilt frontend bundle with a source hash; Docker does not run npm. Frontend source changes are built on the host through scripts/build_frontend.py.

RSS/JSON normalization is tested with fixtures. Remotive returned no matching internship records, so the live request verifies connectivity rather than a live eligible application. Live feeds without verified deadlines or complete hard rules correctly require information and do not auto-prepare applications.

No external application was submitted, no personal document was shared, and no message was sent. There are no configured portal, email, or calendar adapters. The application now includes a full React dashboard, editable profile, opportunity/detail views, tracker, review UI, local documents, inbox, sources, and activity log. The packet review and manual submission tracking paths are tested with isolated fictional records. Scheduled triggers are imported/published; the end-to-end pipeline is exercised immediately by webhook rather than waiting for wall-clock schedules. The reminder delivery/idempotency logic is tested with controlled due times.
