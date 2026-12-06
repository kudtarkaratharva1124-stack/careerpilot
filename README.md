# CareerPilot

CareerPilot is a private career workspace built with Next.js, FastAPI and SQLAlchemy. This repository upgrade adds account-scoped profiles and documents, public ATS job discovery, explainable profile matching, tailored application materials, explicit approval before application handoff, and deployment support for Vercel and Render.

## Implemented product flows

- Email/password registration and login with revocable signed, HttpOnly sessions, scrypt password hashing, per-email persistent login throttling, and strict mutation-origin checks.
- Account-scoped profiles, uploaded resumes, generated PDFs, applications, preferences, approvals and audit records.
- SQLite for local development and PostgreSQL through `DATABASE_URL` for production; Alembic migrations.
- Local private storage for development and private S3-compatible storage when configured.
- Public Greenhouse, Lever and Ashby job board connectors with normalized listings and source-key deduplication.
- LinkedIn account linking and member publishing use official OAuth and provider APIs. Gmail access is separately authorized and defaults to read-only.
- Explainable deterministic matching, missing catalogue skills, and an explicit manual eligibility review prompt. Scores are not hiring probabilities.
- Job-specific PDF resumes built from the reviewed profile, factual cover-letter draft, and user-editable answer storage.
- Approval snapshots bound to job URL/description, resume filename and SHA-256-verified PDF bytes, cover letter, and answers. Resume bytes are rechecked at download, approval, and handoff. Edits invalidate pending approvals and submission validates the exact current snapshot.
- Submission is a manual handoff only. Idempotency keys and one handoff per application prevent accidental duplicate records. No employer website form is submitted by CareerPilot.
- Scheduled public discovery, Gmail ingestion, draft preparation, LinkedIn publishing and networking reminders with independent account settings.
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
| `DISCOVERY_INTERVAL_MINUTES` | worker optional | Minimum minutes between discovery cycles (default and minimum 30). |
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

