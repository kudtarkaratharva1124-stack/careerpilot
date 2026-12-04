# CareerPilot

CareerPilot is a private career workspace built with Next.js, FastAPI and SQLAlchemy. This repository upgrade adds account-scoped profiles and documents, public ATS job discovery, explainable profile matching, tailored application materials, explicit approval before application handoff, and deployment support for Vercel and Render.

## Implemented product flows

- Email/password registration and login with revocable signed, HttpOnly sessions, scrypt password hashing, per-email persistent login throttling, and strict mutation-origin checks.
- Account-scoped profiles, uploaded resumes, generated PDFs, applications, preferences, approvals and audit records.
- SQLite for local development and PostgreSQL through `DATABASE_URL` for production; Alembic migrations.
- Local private storage for development and private S3-compatible storage when configured.
- Public Greenhouse, Lever and Ashby job board connectors with normalized listings and source-key deduplication.
- LinkedIn is deliberately not scraped or automated. A LinkedIn integration requires a LinkedIn-approved API/product, app review and credentials; no credentials are included.
- Explainable deterministic matching, missing catalogue skills, and an explicit manual eligibility review prompt. Scores are not hiring probabilities.
- Job-specific PDF resumes built from the reviewed profile, factual cover-letter draft, and user-editable answer storage.
- Approval snapshots bound to job URL/description, resume filename and SHA-256-verified PDF bytes, cover letter, and answers. Resume bytes are rechecked at download, approval, and handoff. Edits invalidate pending approvals and submission validates the exact current snapshot.
- Submission is a manual handoff only. Idempotency keys and one handoff per application prevent accidental duplicate records. No employer website form is submitted by CareerPilot.
- Preference-backed scheduled public-board discovery worker. Email delivery and external reminders require a configured provider and are not falsely represented as active.
- Responsive frontend includes authentication, dashboard, integrations, discovery, matching, resume, preparation, approval, tracking, preferences and profile views.

## Local development

Requires Python 3.11+, Node.js 20+, and npm.

```sh
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export SESSION_SECRET="replace-with-a-random-secret-of-at-least-32-characters"
export COOKIE_SECURE=false
alembic upgrade head
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

In another terminal:

```sh
cd frontend
cp .env.example .env.local
npm install
npm run dev
```

Open http://localhost:3000. The backend defaults to `backend/data/careerpilot.db` and private files to `backend/private-storage`. `AUTO_CREATE_SCHEMA=true` is a local convenience; production should use Alembic and set it to `false`.

## Existing MVP data

The prior MVP used a shared SQLite profile and local `uploads/` and `generated/` folders. New accounts are isolated. The first Alembic migration renames old shared tables to `legacy_profile_unassigned`, `legacy_resume_sources_unassigned` and `legacy_applications_unassigned` rather than assigning those records to an arbitrary account or deleting them. Back up the SQLite database and file directories before migration. The migration preserves each old row and original file in place. After creating the account that owns the legacy workspace, an operator can explicitly import old records and copy available source/generated documents into that user’s private storage. For an original local SQLite database and a separate PostgreSQL target, set `LEGACY_DATABASE_URL=sqlite:////absolute/path/to/careerpilot.db`, `DATABASE_URL` to the target, `LEGACY_OWNER_EMAIL=owner@example.com`, and required S3 settings, then run `python -m app.import_legacy`. If legacy tables already exist in the target database, `LEGACY_DATABASE_URL` can be omitted. Run the importer from a machine that can read the original `uploads/` and `generated/` files; the command does not invent missing file contents. The command is idempotent per account/source row and records an audit event. Review ownership before running it; it does not guess which new account should receive shared MVP data. Migration downgrades are blocked to avoid destructive data loss; use a verified database backup for rollback.

## Environment variables

Backend:

