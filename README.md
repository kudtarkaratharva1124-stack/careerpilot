# CareerPilot

A responsive personal career-management web app MVP.

## Included
- Upload multiple PDF/DOCX resumes from the web frontend.
- Extract text locally on the backend and build a unified profile.
- Review/edit extracted skills, experience, education, projects and certifications.
- Paste a job description and calculate a transparent keyword/section match.
- Generate a tailored PDF resume using only information in the verified profile.
- Track applications and preserve the generated resume with each application.
- Responsive UI suitable for desktop and mobile browsers.

## Requirements
- Python 3.11+
- Node.js 20+
- npm

## Run locally

### Backend
```bash
cd backend
python -m venv .venv
# macOS/Linux:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### Frontend
In another terminal:
```bash
cd frontend
npm install
npm run dev
```
Open http://localhost:3000

The frontend expects the API at http://localhost:8000. Set `NEXT_PUBLIC_API_URL` if needed.

## Mobile access
For same-Wi-Fi testing, run the backend and frontend with host `0.0.0.0`, then open the Mac's LAN IP on your phone, e.g. `http://192.168.x.x:3000`. The phone and computer must be on the same network, and the backend CORS origin must allow the frontend address. For reliable access anywhere, deploy the frontend and backend to hosting with HTTPS and configure a persistent database/storage.

## Important production work before public deployment
This MVP stores data in SQLite and uploaded files on the backend disk. For multi-device or production use, move to managed PostgreSQL and private object storage, add authentication, rate limiting, backups, malware scanning, encryption/secrets management, and per-user data isolation. Do not expose this MVP publicly without those controls.

## Resume extraction and AI
The first version uses deterministic extraction and transparent keyword matching; it does not require an LLM API key. Extracted content is a draft: review and correct the master profile before generating applications. It never fabricates experience or claims.

## Current boundaries
- LinkedIn actions are not automated. The app can be extended with post drafting and networking assistance, while actual account actions should use permitted APIs/workflows and human approval.
- Gmail integration and recruiter-email classification are not yet connected.
- The application tracker records submissions but does not bypass job-site restrictions or auto-submit forms.
