import asyncio
import os
from typing import Optional

from fastapi import FastAPI

import worker


app = FastAPI()


@app.get("/api/healthz")
async def healthz():
    return {"ok": True, "service": "omniloop-worker", "redis_url": os.getenv("REDIS_URL", "")}


@app.get("/")
async def root():
    return {"ok": True, "service": "omniloop-worker"}


_task: Optional[asyncio.Task] = None


@app.on_event("startup")
async def _startup():
    global _task
    if _task and not _task.done():
        return
    _task = asyncio.create_task(worker.main())


@app.on_event("shutdown")
async def _shutdown():
    global _task
    if _task and not _task.done():
        _task.cancel()
        try:
            await _task
        except Exception:
            pass
    _task = None

