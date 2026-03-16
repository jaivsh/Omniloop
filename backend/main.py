import asyncio
import base64
import json
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from fastapi import (
    Body,
    FastAPI,
    File,
    Form,
    HTTPException,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware

from genai_helpers import build_candidate_profile, create_genai_client, embed_texts
from resume_processing import (
    chunk_text,
    compact_summary,
    extract_skills,
    keyword_search,
    parse_resume_bytes,
    redact_pii,
)
from session_store import SessionStore, cosine_similarity
from task_queue import await_result, enqueue_task, get_client as get_redis_client
from decisioning import RubricConfig, aggregate_session
from persistence import get_persistence
from reporting import ReportInput, build_interview_report_pdf
from emailer import send_admin_report_email, is_email_configured

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("google_genai").setLevel(logging.WARNING)

PROJECT_ID = os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("PROJECT_ID")
LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION") or os.getenv("LOCATION") or "us-central1"
MODEL = os.getenv("MODEL") or "gemini-live-2.5-flash-native-audio"

app = FastAPI()

SESSION_TTL_S = int(os.getenv("SESSION_TTL_S", str(2 * 60 * 60)))
store = SessionStore(ttl_seconds=SESSION_TTL_S)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def _startup_cleanup_task():
    async def _loop():
        while True:
            try:
                await store.cleanup_expired()
            except Exception:
                pass
            await asyncio.sleep(60)

    asyncio.create_task(_loop())


@app.get("/healthz")
async def healthz():
    return {
        "ok": True,
        "project": PROJECT_ID,
        "location": LOCATION,
        "model": MODEL,
        "sessions": await store.stats(),
    }

@app.get("/api/healthz")
async def api_healthz():
    return await healthz()


@app.get("/")
async def root():
    return {"ok": True, "service": "omniloop-backend"}


@app.post("/api/session")
async def create_session():
    sess = await store.create()
    return {"ok": True, "session_id": sess.session_id, "expires_at": sess.expires_at}


@app.get("/api/session/{session_id}")
async def get_session(session_id: str):
    sess = await store.get(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found (or expired).")
    return {
        "ok": True,
        "session_id": sess.session_id,
        "created_at": sess.created_at,
        "expires_at": sess.expires_at,
        "has_profile": bool(sess.candidate_profile),
    }


@app.delete("/api/session/{session_id}")
async def delete_session(session_id: str):
    ok = await store.delete(session_id)
    return {"ok": True, "deleted": ok}


@app.post("/api/admin/smtp_test")
async def smtp_test(token: str | None = None):
    """
    Generate a sample enterprise PDF and email it to OMNILOOP_ADMIN_EMAIL.
    If OMNILOOP_ADMIN_TOKEN is set, require it via `?token=...`.
    """
    admin_token = (os.getenv("OMNILOOP_ADMIN_TOKEN") or "").strip()
    if admin_token:
        if not token or token.strip() != admin_token:
            raise HTTPException(status_code=401, detail="Invalid admin token.")

    persist = await get_persistence()
    admin_email = os.getenv("OMNILOOP_ADMIN_EMAIL") or "fancybeardarmies@gmail.com"

    # Build a sample report input (so you can preview formatting immediately).
    inp = ReportInput(
        session_id="sample-session",
        created_at=time.time(),
        role="Software Engineer",
        level="L6",
        focus="System Design + Coding",
        company="(sample)",
        decision={"decision": "hire", "overall": 3.0, "gates": [], "n": 3},
        transcript=[
            {"type": "gemini", "text": "Design a URL shortener. Start with requirements and a high-level architecture."},
            {"type": "user", "text": "I would use a load balancer, stateless API, and a DB with caching…"},
            {"type": "gemini", "text": "Great. Now discuss consistency, id generation, and failure modes."},
            {"type": "user", "text": "For ids, I’d use Snowflake… for consistency…"},
        ],
        scores=[
            {"result": {"overall_score": 3.1, "signals": ["Clear high-level design"], "concerns": [], "gates_triggered": []}},
        ],
    )

    pdf_bytes = build_interview_report_pdf(inp)
    uri = await persist.write_artifact(
        "sample-session",
        kind="smtp_test_report",
        data=pdf_bytes,
        ext="pdf",
        content_type="application/pdf",
    )

    email_res = await send_admin_report_email(
        subject="OmniLoop SMTP Test • Sample Interview Report",
        body_text=f"This is a test email from OmniLoop.\n\nSaved report: {uri}\n",
        pdf_bytes=pdf_bytes,
        filename="omniloop-sample-interview-report.pdf",
        admin_email=admin_email,
    )

    try:
        await persist.write_event(
            "sample-session",
            "smtp_test",
            {
                "uri": uri,
                "emailed": bool(email_res.get("ok")),
                "admin_email": admin_email,
                "smtp_configured": is_email_configured(),
                "email_error": email_res.get("error") or "",
            },
        )
    except Exception:
        pass

    return {
        "ok": True,
        "report_uri": uri,
        "emailed": bool(email_res.get("ok")),
        "admin_email": admin_email,
        "email_error": email_res.get("error") or "",
        "email_meta": {k: email_res.get(k) for k in ("host", "port", "user", "from", "to")},
    }


@app.post("/api/session/{session_id}/finalize")
async def finalize_session(session_id: str, payload: Optional[Dict[str, Any]] = Body(default=None)):
    """
    Generate an enterprise PDF report for the session, upload to GCS (or local fallback),
    and email it to the admin address.
    """
    sess = await store.get(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found (or expired).")

    persist = await get_persistence()

    # Build report input
    profile = sess.candidate_profile or {}
    inp = ReportInput(
        session_id=sess.session_id,
        created_at=sess.created_at,
        role=str(profile.get("target_role") or profile.get("role") or "Software Engineer"),
        level=str(profile.get("target_level") or profile.get("level") or "—"),
        focus=str(profile.get("target_focus") or profile.get("focus") or "—"),
        company=profile.get("target_company") or profile.get("company"),
        decision=sess.decision_state or {},
        transcript=sess.transcript or [],
        scores=sess.scores or [],
    )

    pdf_bytes = build_interview_report_pdf(inp)

    # Save to GCS / local
    uri = await persist.write_artifact(
        sess.session_id,
        kind="report_pdf",
        data=pdf_bytes,
        ext="pdf",
        content_type="application/pdf",
    )

    # Email admin (best-effort)
    admin_email_override = None
    if isinstance(payload, dict):
        v = payload.get("admin_email")
        if isinstance(v, str):
            v = v.strip()
            if v:
                if ("@" not in v) or (len(v) > 254):
                    raise HTTPException(status_code=400, detail="Invalid admin_email.")
                admin_email_override = v

    admin_email = admin_email_override or (os.getenv("OMNILOOP_ADMIN_EMAIL") or "fancybeardarmies@gmail.com")
    email_res: Dict[str, Any] = {"ok": False, "error": "skipped"}
    if is_email_configured() or admin_email:
        email_res = await send_admin_report_email(
            subject=f"OmniLoop Interview Report • {sess.session_id}",
            body_text=(
                "Attached is the OmniLoop interview report PDF.\n\n"
                f"Session: {sess.session_id}\n"
                f"Verdict: {str((sess.decision_state or {}).get('decision') or 'unknown')}\n"
                f"Report URI: {uri}\n"
            ),
            pdf_bytes=pdf_bytes,
            filename=f"omniloop-interview-report-{sess.session_id}.pdf",
            admin_email=admin_email,
        )

    try:
        await persist.write_event(
            sess.session_id,
            "report_generated",
            {
                "uri": uri,
                "emailed": bool(email_res.get("ok")),
                "admin_email": admin_email,
                "email_error": email_res.get("error") or "",
            },
        )
    except Exception:
        pass

    return {
        "ok": True,
        "session_id": sess.session_id,
        "report_uri": uri,
        "emailed": bool(email_res.get("ok")),
        "admin_email": admin_email,
        "email_error": email_res.get("error") or "",
        "email_meta": {k: email_res.get(k) for k in ("host", "port", "user", "from", "to")},
        "smtp_configured": is_email_configured(),
    }


@app.post("/api/session/{session_id}/profile")
async def upload_profile(
    session_id: str,
    resume_file: Optional[UploadFile] = File(default=None),
    context_text: Optional[str] = Form(default=None),
    job_description: Optional[str] = Form(default=None),
    role: str = Form(default="Software Engineer"),
    level: str = Form(default="L6"),
    focus: str = Form(default="System Design + Coding"),
    company: Optional[str] = Form(default=None),
):
    sess = await store.get(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found (or expired).")

    resume_text = ""
    if resume_file is not None:
        data = await resume_file.read()
        if data:
            resume_text = parse_resume_bytes(resume_file.filename or "resume", data)

    merged_context = (context_text or "").strip()
    merged_job = (job_description or "").strip()

    if not resume_text and not merged_context and not merged_job:
        raise HTTPException(
            status_code=400,
            detail="Provide a resume file and/or context text and/or job description.",
        )

    client = None
    try:
        client = create_genai_client()
    except Exception as e:
        logger.warning("GenAI client unavailable for profile build (%s)", e)

    if client:
        profile = build_candidate_profile(
            client,
            resume_text=resume_text,
            context_text=merged_context,
            role=role,
            level=level,
            focus=focus,
            company=company or "",
        )
    else:
        profile = {
            "target_role": role,
            "target_level": level,
            "target_focus": focus,
            "target_company": company or None,
            "candidate_summary": compact_summary(merged_context or resume_text),
            "skills": [],
            "recent_experience": [],
            "projects": [],
            "strengths": [],
            "gaps_or_risks": [],
            "question_seeds": [],
            "_model_error": "genai_client_unavailable",
        }

    # Ensure the Setup preview is always useful even if the structured profile build fails.
    try:
        skills = profile.get("skills") if isinstance(profile, dict) else None
        if not isinstance(skills, list) or not any(str(s).strip() for s in skills):
            profile["skills"] = extract_skills(resume_text)
    except Exception:
        pass

    try:
        cs = str(profile.get("candidate_summary") or "")
        if redact_pii(cs) != cs or len(cs) > 700:
            profile["candidate_summary"] = compact_summary(merged_context or resume_text)
    except Exception:
        pass

    chunks = chunk_text(resume_text, max_chars=900, overlap=120) if resume_text else []
    # Cap to keep latency low.
    chunks = chunks[:64]

    embeddings: List[List[float]] = []
    if chunks and client:
        try:
            # Embed in batches to be safer with payload size.
            for i in range(0, len(chunks), 16):
                embeddings.extend(embed_texts(client, chunks[i : i + 16]))
        except Exception as e:
            logger.warning("Embedding failed; using keyword fallback. (%s)", e)
            embeddings = []

    role_chunks = chunk_text(merged_job, max_chars=900, overlap=120) if merged_job else []
    role_chunks = role_chunks[:64]
    role_embeddings: List[List[float]] = []
    if role_chunks and client:
        try:
            for i in range(0, len(role_chunks), 16):
                role_embeddings.extend(embed_texts(client, role_chunks[i : i + 16]))
        except Exception as e:
            logger.warning("Role embedding failed; using keyword fallback. (%s)", e)
            role_embeddings = []

    ok = await store.upsert_profile(
        session_id,
        candidate_profile=profile,
        resume_text=resume_text,
        chunks=chunks,
        embeddings=embeddings,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found (or expired).")

    preview = {
        "target_role": profile.get("target_role"),
        "target_level": profile.get("target_level"),
        "target_focus": profile.get("target_focus"),
        "candidate_summary": compact_summary(str(profile.get("candidate_summary") or "")),
        "skills": (profile.get("skills") or [])[:12],
        "profile_build_ok": not bool(profile.get("_model_error") or profile.get("_parse_error")),
        "profile_build_error": (
            profile.get("_model_error") or ("parse_error" if profile.get("_parse_error") else "")
        )
        or "",
    }

    # Persist job context to session (no separate endpoint for MVP).
    if sess is not None:
        sess.job_description = merged_job
        sess.role_chunks = role_chunks
        sess.role_embeddings = role_embeddings

    return {
        "ok": True,
        "session_id": session_id,
        "has_resume": bool(resume_text),
        "has_context": bool(merged_context),
        "has_job_description": bool(merged_job),
        "profile_preview": preview,
    }


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket endpoint for Gemini Live."""
    await websocket.accept()

    logger.info("WebSocket connection accepted")

    audio_input_queue = asyncio.Queue()
    video_input_queue = asyncio.Queue()
    text_input_queue = asyncio.Queue()

    async def audio_output_callback(data):
        await websocket.send_bytes(data)

    async def audio_interrupt_callback():
        # The event queue handles the JSON message, but we might want to do something else here
        pass

    # Session context (optional)
    session_id = websocket.query_params.get("session_id")
    sess = await store.get(session_id) if session_id else None
    board_cooldown_s = 90.0
    board_min_open_ms = 25_000
    board_idle_close_ms = 6_000

    persist = await get_persistence()
    try:
        await persist.write_event(
            session_id or "",
            "ws_connected",
            {"has_session": bool(sess), "session_id": session_id or ""},
        )
    except Exception:
        pass

    async def resume_search_tool(query: str) -> str:
        if not sess:
            return "No resume/profile is attached to this session."
        chunks = sess.chunks or []
        if not chunks:
            return "No resume text is available for this session."

        hits: List[str] = []
        # Prefer embeddings if available.
        if sess.embeddings:
            try:
                client = create_genai_client()
                q_emb = embed_texts(client, [query])[0]
                scored = [
                    (i, cosine_similarity(q_emb, emb))
                    for i, emb in enumerate(sess.embeddings)
                    if emb
                ]
                scored.sort(key=lambda t: t[1], reverse=True)
                top = scored[:4]
                hits = [chunks[i] for i, _ in top if i < len(chunks)]
            except Exception:
                pass

        # Keyword fallback
        if not hits:
            top = keyword_search(chunks, query, k=4)
            hits = [chunks[i] for i, _ in top if i < len(chunks)]

        # Emit auditable grounding event (snippets only).
        try:
            await websocket.send_json(
                {
                    "type": "grounding",
                    "source": "resume",
                    "query": query,
                    "snippets": [h[:240] for h in hits][:4],
                }
            )
        except Exception:
            pass

        return "\n\n---\n\n".join(hits) if hits else "No relevant resume sections found."

    async def role_search_tool(query: str) -> str:
        if not sess:
            return "No session context is attached."
        chunks = sess.role_chunks or []
        if not chunks:
            return "No job role context is available for this session."

        hits: List[str] = []
        if sess.role_embeddings:
            try:
                client = create_genai_client()
                q_emb = embed_texts(client, [query])[0]
                scored = [
                    (i, cosine_similarity(q_emb, emb))
                    for i, emb in enumerate(sess.role_embeddings)
                    if emb
                ]
                scored.sort(key=lambda t: t[1], reverse=True)
                top = scored[:4]
                hits = [chunks[i] for i, _ in top if i < len(chunks)]
            except Exception:
                pass

        if not hits:
            top = keyword_search(chunks, query, k=4)
            hits = [chunks[i] for i, _ in top if i < len(chunks)]

        try:
            await websocket.send_json(
                {
                    "type": "grounding",
                    "source": "role",
                    "query": query,
                    "snippets": [h[:240] for h in hits][:4],
                }
            )
        except Exception:
            pass

        return "\n\n---\n\n".join(hits) if hits else "No relevant role sections found."

    async def ui_open_coding(
        language: str,
        prompt: str,
        starter_code: str,
        tests: str | None = None,
        time_limit_ms: int | None = None,
    ) -> str:
        # Explicit UI event for the frontend to open the IDE.
        try:
            await websocket.send_json(
                {
                    "type": "ui_open_coding",
                    "language": language,
                    "prompt": prompt,
                    "starter_code": starter_code,
                    "tests": tests,
                    "time_limit_ms": time_limit_ms,
                }
            )
        except Exception:
            pass
        return "opened"

    async def ui_open_architecture_board(prompt: str) -> str:
        # Explicit UI event for the frontend to open the architecture board.
        try:
            await websocket.send_json({"type": "ui_open_architecture_board", "prompt": prompt})
            if sess:
                sess.architecture_board_opened_ms = int(time.time() * 1000)
        except Exception:
            pass
        return "opened"

    async def ui_close_architecture_board() -> str:
        try:
            await websocket.send_json({"type": "ui_close_architecture_board"})
        except Exception:
            pass
        return "closed"

    def _should_auto_open_board(text: str) -> bool:
        t = (text or "").lower()
        if len(t) < 6:
            return False
        # Strong triggers: explicit diagramming instruction
        if any(k in t for k in ("draw a diagram", "draw the architecture", "whiteboard", "diagram this", "architecture diagram")):
            return True
        # System design / architecture prompts
        sd = any(k in t for k in ("system design", "high-level design", "architecture", "design a system", "design an api"))
        draw = any(k in t for k in ("draw", "diagram", "sketch", "on the board", "box and arrow", "boxes and arrows"))
        cloud = any(k in t for k in ("gcp", "google cloud", "vpc", "iam", "cloud run", "gke", "pub/sub", "pubsub", "spanner", "cloud sql", "load balancer", "cloud cdn"))
        return (sd and draw) or (sd and cloud) or (cloud and draw)

    def _should_auto_open_coding(text: str) -> bool:
        t = (text or "").lower()
        if len(t) < 10:
            return False

        # Avoid opening IDE for obvious system design prompts unless they're explicitly coding.
        designy = any(k in t for k in ("system design", "high-level design", "architecture", "design a system", "design an api"))

        # Strong coding triggers.
        strong = any(
            k in t
            for k in (
                "write code",
                "coding question",
                "leetcode",
                "implement ",
                "write a function",
                "write a python",
                "in python",
                "return the",
                "complete the function",
            )
        )

        # Common DSA phrasing (weaker signals).
        dsa = any(
            k in t
            for k in (
                "given an array",
                "given a string",
                "linked list",
                "binary tree",
                "graph",
                "dynamic programming",
                "dp",
                "two sum",
                "binary search",
                "time complexity",
            )
        )

        if designy and not strong:
            return False
        return strong or dsa

    def _default_starter_code() -> str:
        return "def solve():\n    # TODO: implement\n    pass\n\n\nif __name__ == \"__main__\":\n    solve()\n"

    async def _auto_open_board_if_needed(question_text: str) -> None:
        if not sess:
            return
        now = time.time()
        last_open = (sess.architecture_board_opened_ms or 0) / 1000.0
        if last_open and (now - last_open) < board_cooldown_s:
            return
        if not _should_auto_open_board(question_text):
            return
        q = (question_text or "").strip()
        prompt = (
            "Draw the architecture with boundaries + flows.\n"
            "- Boundaries: regions/zones, VPC, public vs private, trust zones\n"
            "- Components: clients, edge/LB, compute, data stores, caches, async (queues/pubsub)\n"
            "- Flows: request path + key data flows\n\n"
            f"Question:\n{q[:700]}"
        )
        await ui_open_architecture_board(prompt=prompt)

    async def _auto_open_coding_if_needed(question_text: str) -> None:
        if not sess:
            return
        now = time.time()
        last_open = (int(getattr(sess, "coding_panel_opened_ms", 0) or 0)) / 1000.0
        # Prevent repeated popups if the model keeps restating the same prompt.
        if last_open and (now - last_open) < 75:
            return
        if not _should_auto_open_coding(question_text):
            return
        try:
            sess.coding_panel_opened_ms = int(time.time() * 1000)
        except Exception:
            pass
        q = (question_text or "").strip()
        await ui_open_coding(
            language="python",
            prompt=q[:1600],
            starter_code=_default_starter_code(),
            tests=None,
            time_limit_ms=None,
        )

    from gemini_live import GeminiLive

    tools = []
    tool_mapping = {}
    try:
        from google.genai import types

        decls = []
        # Always provide UI directive tool (so interview can open IDE reliably).
        decls.append(
            types.FunctionDeclaration(
                name="ui_open_coding",
                description=(
                    "Open the coding IDE in the UI when the candidate should write code. "
                    "Provide prompt and starter_code. Optional tests can be either (a) a JSON string "
                    "like {\"kind\":\"function\",\"fn_name\":\"two_sum\",\"cases\":[{\"args\":[...],\"expected\":...}]}, "
                    "or (b) raw Python assertions."
                ),
                parameters_json_schema={
                    "type": "object",
                    "properties": {
                        "language": {"type": "string", "enum": ["python"]},
                        "prompt": {"type": "string", "description": "Problem statement"},
                        "starter_code": {"type": "string", "description": "Starter code template"},
                        "tests": {"type": "string", "description": "Optional tests/harness"},
                        "time_limit_ms": {
                            "type": "integer",
                            "description": "Optional soft time limit in milliseconds",
                        },
                    },
                    "required": ["language", "prompt", "starter_code"],
                    "additionalProperties": False,
                },
            )
        )
        tool_mapping["ui_open_coding"] = ui_open_coding

        # Always provide UI directive tool for system design / cloud architecture diagramming.
        decls.append(
            types.FunctionDeclaration(
                name="ui_open_architecture_board",
                description=(
                    "Open the architecture diagram board in the UI for system design / cloud architecture questions. "
                    "Provide a prompt describing what to draw (boundaries, components, request/data flows)."
                ),
                parameters_json_schema={
                    "type": "object",
                    "properties": {"prompt": {"type": "string", "description": "What the candidate should draw"}},
                    "required": ["prompt"],
                    "additionalProperties": False,
                },
            )
        )
        tool_mapping["ui_open_architecture_board"] = ui_open_architecture_board

        if sess and (sess.resume_text or sess.candidate_profile):
            decls.append(
                types.FunctionDeclaration(
                    name="resume_search",
                    description="Search the candidate's resume/context for relevant excerpts.",
                    parameters_json_schema={
                        "type": "object",
                        "properties": {"query": {"type": "string", "description": "Search query"}},
                        "required": ["query"],
                        "additionalProperties": False,
                    },
                )
            )
            tool_mapping["resume_search"] = resume_search_tool

        if sess and sess.job_description:
            decls.append(
                types.FunctionDeclaration(
                    name="role_search",
                    description="Search the job role / job description context for relevant requirements and details.",
                    parameters_json_schema={
                        "type": "object",
                        "properties": {"query": {"type": "string", "description": "Search query"}},
                        "required": ["query"],
                        "additionalProperties": False,
                    },
                )
            )
            tool_mapping["role_search"] = role_search_tool

        tools = [types.Tool(function_declarations=decls)]
    except Exception:
        tools = []
        tool_mapping = {}

    system_context = None
    if sess and sess.candidate_profile:
        # Keep it compact; Gemini also has the tool for details.
        system_context = {
            "candidate_profile": sess.candidate_profile,
            "resume_available": bool(sess.resume_text),
            "job_description_available": bool(sess.job_description),
            "architecture_board_summary": (sess.architecture_summary or "")[:1500],
        }

    gemini_client = GeminiLive(
        project_id=PROJECT_ID,
        location=LOCATION,
        model=MODEL,
        input_sample_rate=16000,
        tools=tools,
        tool_mapping=tool_mapping,
        system_context=system_context,
    )

    async def receive_from_client():
        while True:
            try:
                message = await websocket.receive()

                if message.get("bytes"):
                    await audio_input_queue.put(message["bytes"])
                elif message.get("text"):
                    text = message["text"]
                    try:
                        payload = json.loads(text)
                        if isinstance(payload, dict):
                            msg_type = payload.get("type")

                            if msg_type == "image":
                                image_data = base64.b64decode(payload["data"])
                                kind = (payload.get("kind") or "image").strip()
                                ts = payload.get("ts")
                                try:
                                    uri = await persist.write_artifact(
                                        session_id or "",
                                        kind=f"image_{kind}",
                                        data=image_data,
                                        ext="jpg",
                                        content_type="image/jpeg",
                                        ts_ms=int(ts) if ts else None,
                                    )
                                    await persist.write_event(
                                        session_id or "",
                                        "image_received",
                                        {"kind": kind, "uri": uri, "bytes": len(image_data)},
                                        ts_ms=int(ts) if ts else None,
                                    )
                                except Exception:
                                    pass
                                await video_input_queue.put(image_data)
                                # One-time hint: encourage the interviewer to use screen vision for project-aware questions.
                                try:
                                    if sess and kind == "screen" and not int(getattr(sess, "screen_hint_sent_ms", 0) or 0):
                                        sess.screen_hint_sent_ms = int(time.time() * 1000)
                                        await text_input_queue.put(
                                            {
                                                "text": (
                                                    "Screen share is active. Use screenshots as background context. "
                                                    "At natural breaks, if you can see an editor/repo or a deployed app, "
                                                    "ask project-specific questions and request the candidate to zoom/navigate to key files "
                                                    "(entrypoint, core module, API boundary, tests, deployment config). "
                                                    "Do not narrate every frame."
                                                ),
                                                "end_of_turn": False,
                                            }
                                        )
                                except Exception:
                                    pass
                                continue

                            if msg_type == "frame_tick":
                                logger.info(
                                    "Frame tick received (ts=%s)", payload.get("ts")
                                )
                                await websocket.send_json(
                                    {"type": "ack", "ack_type": "frame_tick"}
                                )
                                continue

                            if msg_type == "text":
                                user_text = payload.get("text", "")
                                logger.info("User text received: %s", user_text)
                                try:
                                    await persist.write_event(
                                        session_id or "",
                                        "user_text",
                                        {"text": user_text[:8000]},
                                    )
                                except Exception:
                                    pass
                                await websocket.send_json(
                                    {"type": "ack", "ack_type": "text"}
                                )
                                await text_input_queue.put(user_text)
                                continue

                            if msg_type == "board_update":
                                kind = payload.get("kind") or "architecture"
                                summary = (payload.get("summary") or "").strip()
                                scene = payload.get("scene") or None
                                auto = bool(payload.get("auto"))
                                if sess and kind == "architecture":
                                    try:
                                        sess.architecture_summary = summary
                                        sess.architecture_updated_ms = int(time.time() * 1000)
                                        if isinstance(scene, dict):
                                            sess.architecture_scene = scene
                                    except Exception:
                                        pass
                                try:
                                    await persist.write_event(
                                        session_id or "",
                                        "board_update",
                                        {
                                            "kind": kind,
                                            "auto": auto,
                                            "summary": summary[:4000],
                                            "scene_present": bool(scene),
                                        },
                                    )
                                except Exception:
                                    pass
                                await websocket.send_json({"type": "ack", "ack_type": "board_update"})
                                # Feed summary as context without triggering a model turn.
                                if summary:
                                    await text_input_queue.put(
                                        {
                                            "text": "Architecture board context (do not respond, just use as context):\n"
                                            + summary,
                                            "end_of_turn": False,
                                        }
                                    )
                                continue

                            if msg_type == "code":
                                language = payload.get("language", "python")
                                code = payload.get("code", "")
                                tests = payload.get("tests") or []
                                if sess:
                                    sess.last_code_language = language
                                    sess.last_code = code
                                    if isinstance(tests, list):
                                        sess.last_test_results = tests
                                try:
                                    await persist.write_event(
                                        session_id or "",
                                        "code_shared",
                                        {
                                            "language": language,
                                            "code_chars": len(code or ""),
                                            "tests_count": len(tests) if isinstance(tests, list) else 0,
                                        },
                                    )
                                except Exception:
                                    pass
                                await websocket.send_json(
                                    {"type": "ack", "ack_type": "code"}
                                )
                                formatted = (
                                    f"Candidate shared code ({language}):\n"
                                    f"```{language}\n{code}\n```"
                                )
                                await text_input_queue.put(formatted)
                                continue
                    except json.JSONDecodeError:
                        pass

                    await text_input_queue.put(text)
            except WebSocketDisconnect:
                logger.info("Client disconnected")
                break
            except RuntimeError as e:
                # Starlette raises this if receive() is called after a disconnect frame.
                if "Cannot call" in str(e) and "disconnect message" in str(e):
                    logger.info("Client disconnected")
                    break
                logger.error(f"RuntimeError receiving from client: {e}")
                break
            except asyncio.CancelledError:
                # Server is shutting down / handler cancelled.
                break
            except Exception as e:
                logger.error(f"Error receiving from client: {e}")
                break

    receive_task = asyncio.create_task(receive_from_client())

    redis_client = None
    try:
        redis_client = await get_redis_client()
        await redis_client.ping()
    except Exception:
        redis_client = None

    async def score_and_emit(answer_text: str, question_text: str):
        if not redis_client or not sess:
            return
        payload = {
            "type": "score_answer",
            "session_id": sess.session_id,
            "question": question_text or "",
            "answer": answer_text or "",
            "role_context": sess.job_description or "",
            "candidate_profile": sess.candidate_profile or {},
            "code_language": sess.last_code_language or "",
            "code": sess.last_code or "",
            "tests": sess.last_test_results or [],
        }
        try:
            task_id = await enqueue_task(redis_client, payload)
            result = await await_result(redis_client, task_id, timeout_s=25.0)
            if result:
                # Persist to session + forward to client
                try:
                    sess.scores.append(result)
                except Exception:
                    pass
                await websocket.send_json({"type": "score", "data": result})
                try:
                    await persist.write_event(
                        session_id or "",
                        "score",
                        {"data": result},
                    )
                except Exception:
                    pass

                # Aggregate into a live decision state.
                try:
                    cfg = RubricConfig()
                    state = aggregate_session(sess.scores, cfg)
                    sess.decision_state = state
                    await websocket.send_json({"type": "decision_update", "data": state})
                    try:
                        await persist.write_event(
                            session_id or "",
                            "decision_update",
                            {"data": state},
                        )
                    except Exception:
                        pass
                except Exception:
                    pass

                # Auto-close the architecture board after marking, once the candidate stops drawing.
                try:
                    if sess and sess.architecture_board_opened_ms:
                        opened_ms = int(sess.architecture_board_opened_ms or 0)

                        async def close_when_idle(expected_opened_ms: int):
                            for _ in range(40):  # ~80s max
                                if not sess or int(sess.architecture_board_opened_ms or 0) != expected_opened_ms:
                                    return
                                now_ms = int(time.time() * 1000)
                                open_age = now_ms - expected_opened_ms
                                last_upd = int(sess.architecture_updated_ms or 0)
                                idle_age = now_ms - last_upd if last_upd else open_age
                                if open_age >= board_min_open_ms and idle_age >= board_idle_close_ms:
                                    await ui_close_architecture_board()
                                    sess.architecture_board_opened_ms = 0
                                    return
                                await asyncio.sleep(2.0)

                        asyncio.create_task(close_when_idle(opened_ms))
                except Exception:
                    pass
        except Exception:
            return

    async def run_session():
        # Ensure the interviewer starts the interview (one-time kickoff per session).
        # Without an initial turn, Gemini Live often waits for user input.
        try:
            now_ms = int(time.time() * 1000)
            if sess:
                if not int(getattr(sess, "kickoff_sent_ms", 0) or 0):
                    sess.kickoff_sent_ms = now_ms
                    await text_input_queue.put(
                        {
                            "text": "Begin the interview now. Introduce yourself as the interviewer in one sentence. "
                            "Ask whether the candidate wants you to evaluate a real project via screen share (codebase or deployed app). "
                            "Be a strict evaluator: ask questions, do not teach, and only explain when the candidate explicitly asks for help or says they don't know. "
                            "Then ask the first technical question. Wait for the candidate's answer.",
                            "end_of_turn": True,
                        }
                    )
            else:
                await text_input_queue.put(
                    {
                        "text": "Begin the interview now. Introduce yourself as the interviewer in one sentence. "
                        "Ask whether the candidate wants you to evaluate a real project via screen share (codebase or deployed app). "
                        "Be a strict evaluator: ask questions, do not teach, and only explain when the candidate explicitly asks for help or says they don't know. "
                        "Then ask the first technical question. Wait for the candidate's answer.",
                        "end_of_turn": True,
                    }
                )
        except Exception:
            pass

        if not gemini_client:
            raise RuntimeError("Gemini client is not initialized.")

        last_question = ""
        async for event in gemini_client.start_session(
            audio_input_queue=audio_input_queue,
            video_input_queue=video_input_queue,
            text_input_queue=text_input_queue,
            audio_output_callback=audio_output_callback,
            audio_interrupt_callback=audio_interrupt_callback,
        ):
            if event:
                # Forward events (transcriptions, etc) to client
                await websocket.send_json(event)
                if sess and isinstance(event, dict):
                    et = event.get("type")
                    if et in ("user", "gemini"):
                        sess.transcript.append({"ts": int(time.time() * 1000), **event})
                        try:
                            await persist.write_event(
                                session_id or "",
                                "transcript_event",
                                {"event": event},
                                ts_ms=int(event.get("ts") or 0) if isinstance(event.get("ts"), int) else None,
                            )
                        except Exception:
                            pass
                    if et == "gemini":
                        last_question = event.get("text") or last_question
                        try:
                            await _auto_open_board_if_needed(last_question)
                        except Exception:
                            pass
                        try:
                            await _auto_open_coding_if_needed(last_question)
                        except Exception:
                            pass
                    if et == "user":
                        # Score user's answer in the background
                        asyncio.create_task(score_and_emit(event.get("text") or "", last_question))

    try:
        session_task = asyncio.create_task(run_session())

        done, pending = await asyncio.wait(
            {receive_task, session_task}, return_when=asyncio.FIRST_COMPLETED
        )

        # If the client disconnects first, cancel the Gemini session cleanly.
        if receive_task in done:
            logger.info("Client disconnected")
            if not session_task.done():
                session_task.cancel()
                try:
                    await session_task
                except Exception:
                    pass
            return

        # Otherwise Gemini/session loop ended first (successfully or with an error).
        if session_task in done and session_task.exception():
            e = session_task.exception()
            logger.error(f"Error in Gemini session: {e}")
            try:
                await websocket.send_json(
                    {
                        "type": "error",
                        "error_type": "gemini_session",
                        "message": str(e),
                        "hint": "If you are using Vertex AI, ensure ADC + Vertex AI API are enabled.",
                    }
                )
            except Exception:
                pass

        # Keep connection alive until the client disconnects (receive_task exits).
        if not receive_task.done():
            await receive_task
    finally:
        # Cancel receiver if still running.
        if receive_task and not receive_task.done():
            receive_task.cancel()
            try:
                await receive_task
            except Exception:
                pass
        # Ensure websocket is closed if not already
        try:
            await websocket.close()
        except:
            pass


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="localhost", port=port)
