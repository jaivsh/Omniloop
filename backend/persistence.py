from __future__ import annotations

import asyncio
import json
import os
import pathlib
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional
from urllib.parse import quote


def _now_ms() -> int:
    return int(time.time() * 1000)


def _safe_json(obj: Any) -> str:
    try:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)
    except Exception:
        return json.dumps({"_unserializable": True, "repr": repr(obj)[:2000]}, ensure_ascii=False)


@dataclass
class PersistenceConfig:
    # You can provide OMNILOOP_DB_URL directly, OR provide composed Cloud SQL fields below.
    db_url: str = os.getenv("OMNILOOP_DB_URL", "").strip()
    cloudsql_connection_name: str = os.getenv("OMNILOOP_CLOUDSQL_CONNECTION_NAME", "").strip()
    db_name: str = os.getenv("OMNILOOP_DB_NAME", "").strip()
    db_user: str = os.getenv("OMNILOOP_DB_USER", "").strip()
    db_pass: str = os.getenv("OMNILOOP_DB_PASS", "").strip()
    db_host: str = os.getenv("OMNILOOP_DB_HOST", "").strip()
    db_port: str = os.getenv("OMNILOOP_DB_PORT", "").strip()
    gcs_bucket: str = os.getenv("OMNILOOP_GCS_BUCKET", "").strip()
    local_dir: str = os.getenv("OMNILOOP_PERSIST_DIR", "data").strip()

    def __post_init__(self) -> None:
        if self.db_url:
            return
        # Compose db_url so the SAME env set works:
        # - On Cloud Run (Cloud SQL connector): unix socket at /cloudsql/<connection_name>
        # - Locally: connect via TCP (usually with cloud-sql-proxy on 127.0.0.1:5432)
        if not (self.cloudsql_connection_name and self.db_name and self.db_user and self.db_pass):
            return

        user = quote(self.db_user, safe="")
        pw = quote(self.db_pass, safe="")
        dbn = quote(self.db_name, safe="")

        socket_dir = pathlib.Path("/cloudsql") / self.cloudsql_connection_name
        if socket_dir.exists():
            # Cloud SQL unix socket path
            self.db_url = (
                f"postgresql+psycopg://{user}:{pw}@/{dbn}"
                f"?host=/cloudsql/{self.cloudsql_connection_name}"
            )
            return

        host = self.db_host or "127.0.0.1"
        port = self.db_port or "5432"
        self.db_url = f"postgresql+psycopg://{user}:{pw}@{host}:{port}/{dbn}"