| Variable | Required | Purpose |
|---|---:|---|
| `DATABASE_URL` | production | PostgreSQL URL, e.g. `postgresql://...`; normalized to psycopg. Local default is SQLite. |
| `SESSION_SECRET` | yes | Random signing secret, at least 32 characters. Never commit it. |
| `COOKIE_SECURE` | yes in production | `true` for HTTPS, `false` only for local HTTP. |
| `CORS_ORIGINS` | production | Comma-separated exact frontend origins, e.g. `https://your-app.vercel.app`. |
| `AUTO_CREATE_SCHEMA` | no | Defaults true for local convenience; set false in production. |
| `S3_BUCKET` | production | Private object bucket name. PostgreSQL deployments require it by default. |
| `STORAGE_REQUIRE_S3` | no | Defaults true with PostgreSQL; set false only for deliberate private local filesystem use. |
| `S3_REGION` | S3 optional | Bucket region. |
| `S3_ENDPOINT_URL` | S3 optional | S3-compatible endpoint (for example a private compatible object store). |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | S3 optional | Runtime credentials supplied through Render secret environment configuration or workload identity. Never place in frontend variables. |
| `LOCAL_STORAGE_DIR` | no | Local private storage root. |
| `DISCOVERY_INTERVAL_MINUTES` | worker optional | Public-board discovery cadence (default 360). |
| `SCHEDULER_TIMEZONE` | worker optional | Scheduler timezone (default UTC). |
| `TMPDIR` | no | Temporary upload parsing location. |

Frontend: `CAREERPILOT_API_URL` is a server-side Next.js rewrite destination set to the Render API URL. Browser requests remain same-origin with Vercel so secure session cookies work without third-party cookies. Do not use `NEXT_PUBLIC_` for the backend URL.

No external API keys, credentials, LinkedIn access or email-provider credentials are invented or bundled.

## Database and migrations

For local development and deployment, run migrations from `backend/`:

```sh
alembic upgrade head
alembic current
```

To create a future migration after model changes:

```sh
alembic revision --autogenerate -m "describe change"
alembic upgrade head
```

Do not run schema migration against production until a verified database backup exists. The initial migration preserves legacy shared rows in `legacy_*_unassigned` tables for owner-reviewed import.

## Render deployment

1. Create a Render PostgreSQL database and copy its **internal** connection URL into the backend service's `DATABASE_URL`.
2. Create a private object bucket and configure `S3_BUCKET`, `S3_REGION` and (if needed) `S3_ENDPOINT_URL`. Supply IAM/runtime credentials through Render's secret environment settings. Deny public access and configure encryption and lifecycle/backups at the provider.
3. Create the Render web service from `render.yaml`, or configure a Python web service rooted at `backend`, build command `pip install -r requirements.txt`, start command `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, and pre-deploy command `alembic upgrade head`.
4. Set `SESSION_SECRET` to a cryptographically random value, `COOKIE_SECURE=true`, `AUTO_CREATE_SCHEMA=false`, and `CORS_ORIGINS` to the exact deployed Vercel origin.
5. Add a Render background worker with start command `python -m app.worker` and the same database and discovery secrets. It never submits applications.
6. A separate durable Render PostgreSQL service should be created by the operator; `render.yaml` uses a `fromDatabase` reference and may require linking an existing database in the Render dashboard.

## Vercel deployment

Import the repository in Vercel and set the project Root Directory to `frontend`. Configure the server-side `CAREERPILOT_API_URL` with the Render API URL before build. `frontend/next.config.ts` proxies `/api/*` through the Vercel origin and `frontend/vercel.json` supplies framework/build defaults. Set Render `CORS_ORIGINS` to the final Vercel origin. Session cookies require HTTPS in production and credentials-enabled CORS.

## Connectors, scheduling and submission limits

Greenhouse, Lever and Ashby public boards need only a public board slug and make read-only board-feed calls. Follow provider terms, rate limits and acceptable-use guidance. Provider errors are reported without fabricating listings. LinkedIn access requires an approved LinkedIn integration with the exact product permissions and credentials; this repository has no unauthorized browser automation. Direct application submission is not wired because there is no universally permitted submission API. The app provides a reviewed manual handoff to the employer's official page.

The scheduled worker discovers configured boards. Email notices are not sent until a mail provider and verified sending domain are configured. User notification preferences and audit events are stored in the API.

## Tests and checks

```sh
cd backend
SESSION_SECRET="local-test-secret-with-more-than-32-characters" pytest -q
python -m compileall -q app alembic
cd ../frontend
npm run lint
npx tsc --noEmit
npm run build
```
