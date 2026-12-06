# CareerPilot automation deployment

## Environment matrix

Use the same Neon database and integration encryption key for the Render API and GitHub Actions. Apply migrations with a direct Neon URL and a migration role. Use the direct endpoint for Actions because automation uses session-level PostgreSQL advisory locks.

| Variable | Render web | Vercel Production | Actions | Local format or production value |
|---|---|---|---|---|
| `DATABASE_URL` | Required | — | Secret | TLS-enabled `postgresql://USER:PASSWORD@HOST/DB?sslmode=require`; direct host for Actions. Temporary SQLite for local work. |
| `SESSION_SECRET` | Required | — | — | Existing random secret, at least 32 characters. |
| `COOKIE_SECURE` | `true` | — | — | `false` for local HTTP only. |
| `AUTO_CREATE_SCHEMA` | `false` | — | — | `false` with Alembic. |
| `CORS_ORIGINS` | Required | — | — | `https://careerpilot-wine-one.vercel.app`; no trailing slash. Local `http://localhost:3000`. |
| `CAREERPILOT_API_URL` | — | Required | — | `https://careerpilot-0yj3.onrender.com`; local `http://localhost:8000`. Set before building. |
| `STORAGE_REQUIRE_S3` | `true` | — | PostgreSQL default | `false` permits local-only storage for tests. |
| `S3_BUCKET` | Required | — | Variable | Private R2 bucket name. Required for PDF tasks. |
| `S3_REGION` | Required | — | Variable | `auto` for R2. |
| `S3_ENDPOINT_URL` | Required | — | Variable | `https://ACCOUNT_ID.r2.cloudflarestorage.com`. |
| `AWS_ACCESS_KEY_ID` | Required | — | Secret | R2 S3-compatible access key scoped to the private bucket. |
| `AWS_SECRET_ACCESS_KEY` | Required | — | Secret | R2 S3-compatible secret key. |
| `LINKEDIN_CLIENT_ID` | LinkedIn | — | Secret | LinkedIn app client ID. |
| `LINKEDIN_CLIENT_SECRET` | LinkedIn | — | Secret | LinkedIn app client secret. |
| `LINKEDIN_REDIRECT_URI` | LinkedIn | — | Variable | `https://careerpilot-0yj3.onrender.com/api/integrations/linkedin/callback`. |
| `GOOGLE_CLIENT_ID` | Gmail | — | Secret | Google Web OAuth client ID ending in `.apps.googleusercontent.com`. |
| `GOOGLE_CLIENT_SECRET` | Gmail | — | Secret | Google Web OAuth client secret. |
| `GOOGLE_REDIRECT_URI` | Gmail | — | Variable | `https://careerpilot-0yj3.onrender.com/api/integrations/google/callback`. |
| `INTEGRATION_ENCRYPTION_KEY` | OAuth integrations | — | Secret | Identical Fernet URL-safe base64 encoding of 32 random bytes. Generate once and back up securely. |
| `LLM_PROVIDER` | Optional | — | Variable | `openai`, `gemini`, or `compatible`. |
| `LLM_API_KEY` | Conditional | — | Secret | API key for the indicated provider. Optional for a local loopback compatible server. |
| `LLM_MODEL` | Optional | — | Variable | Current Chat Completions model ID supported by your provider and account. Use a model supporting JSON mode and `max_tokens`. |
| `LLM_BASE_URL` | Compatible only | — | Variable | Trusted HTTPS API base ending in `/v1` or provider equivalent. For local development, `http://127.0.0.1:PORT/v1` is supported. |
| `DISCOVERY_INTERVAL_MINUTES` | APScheduler only | — | Variable | `30`; account settings can override legacy public discovery cadence. |
| `SCHEDULER_TIMEZONE` | APScheduler only | — | — | Optional APScheduler timezone. Account schedules use an editable IANA timezone, default `Asia/Kolkata`. |
| `AUTOMATION_OPERATOR_USER_ID` | Optional | — | — | Numeric ID of the independently verified operator account. Enables the authenticated global pause control. |
| `AUTOMATION_PAUSED` | Optional | — | Variable | `true` pauses all worker automation. Configure both runtimes. |
| `LOCAL_STORAGE_DIR` | — | — | — | Absolute temporary private storage directory for local development. |

