# OpportunityRadar

A complete local opportunity-management MVP: **React frontend + FastAPI backend + SQLite storage + four n8n workflows + local AI drafting**.

Find opportunities, inspect eligibility and match scores, prepare application packets, attach documents, review drafts, approve or reject packets, record manual submissions, and track deadlines from one workspace.

## Open the app

**http://localhost:8000**

Your private local password is in **`.local/ui-login.txt`**. There is no username. This app login is separate from the optional n8n editor account at http://localhost:5680.

For a fresh copy, keep Docker Desktop running and execute from this folder:

```sh
python3 scripts/start.py
```

The script creates private local credentials, uses the included production frontend bundle, builds the backend, imports and publishes all four n8n workflows on the first run, and starts the services. Docker and Python 3.9+ are required. A Node installation is only needed if you change frontend source or use a source checkout without its production bundle; use Node 22.12+ in that case.

To run the demonstration or verify the deployed workflows:

```sh
python3 scripts/demo.py
python3 scripts/verify.py
```

Your existing service on port 5678 is preserved. This project's n8n uses 5680; change `N8N_PORT` in `.env` if necessary.

## What you can do

| Screen | Functionality |
| --- | --- |
| Overview | Counts from your database, top eligible matches, upcoming deadlines, pending reviews, and discovery controls |
| Opportunities | Search, eligibility/type filters, deadline sorting, full score explanations, source rules, preparation, and manual opportunity intake |
| Applications | Status tracker, persistent checklists, draft packets, document attachments/downloads, and manual submission evidence |
| Approval queue | Inspect approved facts, edit drafts, approve for manual use, reject, and inspect prior decisions |
| Inbox | Deadline reminders, source changes/failures, missing-information notices, review-ready packets, and read/unread controls |
| My profile | Education, skills, interests, goals, availability, preparation window, score threshold, approved facts, AI consent, and autonomy |
| Sources | Toggle feeds, add/remove permitted RSS/JSON/API sources, configure credibility, and persist settings |
| Activity log | Searchable decision/action history with scores, reasons, timestamps, and full details |

The layout includes desktop and mobile navigation, keyboard-accessible dialogs, loading/error/empty states, draft export, and a protected browser session. All records come from the running backend. Browser commands go through n8n via a server-side proxy; infrastructure keys are never included in browser JavaScript.

## The initial demo

The starting profile is **Demo Student**, and the six opportunities are **fictional**. A banner and opportunity labels identify the demo. On the first run:

- 6 opportunities are discovered.
- 2 pass eligibility and produce application packets.
- 2 need additional information.
- 2 fail eligibility or have expired.
- Nothing is submitted or sent.

The initial sample deadlines are anchored to the first discovery and persist, so they naturally expire over time. A clearly marked sample text attachment may be present from integration verification.

To make the workspace yours:

1. Open **My profile**, replace the sample details, and add truthful approved facts.
2. Choose an autonomy level and save.
3. Open **Sources**, configure real permitted feeds, and save.
4. Run **Discover now** to refresh matches and rebuild packets for the current profile.
5. Add a verified opportunity manually if its organiser has no structured feed.

Existing records remain in the tracker when you disable a source. Close old demo applications if you no longer want their reminders. Profile/source changes that alter a packet invalidate old approvals; re-check the updated packet.

## Local AI

This machine is configured to use its existing **`llama3.2:3b`** Ollama model through Docker Desktop. Real draft generation was verified from both the host and backend container. The app only uses the model after you enable consent in **My profile**, save, and refresh your matches. Only the opportunity title and the facts you approved are sent to the configured model. Attached documents are not sent to it.

On another machine, enable the optional local model with one of these commands:

```sh
# macOS with Ollama installed: reuse an installed text model, or download one.
python3 scripts/enable_ai.py

# Cross-platform Docker option; downloads the model and Ollama image.
python3 scripts/enable_ai.py --docker
```

Choose a specific model with `--model MODEL_NAME`. Configuration is saved in `.env`, and the backend is restarted. For host mode on macOS, `scripts/start.py` starts the local Ollama server when it is configured but stopped.

