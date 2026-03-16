from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any, Dict, Optional

import redis.asyncio as redis


TASK_STREAM = os.getenv("OMNILOOP_TASK_STREAM", "omniloop:tasks")
RESULT_PREFIX = os.getenv("OMNILOOP_RESULT_PREFIX", "omniloop:result:")


def get_redis_url() -> str:
    return os.getenv("REDIS_URL", "redis://localhost:6379/0")


async def get_client() -> redis.Redis:
    return redis.from_url(get_redis_url(), decode_responses=True)


async def enqueue_task(r: redis.Redis, payload: Dict[str, Any]) -> str:
    task_id = str(uuid.uuid4())
    msg = {
        "task_id": task_id,
        "ts": str(int(time.time() * 1000)),
        "payload": json.dumps(payload),
    }
    await r.xadd(TASK_STREAM, fields=msg)
    return task_id


async def set_result(
    r: redis.Redis, task_id: str, result: Dict[str, Any], *, ttl_s: int = 300
) -> None:
    key = RESULT_PREFIX + task_id
    await r.set(key, json.dumps(result), ex=ttl_s)


async def await_result(
    r: redis.Redis, task_id: str, *, timeout_s: float = 20.0, poll_s: float = 0.2
) -> Optional[Dict[str, Any]]:
    key = RESULT_PREFIX + task_id
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        raw = await r.get(key)
        if raw:
            try:
                return json.loads(raw)
            except Exception:
                return {"ok": False, "error": "invalid_result_json"}
        await r.sleep(poll_s)
    return None

