# Repository Guidelines

## Project Structure & Module Organization

Build EchoTrace as a modular React frontend and Python FastAPI backend. Keep frontend code under `frontend/`, backend modules under `backend/`, and automated checks under `tests/` (or alongside modules where the framework expects them). Keep feedback analysis, memory, agent collaboration, semantic grouping, and API concerns in separable modules. Store initial structured application data in SQLite. Keep root-level project configuration and documentation organized and concise.

## Feature Priorities

Implement features in the exact tiers below. Do not start P1 or P2 work until the P0 foundation works. Do not add, remove, rename, or merge features without explicit direction.

### P0 – Core Requirements (Must Implement)

1. **Groq Feedback Analysis** — Analyze incoming customer feedback using Groq; extract sentiment, topics, keywords, and important issues; generate structured feedback insights.
2. **Hindsight Persistent Memory** — Use Hindsight as the central long-term memory system; retain meaningful feedback context across sessions; store and recall relevant historical information; make memory usage demonstrable.
3. **BAND Agent Collaboration** — Integrate the BAND Tom and Jerry agent pair into the development/application workflow as appropriate; define clear responsibilities; support collaboration and exchange of analysis results. Keep development-time collaboration distinct from a deployed runtime feature.
4. **Semantic Issue Grouping** — Group feedback by meaning rather than exact wording; identify semantically similar complaints; provide explanations and supporting feedback examples.
5. **Recurring Issue Detection** — Identify complaints recurring over time; track frequency and historical patterns; distinguish recurring issues from isolated complaints.
6. **Historical Memory Retrieval** — Retrieve relevant previous feedback when new feedback arrives; connect current complaints with historical context using Hindsight; explain which memories influenced the current analysis.
7. **Multilingual Support** — Accept supported Indian and international languages; analyze across languages; preserve original feedback; support multilingual responses and insights; avoid meaning loss during translation or normalization; allow more languages to be added later.

### P1 – Advanced Intelligence

8. **Emerging Issue Detection** — Identify newly appearing complaint patterns and sudden increases in specific issues.
9. **Release Impact Analysis** — Compare feedback before and after a software release or business change; identify positive and negative changes; do not claim causation without sufficient evidence.
10. **Cross-Agent Verification** — Let agents independently examine important findings, compare conclusions and disagreements, and present verified and uncertain findings separately.
11. **Issue Prioritization** — Rank issues using recurrence, severity, frequency, and potential customer impact; explain the ranking.

### P2 – Advanced Capabilities

12. **Root Cause Hypotheses** — Suggest possible causes connecting complaints, provide evidence and confidence, and never state hypotheses as confirmed facts.
13. **Advanced Predictive Analytics** — Explore future issue trends from historical feedback and clearly communicate uncertainty and limitations.

## Architecture & Development Rules

Use React, Python FastAPI, Groq, Hindsight, BAND Tom and Jerry, and SQLite for initial structured application storage. Keep API keys in environment variables and provide `.env.example` with placeholders only. Preserve original feedback and keep integrations behind modular, testable boundaries. Build incrementally and test each module. Describe an integration as complete only after it has been exercised and verified; distinguish mocked checks from live integration tests.

## Build, Test, and Development Commands

Document the actual install, run, test, formatting, and lint commands in the relevant frontend/backend manifests and here when those are established. Keep commands reproducible from the repository root. No commands are configured yet; do not invent or claim commands have run.

## Coding Style & Testing Guidelines

Use the configured formatter and lint rules. Prefer `PascalCase` for types where customary, `camelCase` for JavaScript/TypeScript variables and functions, and `snake_case` for Python modules and functions. Name files for their primary module or feature. Put tests under `tests/` or the framework's conventional location; use behavior-focused names, cover normal paths, edge cases, and regressions, and test each module before building on it. Avoid unrelated formatting changes.

## Commit & Pull Request Guidelines

No Git history is available to establish a repository convention. Use short, imperative commit subjects (for example, `Add feedback analyzer`) and keep commits focused. Pull requests should explain the change and motivation, link related issues when applicable, list validation performed, and include screenshots for user-visible changes. State whether external integrations were tested live or with mocks.

## Security & Configuration

Never commit credentials, tokens, or local environment files. Keep secrets out of logs and feedback examples. Document required environment variables and use `.env.example` placeholder values only.