class Persistence:
    """
    Enterprise-friendly persistence with safe local fallback.

    - Events (transcript/tooling/scores/decisions/etc):
      - If OMNILOOP_DB_URL is set (or composed via OMNILOOP_CLOUDSQL_CONNECTION_NAME + creds): write to Postgres (Cloud SQL compatible)
      - Else: append to local JSONL file under OMNILOOP_PERSIST_DIR
    - Artifacts (images/exports):
      - If OMNILOOP_GCS_BUCKET is set: upload to GCS
      - Else: write to local filesystem under OMNILOOP_PERSIST_DIR/artifacts
    """

    def __init__(self, cfg: PersistenceConfig):
        self.cfg = cfg
        self._db = None
        self._db_lock = asyncio.Lock()
        self._gcs_client = None
        self._gcs_lock = asyncio.Lock()

        base = pathlib.Path(self.cfg.local_dir or "data")
        self._local_base = base
        self._events_path = base / "events.jsonl"
        self._artifacts_dir = base / "artifacts"

    async def init(self) -> None:
        self._local_base.mkdir(parents=True, exist_ok=True)
        self._artifacts_dir.mkdir(parents=True, exist_ok=True)
        if self.cfg.db_url:
            await self._ensure_db()

    async def _ensure_db(self):
        async with self._db_lock:
            if self._db is not None:
                return self._db
            # Lazy import to keep local/dev footprint small.
            from sqlalchemy import Column, Integer, String, Text, create_engine
            from sqlalchemy.orm import declarative_base, sessionmaker

            Base = declarative_base()

            class InterviewEvent(Base):  # type: ignore
                __tablename__ = "omniloop_interview_events"
                id = Column(Integer, primary_key=True, autoincrement=True)
                event_id = Column(String(36), nullable=False, index=True)
                session_id = Column(String(64), nullable=False, index=True)
                ts_ms = Column(Integer, nullable=False, index=True)
                event_type = Column(String(80), nullable=False, index=True)
                payload_json = Column(Text, nullable=False)

            engine = create_engine(self.cfg.db_url, pool_pre_ping=True, future=True)
            Base.metadata.create_all(engine)
            SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

            self._db = {"engine": engine, "SessionLocal": SessionLocal, "InterviewEvent": InterviewEvent}
            return self._db

    async def _ensure_gcs(self):
        async with self._gcs_lock:
            if self._gcs_client is not None:
                return self._gcs_client
            if not self.cfg.gcs_bucket:
                return None
            from google.cloud import storage  # type: ignore

            self._gcs_client = storage.Client()
            return self._gcs_client

    async def write_event(
        self,
        session_id: str,
        event_type: str,
        payload: Dict[str, Any],
        *,
        ts_ms: Optional[int] = None,
    ) -> None:
        ts = int(ts_ms or _now_ms())
        sid = (session_id or "").strip() or "no_session"
        et = (event_type or "event").strip()[:80]
        event_id = str(uuid.uuid4())

        row = {
            "event_id": event_id,
            "session_id": sid,
            "ts_ms": ts,
            "event_type": et,
            "payload": payload,
        }

        if self.cfg.db_url:
            await self._write_event_db(event_id, sid, ts, et, payload)
            return
        await self._write_event_local(row)

    async def _write_event_local(self, row: Dict[str, Any]) -> None:
        line = _safe_json(row) + "\n"
        await asyncio.to_thread(self._events_path.open("a", encoding="utf-8").write, line)

    async def _write_event_db(
        self, event_id: str, session_id: str, ts_ms: int, event_type: str, payload: Dict[str, Any]
    ) -> None:
        db = await self._ensure_db()
        if not db:
            await self._write_event_local(
                {
                    "event_id": event_id,
                    "session_id": session_id,
                    "ts_ms": ts_ms,
                    "event_type": event_type,
                    "payload": payload,
                    "_fallback": "db_unavailable",
                }
            )
            return

        SessionLocal = db["SessionLocal"]
        InterviewEvent = db["InterviewEvent"]
        payload_json = _safe_json(payload)

        def _insert():
            with SessionLocal() as s:
                s.add(
                    InterviewEvent(
                        event_id=event_id,
                        session_id=session_id,
                        ts_ms=ts_ms,
                        event_type=event_type,
                        payload_json=payload_json,
                    )
                )
                s.commit()

        await asyncio.to_thread(_insert)

    async def write_artifact(
        self,
        session_id: str,
        *,
        kind: str,
        data: bytes,
        ext: str = "jpg",
        content_type: str = "image/jpeg",
        ts_ms: Optional[int] = None,
    ) -> str:
        ts = int(ts_ms or _now_ms())
        sid = (session_id or "").strip() or "no_session"
        k = (kind or "artifact").strip().replace("/", "_")[:40]
        name = f"{sid}/{k}/{ts}-{uuid.uuid4().hex[:10]}.{ext.lstrip('.')}"

        if self.cfg.gcs_bucket:
            uri = await self._write_artifact_gcs(name, data, content_type)
            if uri:
                return uri
        # local fallback
        out = self._artifacts_dir / name
        out.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(out.write_bytes, data)
        return str(out)

    async def _write_artifact_gcs(self, object_name: str, data: bytes, content_type: str) -> Optional[str]:
        client = await self._ensure_gcs()
        if not client:
            return None

        bucket_name = self.cfg.gcs_bucket

        def _upload() -> str:
            bucket = client.bucket(bucket_name)
            blob = bucket.blob(object_name)
            blob.content_type = content_type
            blob.upload_from_string(data)
            return f"gs://{bucket_name}/{object_name}"

        try:
            return await asyncio.to_thread(_upload)
        except Exception:
            return None


_singleton: Optional[Persistence] = None


async def get_persistence() -> Persistence:
    global _singleton
    if _singleton is None:
        cfg = PersistenceConfig()
        _singleton = Persistence(cfg)
        await _singleton.init()
    return _singleton

