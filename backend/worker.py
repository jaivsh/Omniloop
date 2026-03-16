import asyncio
import json
import logging
import os
import time
from typing import Any, Dict, Optional

import redis.asyncio as redis

from genai_helpers import create_genai_client
from task_queue import RESULT_PREFIX, TASK_STREAM, set_result

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("omniloop-worker")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("google_genai").setLevel(logging.WARNING)


GROUP = os.getenv("OMNILOOP_TASK_GROUP", "omniloop-workers")
CONSUMER = os.getenv("OMNILOOP_TASK_CONSUMER", "worker-1")


def _now_ms() -> int:
    return int(time.time() * 1000)


async def score_answer(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    payload:
      - session_id
      - question (optional)
      - answer
      - role_context (optional)
      - candidate_profile (optional)
    """
    answer = (payload.get("answer") or "").strip()
    if not answer:
        return {"ok": False, "error": "missing_answer"}

    scoring_model = os.getenv("SCORING_MODEL") or "gemini-2.5-flash"

    prompt = f"""
You are a strict but fair technical interview scorer for a hiring decision.

Score the candidate's answer according to the rubric, using role context + candidate profile.
Be conservative: if core requirements are not met, trigger gates.

Return STRICT JSON:
{{
  "rubric": {{
    "technical_depth": number,        // 0..4
    "correctness": number,            // 0..4
    "tradeoffs": number,              // 0..4
    "communication": number,          // 0..4
    "role_fit": number,               // 0..4
    "truthfulness": number,           // 0..4 (claims aligned with resume/context)
    "instruction_following": number,  // 0..4
    "verbosity": number               // 0..4 (4 = concise + complete)
  }},
  "gates_triggered": string[],        // e.g. correctness_gate, truthfulness_gate, role_fit_gate
  "overall_score": number,            // 0..4 weighted overall (your best estimate)
  "decision": string,                 // strong_hire | hire | borderline | no_hire
  "signals": string[],                // concise bullets
  "concerns": string[],               // concise bullets
  "evidence": {{
    "resume_refs": string[],          // short quotes or bullets (if used)
    "role_refs": string[]             // short quotes or bullets (if used)
  }},
  "followup_question": string
}}

ROLE_CONTEXT (job description snippets):
{payload.get("role_context") or ""}

CANDIDATE_PROFILE_JSON:
{json.dumps(payload.get("candidate_profile") or {}, ensure_ascii=False)[:4000]}

RECENT_CODE (optional):
language={payload.get("code_language") or ""}
code={payload.get("code") or ""}
tests={json.dumps(payload.get("tests") or [], ensure_ascii=False)[:2000]}

INTERVIEWER_QUESTION:
{payload.get("question") or ""}

CANDIDATE_ANSWER:
{answer}
""".strip()

    try:
        client = create_genai_client()
        resp = client.models.generate_content(model=scoring_model, contents=prompt)
        text = getattr(resp, "text", None) or ""
    except Exception as e:
        return {
            "ok": True,
            "decision": "borderline",
            "overall_score": 2,
            "signals": ["Scoring model unavailable; returning fallback."],
            "concerns": [],
            "followup_question": "Can you elaborate with a concrete example?",
            "rubric": {
                "technical_depth": 2,
                "correctness": 2,
                "tradeoffs": 2,
                "communication": 2,
                "role_fit": 2,
                "truthfulness": 2,
                "instruction_following": 2,
                "verbosity": 2,
            },
            "gates_triggered": [],
            "evidence": {"resume_refs": [], "role_refs": []},
            "_model_error": str(e)[:300],
        }

    # extract JSON
    import re

    m = re.search(r"\{[\s\S]*\}\s*$", text.strip())
    raw = m.group(0) if m else text.strip()
    try:
        out = json.loads(raw)
        out["ok"] = True
        return out
    except Exception:
        return {
            "ok": True,
            "decision": "borderline",
            "overall_score": 2,
            "signals": ["Scoring returned non-JSON; returning fallback."],
            "concerns": [],
            "followup_question": "Can you elaborate with a concrete example?",
            "rubric": {
                "technical_depth": 2,
                "correctness": 2,
                "tradeoffs": 2,
                "communication": 2,
                "role_fit": 2,
                "truthfulness": 2,
                "instruction_following": 2,
                "verbosity": 2,
            },
            "gates_triggered": [],
            "evidence": {"resume_refs": [], "role_refs": []},
            "_raw": text[:1500],
        }


async def handle_task(task_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    ttype = payload.get("type")
    if ttype == "score_answer":
        res = await score_answer(payload)
        return {"type": "score_answer_result", "task_id": task_id, "ts": _now_ms(), "result": res}
    return {"type": "error", "task_id": task_id, "ts": _now_ms(), "error": "unknown_task_type"}


async def main():
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    r = redis.from_url(redis_url, decode_responses=True)

    # Ensure group exists
    try:
        await r.xgroup_create(TASK_STREAM, GROUP, id="$", mkstream=True)
    except Exception:
        pass

    logger.info("Worker started. stream=%s group=%s consumer=%s", TASK_STREAM, GROUP, CONSUMER)

    while True:
        try:
            resp = await r.xreadgroup(
                GROUP,
                CONSUMER,
                streams={TASK_STREAM: ">"},
                count=1,
                block=5000,
            )
            if not resp:
                continue
            for _, messages in resp:
                for msg_id, fields in messages:
                    task_id = fields.get("task_id") or ""
                    raw_payload = fields.get("payload") or "{}"
                    try:
                        payload = json.loads(raw_payload)
                    except Exception:
                        payload = {"type": "error", "error": "invalid_payload_json"}

                    result = await handle_task(task_id, payload)
                    await set_result(r, task_id, result, ttl_s=300)
                    await r.xack(TASK_STREAM, GROUP, msg_id)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.exception("worker loop error: %s", e)
            await asyncio.sleep(1.0)


if __name__ == "__main__":
    asyncio.run(main())

