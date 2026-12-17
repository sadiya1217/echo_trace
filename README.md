# EchoTrace

React + FastAPI feedback analysis demo with SQLite application records and optional Groq/Hindsight integrations.

## Current implementation and integration status

- Groq: real chat-completions adapter is wired; not live-tested because `GROQ_API_KEY` is absent. Without it, the UI/API clearly labels deterministic output as `offline_demo`.
- Hindsight: real recall/retain HTTP adapter is wired; not live-tested because credentials and bank ID are absent. SQLite persists accepted feedback and retries; memory status reports unavailable/pending.
- BAND Tom/Jerry: blocked. This environment cannot inspect the provisioned BAND account or agents, and no credentials are present. The app explicitly reports no exchange; no collaboration result is fabricated.
- Semantic grouping: Groq semantic comparison is used when live credentials are configured. Offline mode only groups exact matching issue titles and labels this `demo_title_heuristic`; it is not semantic matching.
- Recurrence, emerging-volume signal, release before/after counts, and explainable frequency-based priority are implemented as lightweight SQLite queries. Release comparison explicitly does not claim causation.
- Cross-agent verification is blocked with BAND configuration and is reported as such.
- Initial language targets: English, Hindi, Telugu, Tamil. Offline mode only detects script; this is not a language quality evaluation. Validate the configured Groq model in all four languages before claiming support.

## Run

Backend (Python 3.11+ recommended):

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn echotrace.main:app --reload
```

Frontend:

```powershell
cd frontend
npm install
npm run dev
```

Copy `.env.example` to a local `.env` or export variables in the backend shell. Never place provider secrets in frontend variables. The backend reads the process environment; load local values before starting it.

## Checks

```powershell
python -m unittest discover -s backend/tests -v
cd frontend
npm run build
```

Live integrations require provider credentials and must be tested separately from offline unit tests.