1. Configure the existing Render free web service with root directory `backend`, build command `pip install -r requirements.txt` and start command `uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-access-log`.
2. Set the Render web service's `DATABASE_URL` to its Neon PostgreSQL connection URL. Set `SESSION_SECRET` to a cryptographically random value, `COOKIE_SECURE=true`, `AUTO_CREATE_SCHEMA=false` and `CORS_ORIGINS` to the exact Vercel origin.
3. Configure the Render web service with the private Cloudflare R2 bucket and its existing `S3_BUCKET`, `S3_REGION`, `S3_ENDPOINT_URL`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` values.
4. Apply the Alembic migrations from an operator machine as described below. Use the existing Render web service with Neon and R2. The blueprint defines a free web service and leaves the external services configurable.

## GitHub Actions job discovery

The workflow runs every 30 minutes at `:07` and `:37` UTC. It can also be started from **Actions → Job discovery → Run workflow**. Accounts can change their discovery cadence independently of Gmail and LinkedIn tasks. Automation is configured in the workspace and starts with explicit opt-in for external AI, application preparation, outgoing email and LinkedIn publishing.

See the [production configuration and readiness checklist](DEPLOYMENT.md) for the complete environment matrix, provider setup, callback URLs, testing, rollout and spending estimates.

### Local scheduler smoke test

```sh
cd backend
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
test_db_dir=$(mktemp -d)
export DATABASE_URL="sqlite:///$test_db_dir/careerpilot.db"
export DISCOVERY_INTERVAL_MINUTES=30
python -m alembic upgrade head
python -m app.worker --once
python -m app.worker --once
python -m pytest -q
```

The first invocation completes the public discovery check. The immediate second invocation reports an interval skip for legacy accounts. Run `python -m app.worker` to use optional APScheduler mode, which checks all tasks every half hour.

## Vercel deployment

Import the repository in Vercel and set the project Root Directory to `frontend`. Configure the server-side `CAREERPILOT_API_URL` with the Render API URL before build. `frontend/next.config.ts` proxies `/api/*` through the Vercel origin and `frontend/vercel.json` supplies framework/build defaults. Set Render `CORS_ORIGINS` to the final Vercel origin. Session cookies require HTTPS in production and credentials-enabled CORS.

For the current production deployment, use these exact values.

| Service | Variable | Value |
|---|---|---|
| Render web service | `CORS_ORIGINS` | `https://careerpilot-wine-one.vercel.app` |
| Render web service | `COOKIE_SECURE` | `true` |
| Vercel Production | `CAREERPILOT_API_URL` | `https://careerpilot-0yj3.onrender.com` |

Set `CORS_ORIGINS` to the browser origin including the scheme, with no path or trailing slash. If another frontend origin is approved, add its exact value as a separate comma-delimited entry. Redeploy Render after saving its environment. Rebuild and redeploy Vercel if its API URL changes. Keep the existing Render `SESSION_SECRET` and Neon `DATABASE_URL` settings.

To verify the production configuration without creating an account, send an empty registration body through the Vercel rewrite.

```sh
curl -i https://careerpilot-wine-one.vercel.app/api/auth/register \
  -H 'Origin: https://careerpilot-wine-one.vercel.app' \
  -H 'Content-Type: application/json' \
  --data '{}'
```

Expect HTTP 422 for the missing registration fields. HTTP 403 with `Origin not allowed` means the FastAPI origin guard rejected the request before registration. Repeat the request against the Render URL with the same `Origin` header to check the backend allowlist directly.

## Connectors, scheduling and submission limits

Greenhouse, Lever and Ashby public boards need only a public board slug and make read-only board-feed calls. Follow provider terms, rate limits and acceptable-use guidance. Provider errors are reported without fabricating listings. LinkedIn access requires an approved LinkedIn integration with the exact product permissions and credentials; this repository has no unauthorized browser automation. Direct application submission is not wired because there is no universally permitted submission API. The app provides a reviewed manual handoff to the employer's official page.

The worker discovers configured boards and creates in-app notifications. Gmail summaries require the separate send grant and the account summary setting. Recruiter email is never used as authorization to submit an application, contact a recruiter, or transmit a document.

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

## Resume workspace

Open **Tailored Resumes** to review evidence from the resumes on your account, add project or work details, review skills and compose a draft for a job. Existing PDF and DOCX uploads are parsed independently, including uploads made before this upgrade. Where the documents disagree, choose the verified value in **Knowledge base**. Scheduled preparation waits for factual conflicts to be resolved and for the existing master-profile review.

The workspace separates explicit skills, directly supported skills, inferred skills that require approval, and missing job requirements. Matching estimates coverage of identified required skills and reports preferred skills separately. A match is an estimate, not an ATS guarantee. Links to repositories are saved as references. You can load a text README or paste supporting documentation; the application does not fetch or execute repository code.

The professional A4 template balances legibility and page count. A one-page preference tries a compact layout; longer resumes can flow onto additional pages without dropping entries. You can edit a draft, regenerate one section, rearrange sections, preview the private PDF and download it. Changes to a draft do not rewrite existing generated artifacts or alter the resume attached to an application.

No new environment variables, paid services, or database migration are needed. The workspace uses the existing account-scoped automation records at Alembic head `0007_automation` and the existing private artifact store. External composition requires both the account's **external AI** setting in Automation and the **selected evidence** opt-in in Resume preferences. It uses the configured provider, model, cache, and daily request budget. CareerPilot sends job text and bounded, privacy-filtered snippets of candidate-attested evidence. Repository files and raw uploaded resumes stay out of the provider request. Deterministic composition remains available without a provider.

To test locally, start the usual FastAPI and Next.js development servers with a disposable SQLite database, upload synthetic resumes, then review evidence, compose a draft and download its PDF. Run the backend suite with `python -m pytest -q` from `backend/` and the existing frontend lint, type-check, and build commands. Keep production automation paused during rollout and verify the resume flow using a designated test account before considering any change to the pause.
