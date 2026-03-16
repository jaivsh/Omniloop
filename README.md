# OmniLoop

**OmniLoop is an AI interviewer you can actually interview with.**  
Not a text box. A live, real-time conversation — voice, vision, code, and system design — with receipts.

Built for the **Gemini Live Agent Challenge**: [`geminiliveagentchallenge.devpost.com`](https://geminiliveagentchallenge.devpost.com/?_gl=1*17fgcy3*_gcl_au*MTA5MTk0MDcxNS4xNzY3MTU0MjUx*_ga*MTQ3NzkxNTYyNi4xNzU4OTYxMDI5*_ga_0YHJK3Y10M*czE3NzM2MTk4MDAkbzM2JGcwJHQxNzczNjE5ODAwJGo2MCRsMCRoMA..)

## The experience

- **Talk like it’s a real interview**: bi‑directional audio with interruptions (no push‑to‑talk vibe).
- **The interviewer can see what you’re doing**: we stream periodic screenshots from your shared screen (plus optional high‑res bursts for code readability).
- **Coding mode (Python IDE)**: the moment a DSA/coding question comes up, OmniLoop opens an in‑browser editor + runner, shows pass/fail tests, and can send your solution back.
- **System design mode (Architecture Board)**: for “draw it out” questions, a whiteboard opens automatically. We send both a snapshot *and* a structured scene summary so the model can stay grounded.
- **Grounded by design**: when the interviewer uses resume/job context, the UI shows citations so you can audit what the model relied on.
- **Decisioning in real time**: a live decision panel aggregates scoring signals across answers (conservative gates + rolling overall).
- **Report at the end**: generate an enterprise‑style PDF report and optionally email it to an admin address.

## Google Cloud usage

OmniLoop is built around Google Cloud primitives, not “cloud-washed” buzzwords:

- **Vertex AI (Gemini Live API)** for the real-time interviewer (native audio streaming + multimodal context).
- **Google Cloud Storage (GCS)** for artifacts (board snapshots, code screenshots, reports) when configured; local filesystem fallback for dev.
- **Cloud SQL (Postgres)** support via a single env configuration that works locally (Cloud SQL Proxy TCP) and on Cloud Run (unix socket).
- **Cloud Run** deployment target for the backend (FastAPI + worker). Secrets are intended to be supplied via environment variables / Secret Manager in a real deployment.

## Product flow

1. **Landing**: explain the idea + privacy posture.
2. **Setup**: role/level/focus + upload resume/job description (session-only).
3. **Interview**: live voice + screen share, coding, system design board, scoring, report.

## Repo layout

```
frontend/   # React + Vite UI
backend/    # FastAPI + Gemini Live session + worker hooks
infra/      # local docker-compose + terraform placeholder
```

## Quickstart (local dev)

### 1) Backend

```bash
cd backend
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

### 2) Frontend

```bash
cd frontend
npm install
npm run dev -- --force
```

Open `http://localhost:5173`.

## Environment configuration (backend)

Backend reads `backend/.env` (ignored by git). A few knobs you’ll likely touch:

- **Vertex vs API key**
  - `GOOGLE_GENAI_USE_VERTEXAI=true` (recommended on GCP)
  - or `GOOGLE_GENAI_USE_VERTEXAI=false` + `GOOGLE_API_KEY=...` (local fallback)
- **Models**
  - `MODEL` (Live, native audio)
  - `PROFILE_MODEL`, `SCORING_MODEL` (text models)
- **Email (optional)**
  - If using Gmail SMTP, you need an **App Password** (not your normal password).

## Local “prod-like” run (Redis + worker)

```bash
docker compose -f infra/docker-compose.yml up --build
```

## Notes

- Sessions are **in-memory** by default. If you restart the backend, previous `session_id`s will stop working.
- `backend/data/` is used as a local persistence fallback for events/artifacts (also ignored by git).

