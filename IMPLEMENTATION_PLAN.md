# CareerPilot upgrade plan (repository-specific)

## Audit
The repository currently has a single FastAPI app (`backend/app/main.py`), SQLAlchemy models for a globally shared `Profile`, `ResumeSource`, and `JobApplication`, and startup-time `Base.metadata.create_all`. SQLite is hard-coded in `backend/app/db.py`; resumes and generated PDFs live in backend-local directories. `resume.py` provides deterministic extraction, keyword scoring, and factual PDF generation. The Next.js frontend is a single responsive page in `frontend/src/app/page.tsx` that consumes those endpoints through `src/lib/api.ts`. No tests, migrations, auth, integrations, job model, workers, deployment manifests, or server-side secrets configuration are present.

## Implementation completed
1. Implemented configurable SQLite/PostgreSQL DB, Alembic migrations, account/session security (including persistent login throttling), ownership fields and owner-scoped APIs, private local/S3-compatible storage abstraction with integrity checks and same-origin Vercel proxy sessions. Preserve existing data through a documented one-time legacy migration; never auto-assign legacy data to a new account.
2. Implemented normalized jobs, connector interface and public Greenhouse/Lever/Ashby board connectors with deduplication, rate-limit handling, and explicit credential-gated LinkedIn adapter (no scraping).
3. Implemented deterministic match explanation with eligibility/missing skills and source resume selection; clearly label uncertainty and avoid fabricated claims.
4. Implemented tailored resume artifacts, cover letters and answer drafts using verified profile facts; private PDF download.
5. Implemented immutable approval snapshots bound to job/resume/answers, invalidation on edits, idempotency keys and explicit approved-only submission adapter/manual fallback.
6. Implemented preferences, notifications, reminders, audit records, and worker/scheduler entry points; expose real API-backed frontend flows and deployment instructions.

## Compatibility, validation and explicit limits
Existing profile/resume/application routes remain available but require authentication and owner scoping. Legacy MVP data is retained in unassigned tables and can be owner-imported with `app.import_legacy`. SQLite migration behavior and legacy row preservation were exercised; PostgreSQL deployment is configured but no live PostgreSQL service was available for this task.

Matching remains deterministic and explainable because no AI provider or credentials were supplied. Eligibility needs user review. LinkedIn OAuth/API access, outbound email, and any direct job-site submission require independently approved provider integrations and are not represented as active. Public board connectors and the manual approved handoff are active.