With no model or no consent, truthful starter templates work immediately. Invalid model output or connection failures fall back to templates with a visible warning. Every generated draft remains subject to review. Eligibility and ranking always use transparent rules; a model cannot override a hard constraint.

## Human control

| Mode | Behavior |
| --- | --- |
| Assist | Recommend opportunities; you explicitly trigger preparation |
| Balanced | Prepare eligible packets above your score threshold; schedule reminders |
| Proactive | Prepare packets and handoff links; final portal interaction remains manual |

An approval makes the current packet **ready for manual submission**. It does not submit an application, send a message, share a document, or accept an offer. Open the official source, complete its application yourself, then record your confirmation in the packet.

Draft changes create a fresh pending approval. Profile or source changes invalidate stale approvals. Rejecting or closing a packet stops its reminders. Submitted applications require both prior approval and a user-provided confirmation reference/note.

Documents can be attached as PDF, DOCX, or UTF-8 text, up to 10 MB each. They remain in your persistent local data volume. Downloads require an authenticated session and are served as attachments. No external document upload or portal submission adapter is configured.

## Discovery sources

The initial sources are fictional demo data (enabled) and the public Remotive internship adapter (disabled). The Sources page supports:

| Type | Behavior |
| --- | --- |
| Demo | Six fictional records for reproducible demonstration |
| Remotive | Discover actual remote internship listings; unverified deadlines/rules need review |
| JSON | A maintained HTTPS array of normalized records, or `{"opportunities": [...]}` |
| RSS / Atom | Extract title, source link, and description; eligibility/deadline remain unverified |

