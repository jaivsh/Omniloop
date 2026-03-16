from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import importlib

def _import_genai():
    # Allow local demo mode to run without installing google-genai.
    return importlib.import_module("google.genai")


def create_genai_client():
    # Mirror the existing GeminiLive auth toggle.
    genai = _import_genai()
    use_vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "true").lower() == "true"
    if use_vertex:
        project_id = os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("PROJECT_ID")
        location = os.getenv("GOOGLE_CLOUD_LOCATION") or os.getenv("LOCATION") or "us-central1"
        return genai.Client(vertexai=True, project=project_id, location=location)

    api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "GOOGLE_GENAI_USE_VERTEXAI=false requires GOOGLE_API_KEY (or GEMINI_API_KEY) in backend/.env"
        )
    return genai.Client(vertexai=False, api_key=api_key)


def embed_texts(
    client,
    texts: List[str],
    *,
    model: Optional[str] = None,
) -> List[List[float]]:
    # google-genai supports embeddings via client.models.embed_content (Gemini API)
    # and Vertex. Keep it defensive.
    model = model or os.getenv("EMBED_MODEL") or "text-embedding-004"
    resp = client.models.embed_content(model=model, contents=texts)
    # resp.embeddings -> list of Embedding objects with .values
    out: List[List[float]] = []
    embeddings = getattr(resp, "embeddings", None) or []
    for e in embeddings:
        vals = getattr(e, "values", None)
        if vals is None:
            # Some versions use `embedding` field
            vals = getattr(e, "embedding", None)
        out.append([float(v) for v in (vals or [])])
    return out


def build_candidate_profile(
    client,
    *,
    resume_text: str,
    context_text: str,
    role: str,
    level: str,
    focus: str,
    company: str,
    model: Optional[str] = None,
) -> Dict[str, Any]:
    # Vertex publisher models are versioned (e.g. gemini-2.0-flash-001).
    # Prefer a latest stable alias by default.
    model = model or os.getenv("PROFILE_MODEL") or "gemini-2.5-flash"

    prompt = f"""
You are OmniLoop, an interview setup assistant.

Create a concise, structured candidate profile JSON for a technical interview.
Use ONLY the provided resume/context. If unknown, set null or empty arrays.

Return STRICT JSON with this schema:
{{
  "target_role": string,
  "target_level": string,
  "target_focus": string,
  "target_company": string|null,
  "candidate_summary": string,
  "skills": string[],
  "recent_experience": [{{"company": string|null, "title": string|null, "highlights": string[]}}],
  "projects": [{{"name": string, "highlights": string[]}}],
  "strengths": string[],
  "gaps_or_risks": string[],
  "question_seeds": string[]
}}

TARGET:
- role={role}
- level={level}
- focus={focus}
- company={company or "null"}

CONTEXT (optional):
{context_text or ""}

RESUME TEXT:
{resume_text[:18000]}
""".strip()

    def _looks_like_model_not_found(err: Exception) -> bool:
        s = str(err) or ""
        return ("404" in s) and ("NOT_FOUND" in s or "not found" in s.lower()) and ("Publisher Model" in s)

    # Try a couple of common Vertex model IDs before falling back.
    candidates = [
        model,
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-2.0-flash-001",
    ]
    last_err: Exception | None = None
    text = ""
    for mid in candidates:
        if not mid:
            continue
        try:
            resp = client.models.generate_content(model=mid, contents=prompt)
            text = getattr(resp, "text", None) or ""
            last_err = None
            break
        except Exception as e:
            last_err = e
            # Only retry alternative models on explicit "model not found".
            if not _looks_like_model_not_found(e):
                break

    if last_err is not None and not text:
        # Local/dev fallback when the model isn't available (or auth isn't set up).
        return {
            "target_role": role,
            "target_level": level,
            "target_focus": focus,
            "target_company": company or None,
            "candidate_summary": (
                (context_text.strip() or resume_text[:600])
                + ("…" if len(resume_text) > 600 else "")
            ),
            "skills": [],
            "recent_experience": [],
            "projects": [],
            "strengths": [],
            "gaps_or_risks": [],
            "question_seeds": [],
            "_model_error": str(last_err)[:300],
        }
    # Try to extract JSON (model might wrap it).
    import json
    import re

    cleaned = (text or "").strip()
    # Strip code fences if present.
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    # Prefer the broadest plausible JSON object span.
    first = cleaned.find("{")
    last = cleaned.rfind("}")
    raw = cleaned
    if first != -1 and last != -1 and last > first:
        raw = cleaned[first : last + 1]
    else:
        # Fallback: last {...} block
        m = re.search(r"\{[\s\S]*\}", cleaned)
        if m:
            raw = m.group(0)
    try:
        return json.loads(raw)
    except Exception:
        # Minimal fallback
        return {
            "target_role": role,
            "target_level": level,
            "target_focus": focus,
            "target_company": company or None,
            "candidate_summary": (resume_text[:600] + ("…" if len(resume_text) > 600 else "")),
            "skills": [],
            "recent_experience": [],
            "projects": [],
            "strengths": [],
            "gaps_or_risks": [],
            "question_seeds": [],
            "_parse_error": True,
            "_raw_model_text": text[:2000],
        }

