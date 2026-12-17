# EchoTrace

EchoTrace helps teams understand customer feedback in context. It preserves each submitted message, analyzes it with Groq when configured, connects related history through Hindsight, and tracks issue patterns in SQLite. The React dashboard presents multilingual analysis, real memory references, recurrence, emerging signals, release comparisons, and integration status.

## Features

- Groq analysis for sentiment, topics, issue severity, canonical English issue summaries, and historical classifications.
- Hindsight recall and retention with independent retry states. An answer is marked as memory influenced only when Groq cites a valid ID from the actual recalled references.
- English, Hindi, Telugu, and Tamil response-language options. The original feedback is stored unchanged in SQLite; detected language and response language are separate fields. Groq canonicalization is used when configured.
- Semantic issue grouping by each detected problem, including multiple groups from one feedback submission. SQLite tracks feedback reports; the application has no unique-customer identifier.
- Recurring issue counts, severity-aware transparent priority scores, emerging issue comparisons, and release before/after sentiment summaries.
- A BAND verification status panel. Runtime collaboration is reported as blocked until real Tom and Jerry identities and agent processes are configured; EchoTrace does not simulate agent outputs.

## Architecture and data flow

```text
React dashboard
    -> FastAPI
        -> SQLite: original feedback, analysis, issue groups, releases, retry queue
        -> Groq: language identification, canonicalization, feedback analysis
        -> Hindsight: recall using canonical context, retain original and canonical context
```

SQLite is the authoritative application database. Hindsight is the persistent cross-session memory provider, not a replacement for application records. Feedback submission writes `original_text` before provider processing. Provider failures leave the submitted text available and queue retryable work. Recall and retention have independent states; a recall retry does not repeat a completed retention. Hindsight retention uses the feedback ID as its document ID to identify the source record.

Groq receives the original feedback, canonical issue context, and validated Hindsight IDs and text when returned. The API filters model citations against the recalled IDs before returning references or marking memory as used. Successful recall with no results is distinct from pending, unavailable, and failed recall.

## Windows setup

Use Python 3.11 or later and Node.js 20 or later. From PowerShell:

```powershell
Copy-Item .env.example .env
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn echotrace.main:app --reload
```

In a second PowerShell window:

```powershell
cd frontend
npm ci
npm run dev
```

Open `http://localhost:5173`. For offline demonstration, leave provider credentials blank. The UI labels offline analysis and reports Hindsight as unavailable. For provider-backed operation, set credentials in the root `.env` before starting the backend; never put provider keys in frontend variables. `.env` is ignored by Git.

## Environment variables

`.env.example` contains placeholders only:

| Variable | Purpose |
| --- | --- |
| `GROQ_API_KEY` | Backend-only Groq API key |
| `GROQ_MODEL` | Groq model name; defaults to `openai/gpt-oss-20b` |
| `HINDSIGHT_BASE_URL` | Hindsight service URL |
| `HINDSIGHT_API_KEY` | Backend-only Hindsight API key |
| `HINDSIGHT_BANK_ID` | Hindsight bank for recall and retention |
| `BAND_API_KEY` | Reserved for a configured BAND integration; no current EchoTrace flow uses it yet |
| `ECHOTRACE_DB` | SQLite file path; defaults to `data/echotrace.sqlite3` |

## API endpoints

- `GET /api/health` — API and integration configuration status.
- `POST /api/feedback` — submit `{ "text": "...", "response_language": "en|hi|te|ta" }`.
- `GET /api/feedback/{id}` — fetch analysis, memory status, actual references, and issue groups.
- `POST /api/feedback/{id}/retry` — retry pending work.
- `GET /api/issues` — issue groups, report frequency, supporting feedback, severity, recurrence, and priority factors.
- `GET /api/issues/emerging` — recent versus baseline issue report counts and emerging classifications.
- `POST /api/releases` — record `{ "name": "...", "effective_at": "ISO-8601", "description": "..." }`.
- `GET /api/releases` — list saved release markers.
- `GET /api/releases/{id}/impact` — observational before/after sentiment counts.
- `GET /api/agents/status` and `GET /api/agents/verification` — honest BAND setup and verification status.

## Demonstrate multilingual Hindsight memory

1. Configure Groq and Hindsight in the backend environment, including the target Hindsight bank, then restart FastAPI.
2. Submit a concrete English complaint such as “I was charged for the order, but no confirmation arrived.” Select English response language.
3. Wait for its memory retention status to succeed. The stored Hindsight content includes the exact original text, source language, and canonical English issue summary.
4. Submit a Hindi, Telugu, or Tamil complaint describing the same problem. Select its desired response language.
5. In the result, inspect recall status, “Supplied to Groq”, “Historical memory used”, the actual Hindsight memory ID and text, and the model’s explanation/classification. A returned reference alone does not mean it influenced analysis; Groq must cite the ID.
6. Repeat in the reverse language direction if you want to demonstrate retrieval both ways. These are feedback submissions and become real stored demo records; they are not evidence of unique customers.

Without configured and reachable live providers, the dashboard clearly shows offline/unavailable states. It does not manufacture memory evidence.

## Emerging issues, release impact, and priority

Emerging signals compare the latest 7 days against the preceding 21 days, normalized to a 7-day expected baseline. A signal requires enough baseline history and at least three recent feedback reports. Newly appearing issues have no prior-period reports; increasing issues must exceed both the expected baseline by at least two reports and a 1.5x growth ratio. Counts refer to feedback reports, not customers. These are observational volume signals, not causal claims.

Release impact compares sentiment counts for feedback before and after an effective timestamp. It does not establish that a release caused a change. Priority uses a visible score: twice the total feedback report count, plus the severity weight (low 1, medium 2, high 3), plus one point when at least two reports are linked, plus recent reports above the baseline expected count when enough history is available. It is a simple triage aid, not measured business impact.

## BAND Tom and Jerry status

The application currently has no BAND room, agent IDs, runtime processes, SDK integration, or agent response persistence configured. The dashboard reports cross-agent verification as blocked. The remaining manual setup is to onboard two real agents in the BAND account, connect their runtimes with separate identities and responsibilities (for example, independent analysis and verification), then implement the authenticated room messaging and persist/display real outputs. Follow BAND’s [account setup](https://docs.band.ai/getting-started/setup), [integration path guide](https://docs.band.ai/connect/choose-integration-path), and [authentication guidance](https://docs.band.ai/security/authentication). Supplying a single `BAND_API_KEY` alone does not establish a working collaboration flow.

## Checks

```powershell
python -m unittest discover -s backend/tests -v
cd frontend
npm run build
```

Groq, Hindsight, and BAND require separate live integration verification. A configured variable only shows that a value exists; it does not prove provider authentication or a successful call.

## Current limitations

- Groq language quality and cross-language retrieval depend on the configured model and live provider behavior; transliteration and code-switching quality is not established.
- Offline language detection is conservative and may return unknown for ambiguous text.
- Semantic grouping quality depends on Groq. Offline grouping is an exact-title heuristic, not semantic matching.
- Emerging detection requires a complete 21-day baseline and uses feedback-report counts; no unique customer IDs or customer impact measurements exist.
- Release comparisons use stored sentiment labels and are descriptive only.
- BAND runtime collaboration and cross-agent verification are blocked pending actual agent onboarding and integration.