Use official, permitted feeds and respect their terms. Source fetches are cached for at least six hours. Remotive source attribution and links are retained; see its [official API documentation](https://github.com/remotive-com/remote-jobs-api).

`config/opportunities.example.json` defines the normalized JSON schema. Only set `eligibility_verified=true` after checking **all** mandatory source rules. Unknown rule fields and ambiguous timestamps are rejected. Deadlines must include a time and timezone, for example `2027-01-15T18:29:59Z`. A publication date is never treated as an application deadline.

Initially sources come from `config/sources.json`. After saving Sources in the app, database settings take precedence over that file. The frontend also supports manually entering verified source details and hard restrictions without writing JSON.

An empty Remotive response is valid and does not mean there are available matching internships. Generic feed discovery cannot guarantee complete scholarship/hackathon coverage. Configure your institution's feeds or add verified listings manually.

## Ranking and planning

Mandatory rules cover degree, branch, citizenship, location, study year, age, deadline, minimum lead time, and available hours before the deadline. Unknown mandatory information is flagged; a high score never makes an ineligible user eligible.

| Criterion | Weight |
| --- | ---: |
| Skill and interest match | 30% |
| Goal alignment | 20% |
| Benefits | 15% |
| Effort fit | 15% |
| Deadline urgency | 10% |
| Source credibility | 10% |

The opportunity detail view shows the points from each criterion, missing information, and failed rules. These are inspectable starting heuristics, not learned outcome predictions. Automatic preparation occurs only when eligibility passes and the score meets your profile threshold.

Reminders are scheduled at future points 7 days, 3 days, 1 day, and 6 hours before verified deadlines. Preparing within 72 hours also creates an urgency notice. An hourly n8n trigger delivers due reminders once into the in-app inbox. Local shutdown delays delivery until services are running again. There is no default email, Telegram, or calendar integration.

## Architecture

```mermaid
flowchart LR
    UI[React workspace] --> S[Session-authenticated API]
    S --> N[n8n authenticated webhooks]
    N --> D[Discover and normalize]
    D --> E[Eligibility and scoring]
    E --> P[Drafts / checklists / approval queue]
    P --> DB[(Persistent SQLite + local documents)]
    P --> L[Optional local Ollama]
    U[User review] --> UI
    N --> R[Scheduled reminders]
    R --> I[In-app inbox]
```

| Workflow | Trigger and purpose |
| --- | --- |
| `workflows/01-discovery.json` | Manual/webhook plus 08:00, 14:00, 20:00 Asia/Kolkata; discovery through preparation |
| `workflows/02-reminders.json` | Hourly/manual reminder dispatch |
| `workflows/03-commands.json` | Authenticated profile/tracker/approval commands |
| `workflows/04-errors.json` | Automatic failure recording and inbox notification |

All four workflows are imported and published by startup. The workflows require the included backend; they are not standalone portal scrapers.

## Separate local users

Click the profile name at the top of the sidebar to create or switch user workspaces. A new workspace starts with an empty listing and application history. Complete **My profile**, choose its **Sources**, then **Refresh radar** to discover real listings. Profiles, source settings, rankings, applications, documents, and notifications are stored separately. Public listings can overlap; scores depend on each profile and configured sources.

These workspaces share the existing local operator password. They are intended for one operator managing local profiles, not independent accounts on a public server. The original profile remains the `default` workspace. Other databases and documents live under `/data/users/<user_id>/` in the existing Docker volume.

Browser requests use a signed workspace cookie. The backend forwards that selection to n8n; a discovery run keeps its user ID for every stage even if the browser switches users. API clients include `user_id` in `/commands`, `/runs`, or the discovery webhook body (omitting it selects `default`). Preserve the complete returned run ID, including its user prefix, for subsequent stage requests. Authenticated `GET /users` lists available workspaces.

Scheduled discovery at 08:00, 14:00, and 20:00 Asia/Kolkata lists all users and processes each workspace with its own sources and profile. Manual execution in the n8n editor uses `default`; **Refresh radar** in the app runs for the selected user. Hourly reminders dispatch separately across all workspaces. Apply workflow changes with `python3 scripts/start.py --reimport`.

## Development

```sh
# Backend checks
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q

# Frontend changes (Node 22.12+)
cd frontend
npm ci
npm run dev
```

The dev server proxies `/ui` to the backend at port 8000. Sign in through the dev server to establish its session. For the packaged production build, run from the project root:

```sh
python3 scripts/build_frontend.py
python3 scripts/start.py
```

The build helper verifies the bundled frontend against a source hash and rebuilds only after source changes. The distributable includes compiled assets so Docker startup does not need npm network access inside its container.

`python3 scripts/build_workflows.py` regenerates workflow exports. `python3 scripts/start.py --reimport` replaces the four bundled workflows in this dedicated stack; normal starts preserve workflow edits.

See [docs/INTEGRATION.md](docs/INTEGRATION.md) for API contracts and [docs/VALIDATION.md](docs/VALIDATION.md) for what was tested and the remaining verification limits. Framework references: [Vite production builds](https://vite.dev/guide/build), [n8n HTTP requests](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.httprequest/), and [n8n CLI import/publish](https://docs.n8n.io/hosting/cli-commands/).

## Operations and persistence

```sh
docker compose ps
docker compose logs --tail=100 radar n8n
docker compose stop
docker compose up -d
```

Profiles, opportunities, decisions, documents, approvals, and reminders persist in `radar_data`. n8n workflows and encrypted credentials persist in `n8n_data`. Normal restarts preserve both. Keep `.env`, its encryption key, and the volumes with your backups. `docker compose down -v` deletes stored data; do not use it casually. If deliberately resetting volumes, also remove `.local/initialized` before startup.

Passwords and snapshots are private and gitignored. To rotate the browser password, set a new `RADAR_UI_PASSWORD` in `.env`, run `python3 scripts/setup.py`, and restart `radar`. Existing browser sessions then become invalid. The app uses HTTP-only SameSite cookies, same-origin mutation checks, login throttling, and a server-side n8n proxy.

## Scope

This is a **local MVP with separate operator-managed user workspaces**, a working frontend, backend, automation, local files, and optional model integration. Demo content remains fictional; live sources retain missing-data warnings until deadlines and eligibility are verified. Portal-specific automatic submission, offer monitoring, payments, email delivery, calendar synchronization, independent user authentication, and public hosting are outside this implementation. The stack binds to loopback; a public deployment needs its own HTTPS, identity, database, and operational design.