Add the Actions entries in **Settings → Secrets and variables → Actions**. Render secrets are separate from Actions. Keep values out of source control and out of every `NEXT_PUBLIC_*` variable. The documented environment examples use shell syntax and are not loaded by Python automatically.

Generate a key after installing dependencies in the backend venv:

```sh
python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Independent OAuth and AI credentials can be left unset. An absent encryption key disables both OAuth providers. An absent R2 configuration prevents scheduled PDF preparation on PostgreSQL. Never replace the integration key without a migration or a plan for affected users to reconnect.

## LinkedIn Developer Portal

1. Create or select your app in **My Apps** and complete the app and organization verification requested by LinkedIn.
2. Under **Products**, request **Sign In with LinkedIn using OpenID Connect** for `openid profile`. Request **Share on LinkedIn** separately for `w_member_social`.
3. In **Auth → Authorized redirect URLs**, add `https://careerpilot-0yj3.onrender.com/api/integrations/linkedin/callback`. Copy the client ID and secret to Render and Actions.
4. In CareerPilot **Integrations**, connect LinkedIn. Enable the publishing permission checkbox only after the product is granted. In **Automation**, turn on LinkedIn scheduling and optionally opt in to policy-bound automatic publication.
5. Verify account identity and permission status. A publishing response requires a returned post URN. Ambiguous writes are left for feed verification. Programmatic LinkedIn refresh is available only to eligible apps when a refresh token is issued. Otherwise reconnect when the access token expires. Disconnect removes CareerPilot's token. Remove the LinkedIn grant in the member's LinkedIn account settings if platform-side revocation is needed.

