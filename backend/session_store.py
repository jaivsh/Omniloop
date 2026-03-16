import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class InterviewSession:
    session_id: str
    created_at: float
    expires_at: float
    # Candidate context
    candidate_profile: Optional[Dict[str, Any]] = None
    resume_text: str = ""
    job_description: str = ""
    # RAG store
    chunks: List[str] = field(default_factory=list)
    embeddings: List[List[float]] = field(default_factory=list)
    role_chunks: List[str] = field(default_factory=list)
    role_embeddings: List[List[float]] = field(default_factory=list)
    # Observability / scoring
    transcript: List[Dict[str, Any]] = field(default_factory=list)
    scores: List[Dict[str, Any]] = field(default_factory=list)
    decision_state: Dict[str, Any] = field(default_factory=dict)
    last_code: str = ""
    last_code_language: str = "python"
    last_test_results: List[Dict[str, Any]] = field(default_factory=list)
    architecture_scene: Dict[str, Any] = field(default_factory=dict)
    architecture_summary: str = ""
    architecture_updated_ms: int = 0
    architecture_board_opened_ms: int = 0
    kickoff_sent_ms: int = 0
    screen_hint_sent_ms: int = 0


class SessionStore:
    def __init__(self, ttl_seconds: int = 60 * 60):
        self._ttl = ttl_seconds
        self._lock = asyncio.Lock()
        self._sessions: Dict[str, InterviewSession] = {}

    async def create(self) -> InterviewSession:
        now = time.time()
        sid = str(uuid.uuid4())
        sess = InterviewSession(
            session_id=sid, created_at=now, expires_at=now + self._ttl
        )
        async with self._lock:
            self._sessions[sid] = sess
        return sess

    async def get(self, session_id: str) -> Optional[InterviewSession]:
        now = time.time()
        async with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                return None
            if sess.expires_at <= now:
                self._sessions.pop(session_id, None)
                return None
            return sess

    async def delete(self, session_id: str) -> bool:
        async with self._lock:
            return self._sessions.pop(session_id, None) is not None

    async def upsert_profile(
        self,
        session_id: str,
        *,
        candidate_profile: Dict[str, Any],
        resume_text: str,
        chunks: List[str],
        embeddings: List[List[float]],
    ) -> bool:
        async with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                return False
            sess.candidate_profile = candidate_profile
            sess.resume_text = resume_text
            sess.chunks = chunks
            sess.embeddings = embeddings
            return True

    async def cleanup_expired(self) -> int:
        now = time.time()
        removed = 0
        async with self._lock:
            expired = [sid for sid, s in self._sessions.items() if s.expires_at <= now]
            for sid in expired:
                self._sessions.pop(sid, None)
                removed += 1
        return removed

    async def stats(self) -> Dict[str, Any]:
        now = time.time()
        async with self._lock:
            total = len(self._sessions)
            with_profile = sum(1 for s in self._sessions.values() if s.candidate_profile)
            min_ttl = None
            for s in self._sessions.values():
                ttl = max(0.0, s.expires_at - now)
                min_ttl = ttl if min_ttl is None else min(min_ttl, ttl)
        return {"total": total, "with_profile": with_profile, "min_ttl_s": min_ttl}


def cosine_similarity(a: List[float], b: List[float]) -> float:
    # Avoid numpy dependency; keep it tiny.
    dot = 0.0
    na = 0.0
    nb = 0.0
    for i in range(min(len(a), len(b))):
        av = float(a[i])
        bv = float(b[i])
        dot += av * bv
        na += av * av
        nb += bv * bv
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / ((na**0.5) * (nb**0.5))

