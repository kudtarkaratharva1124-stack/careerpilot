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
| `DISCOVERY_INTERVAL_MINUTES` | worker optional | Minimum minutes between discovery cycles (default 360, minimum 30). |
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

1. Configure the existing Render free web service with root directory `backend`, build command `pip install -r requirements.txt` and start command `uvicorn app.main:app --host 0.0.0.0 --port $PORT`.
2. Set the Render web service's `DATABASE_URL` to its Neon PostgreSQL connection URL. Set `SESSION_SECRET` to a cryptographically random value, `COOKIE_SECURE=true`, `AUTO_CREATE_SCHEMA=false` and `CORS_ORIGINS` to the exact Vercel origin.
3. Configure the Render web service with the private Cloudflare R2 bucket and its existing `S3_BUCKET`, `S3_REGION`, `S3_ENDPOINT_URL`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` values.
4. Apply the Alembic migrations from an operator machine as described below. Use the Render dashboard to manage the existing web service. The legacy `render.yaml` blueprint provisions a separate worker and Render database if applied.

## GitHub Actions job discovery

The workflow checks every 30 minutes at `:07` and `:37` UTC. Both worker modes share the discovery interval stored in the database. The default is 360 minutes, with a minimum of 30 minutes. Each due cycle uses the saved board, match threshold, in-app notification and reminder preferences for active accounts. Application follow-up reminders remain due after seven days. Manual dispatch uses the same interval check.

### Configure and deploy

1. Prepare a checkout that combines the scheduler files and the code from `feature/full-careerpilot-automation`. The scheduler needs the existing connectors, matching code, dependencies and migrations through `0005_login_throttle`. See the branch integration commands below.
2. From the combined checkout, set `DATABASE_URL` in your operator terminal to the **direct** Neon PostgreSQL connection URL for the same database and branch used by the Render API. Keep the TLS parameters from the Neon connection string, including `sslmode=require`. With a verified backup, apply the migration before enabling the scheduled workflow.

   ```sh
   cd backend
   python3.11 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   python -m alembic upgrade head
   python -m alembic current
   ```

   The expected revision is `0006_scheduler_state (head)`. Use the existing migration role for this step. The workflow role needs ordinary table and sequence privileges for discovery, notifications, reminders and scheduler state. Ensure it can read accounts, profiles, preferences and applications.
3. In GitHub, open **Settings → Secrets and variables → Actions → Secrets → New repository secret**. Create **`DATABASE_URL`** with the TLS-enabled Neon connection URL for the scheduler role. This is the only workflow secret. Session signing, R2 and mail credentials are managed separately from the workflow.
4. To change the default cadence, create the repository variable **`DISCOVERY_INTERVAL_MINUTES`** in the **Variables** tab. Use `30` for a due check on each half-hour tick. If an existing worker uses a custom value, carry it over here.
5. Stop the old Render background worker if one is running. Leave the Render API running as a web service. Land the combined changes on GitHub's default branch. Open **Actions → Job discovery → Run workflow**, select the default branch and run it. Look for `Finished scheduled work` or a skip message if a cycle is already running or the interval has yet to elapse. Confirm that an account with enabled discovery and a qualifying public board receives an in-app notification.
6. Scheduled checks start once the workflow is on the default branch and enabled. GitHub-hosted runner quotas apply to private repositories. Check the account's Actions usage and spending settings before enabling the recurring workflow. [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions)

GitHub can delay or drop scheduled runs during high load and can disable schedules in inactive public repositories. A delayed tick can push the next due run to a later tick. The workflow times out after 25 minutes. A timed-out or failed database transaction rolls back, leaving the cycle eligible to retry at the next tick. Provider request failures are logged by connector and retried at the next due cycle while other configured boards continue. [GitHub workflow schedule behavior](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

### Manual testing

Run these commands from the combined checkout to use a fresh SQLite database.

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

The first one-shot command completes a cycle with no accounts. The immediate second invocation logs an interval skip and exits successfully. To test continuously running APScheduler mode against the same test database, run `python -m app.worker` and stop it with Ctrl+C. `SCHEDULER_TIMEZONE` defaults to UTC and applies only to APScheduler.

### Integrate the branches

The scheduler branch was created from the earlier MVP. In that checkout, stage and commit only these scheduler changes.

```sh
git add README.md .github/workflows/job-discovery.yml backend/app/worker.py \
  backend/alembic/versions/0006_scheduler_state.py backend/tests/test_worker_once.py
git commit -m "Run scheduled job discovery with GitHub Actions"
git merge --no-ff feature/full-careerpilot-automation
```

If the merge reports conflicts in `README.md` and `backend/app/worker.py`, keep the scheduler branch versions of those files, which include the automation branch versions as their starting point.

```sh
git checkout --ours -- README.md backend/app/worker.py
git add README.md backend/app/worker.py
git status
git commit
```

Review the merge before committing and resolve any other conflicts individually. Run the backend checks above. When ready, push with `git push -u origin feature/free-job-scheduler`, open a pull request into the default branch, and complete the deployment steps above.

## Vercel deployment

Import the repository in Vercel and set the project Root Directory to `frontend`. Configure the server-side `CAREERPILOT_API_URL` with the Render API URL before build. `frontend/next.config.ts` proxies `/api/*` through the Vercel origin and `frontend/vercel.json` supplies framework/build defaults. Set Render `CORS_ORIGINS` to the final Vercel origin. Session cookies require HTTPS in production and credentials-enabled CORS.

## Connectors, scheduling and submission limits

Greenhouse, Lever and Ashby public boards need only a public board slug and make read-only board-feed calls. Follow provider terms, rate limits and acceptable-use guidance. Provider errors are reported without fabricating listings. LinkedIn access requires an approved LinkedIn integration with the exact product permissions and credentials; this repository has no unauthorized browser automation. Direct application submission is not wired because there is no universally permitted submission API. The app provides a reviewed manual handoff to the employer's official page.

The scheduled worker discovers configured boards and creates in-app notifications. Email delivery requires a separate integration. User notification preferences and audit events are stored in the API.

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