[LinkedIn OIDC](https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2) · [LinkedIn authorization code flow](https://learn.microsoft.com/en-us/linkedin/shared/authentication/authorization-code-flow) · [Share on LinkedIn](https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/share-on-linkedin)

## Google Cloud Console

1. Create or select a Google Cloud project and enable **Gmail API** under **APIs & Services → Library**.
2. In **Google Auth Platform → Branding**, configure the app name, support email and operator contact. Supply the required verified domain, privacy policy and homepage for public verification.
3. In **Audience**, choose **Internal** only for an eligible Workspace organization or **External** for general Google accounts. While testing, add authorized accounts under **Test users**.
4. In **Data Access**, add identity scopes `openid email profile` and restricted `https://www.googleapis.com/auth/gmail.readonly`. Add sensitive `https://www.googleapis.com/auth/gmail.send` only if enabling optional, separately consented summaries.
5. In **Clients → Create client**, choose **Web application** and register `https://careerpilot-0yj3.onrender.com/api/integrations/google/callback` as an authorized redirect URI. Supply the resulting client ID and secret to both runtimes.
6. Connect Gmail from **Integrations**. Request the send grant separately only for outgoing summaries; then turn on summaries in **Automation**. The Gmail sync uses an initial bounded lookback and Gmail history thereafter. Readonly access is restricted and server-side storage or transmission of restricted-scope data can require verification and an independent security assessment. External testing-mode refresh tokens typically expire after seven days for these scopes.

[Google web server OAuth](https://developers.google.com/identity/protocols/oauth2/web-server) · [Token expiration](https://developers.google.com/identity/protocols/oauth2#expiration) · [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes) · [Gmail synchronization](https://developers.google.com/workspace/gmail/api/guides/sync)

## AI and automation behavior

Configure one provider and a current model supporting JSON-mode Chat Completions. CareerPilot validates outputs locally, bounds attempts, and caches successful structured advice. External AI processing is opt-in per account. A public job description and relevant skill labels may be sent for matching advice. Private Gmail text, uploaded documents and contact information are excluded. LinkedIn drafting uses vetted technical templates and optional AI style selection. Unavailable AI falls back to deterministic results.

[OpenAI structured output guidance](https://platform.openai.com/docs/guides/structured-outputs) · [Gemini OpenAI compatibility](https://ai.google.dev/gemini-api/docs/openai)

Before enabling automatic preparation, review and save the profile again after importing resumes. A changed profile pauses scheduled preparation until saved and reviewed. Application preparation saves drafts. Review the application details, legal/eligibility declarations, resume and cover letter before using the employer site. Mark **Applied** or **Submitted** only after external confirmation. Public ATS discovery, LinkedIn job alerts, and the LinkedIn member publishing grant do not confer submission, LinkedIn messaging or recruiter outreach permissions. Gmail status suggestions require explicit user confirmation.

## Release checklist

1. Verify the branch diff and run the checks below with synthetic data. Verify provider review status and settings separately from production smoke tests.
2. Back up Neon and confirm the migration target. From `backend/`, set the direct development or production URL in the operator shell and run `python -m alembic current`, `python -m alembic upgrade head`, and `python -m alembic current`. The expected head is `0007_automation`.
3. Configure Render and Vercel using the matrix. Deploy the Render web service with `uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-access-log` to keep authorization query strings out of Uvicorn access logs. Review hosting logs and telemetry for callback-query redaction. Deploy Vercel with the server-side rewrite value.
4. Set Actions secrets and variables before enabling the workflow. Keep the old background worker stopped. A repository default-branch release can trigger the schedule, so provision the database migration and use `AUTOMATION_PAUSED=true` during rollout if needed.
5. Sign in and open Integrations and Automation. Check database connectivity, R2 configuration, available providers, and the per-account execution history. This check reports configuration without making provider writes or probing storage objects.
6. Use a provider-approved test account. Connect each provider, verify granted scopes, reconnect, and disconnect. For Google, inspect a bounded synchronization and confirm a classification against a known application. Review any LinkedIn test post before using the approved publishing feature, and use a test-purpose account and content when appropriate.
7. Remove the rollout pause and dispatch the workflow manually. Check for successful execution, visibility of imported jobs only to the owning account, correct in-app notices, and safe handoff to the employer.

## Local and Git commands

```sh
cd backend
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
test_db_dir=$(mktemp -d)
export DATABASE_URL="sqlite:///$test_db_dir/careerpilot.db"
export STORAGE_REQUIRE_S3=false
python -m alembic upgrade head
python -m pytest -q
python -m app.worker --once
cd ../frontend
npm ci
npm run lint
npx tsc --noEmit
npm run build
cd ..
git diff --check
```

After reviewing local edits on `feature/complete-career-automation`:

```sh
git add .github/workflows/job-discovery.yml README.md DEPLOYMENT.md render.yaml backend frontend
git diff --cached --check
git commit -m "Add CareerPilot account automation and integrations"
git push -u origin feature/complete-career-automation
```

A 30-day month has 1,440 scheduled ticks. Budget about 1,440 hosted-runner minutes if every run bills for one minute, or 2,880 at two minutes per run. Manual retries and slower cycles add usage. Check the repository plan and budget before enabling it. External AI defaults to off. The default cap upon opt-in is five requests per account per local day, or at most 150 during a 30-day month before cache savings. Actual charges depend on provider, selected model, token use and current plan. Existing Render, Neon and R2 usage remains subject to their service quotas. [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions)

### LinkedIn connection diagnostics

Keep `AUTOMATION_PAUSED=true` in Render and GitHub Actions during the connection smoke test. Confirm the Render Start Command includes `--no-access-log` so callback query strings are excluded. The API also suppresses Uvicorn access entries for integration callbacks if access logging is enabled. Check that any hosting proxy or telemetry excludes callback query strings too.

1. Verify the existing LinkedIn client ID and secret belong to the same app. Under **Auth → Authorized redirect URLs**, verify `https://careerpilot-0yj3.onrender.com/api/integrations/linkedin/callback` exactly. Begin a fresh connection after deployment with the publishing permission checkbox cleared. Test that permission separately once account linking works and Share on LinkedIn is available.
2. If connection fails, copy only the diagnostic reference displayed by CareerPilot. In **Render → careerpilot API web service → Logs**, filter for `oauth_callback` and that reference. Share only the `provider`, `reference`, `stage`, `outcome`, `category`, and `upstream_status` fields. Avoid copying the callback URL or raw hosting request entries.
3. A successful connection reaches `stage=persistence outcome=ok` followed by `stage=redirect outcome=connected`. An exchange failure with `invalid_client` points to the client credentials. `invalid_grant` can indicate an expired or reused code or a redirect URI mismatch. `jwks`, `id_token`, `userinfo` and `persistence` failures identify the subsequent checks independently. A callback without parameters should still return HTTP 400.
4. For scripts or callbacks issued before the hotfix, restart the OAuth connection from Integrations so it uses the current flow. A test connection requires no publishing or scheduler run.
