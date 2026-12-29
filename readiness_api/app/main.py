"""Property Readiness API.

Run:  uvicorn app.main:app --reload --port 8010
Docs: http://localhost:8010/docs
"""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from . import migrations
from .catalog import seed_catalog
from .config import settings
from .db import SessionLocal, engine, get_db
from .llm import get_llm
from .models import StoredFile
from .routers import (accounts, amazon, catalog, findings, inspections, listings, notifications, onboarding, order_docs, owner_portal, properties,
                      purchasing, reports, system, vendor_portal, vendors)

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(_: FastAPI):
    migrations.run(engine)          # creates or updates the tables (alembic/versions)
    with SessionLocal() as db:
        seed_catalog(db)
        accounts.ensure_admin(db)
    os.makedirs(settings.upload_dir, exist_ok=True)
    tasks = [asyncio.create_task(_tracking_loop())] if settings.aftership_api_key else []
    if settings.reminder_check_minutes > 0:
        tasks.append(asyncio.create_task(_reminder_loop()))
    if settings.keep_awake_minutes > 0:
        tasks.append(asyncio.create_task(_keep_awake_loop()))
    yield
    for task in tasks:
        task.cancel()


async def _reminder_loop():
    """Reminders, re-inspections and team emails (services/reminders.py)."""
    from .services import reminders

    def run():
        with SessionLocal() as db:
            done = reminders.run(db)
            db.commit()
            return done
    await asyncio.sleep(60)          # let start-up finish first
    while True:
        try:
            done = await asyncio.to_thread(run)
            if any(done.values()):
                logging.getLogger(__name__).info("reminders: %s", done)
        except Exception:     # keep the loop alive
            logging.getLogger(__name__).exception("reminders failed")
        await asyncio.sleep(max(settings.reminder_check_minutes, 1) * 60)


async def _keep_awake_loop():
    """Call our own public address now and then so free hosting doesn't put the API to sleep.
    It has to go through the public URL: the host only counts requests that come in from outside."""
    import httpx
    url = f"{settings.public_base_url}/health"
    while True:
        await asyncio.sleep(max(settings.keep_awake_minutes, 1) * 60)
        try:
            async with httpx.AsyncClient(timeout=30) as c:
                await c.get(url)
        except Exception as e:   # a missed ping only means we might nap; never crash the app
            logging.getLogger(__name__).info("keep-awake ping failed: %s", e)


async def _tracking_loop():
    """Refresh courier tracking for open orders every TRACKING_REFRESH_MINUTES."""
    from .services.tracking import refresh_all

    def run():
        with SessionLocal() as db:
            return refresh_all(db)
    while True:
        await asyncio.sleep(max(settings.tracking_refresh_minutes, 10) * 60)
        try:
            await asyncio.to_thread(run)
        except Exception:     # keep the loop alive
            logging.getLogger(__name__).exception("tracking refresh failed")


app = FastAPI(
    title="Property Readiness API",
    version="1.0.0",
    description=(
        "Inspect a property → AI works out what's missing → purchase requests (approved by your team) go to a "
        "vendor by email/WhatsApp or to an online store → track to delivery and installation.\n\n"
        "Sign in with `POST /auth/login` and send `Authorization: Bearer <token>`. "
        "Integrations can use an `X-API-Key` from `API_KEYS` instead."
    ),
    lifespan=lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_methods=["*"], allow_headers=["*"])

for r in (accounts.router, amazon.router, properties.router, catalog.router, inspections.router, findings.router, vendors.router,
          purchasing.router, purchasing.webhooks, vendor_portal.router, system.router, notifications.router,
          owner_portal.router, reports.router, order_docs.router, onboarding.router, listings.router):
    app.include_router(r)

@app.get("/media/{key:path}", include_in_schema=False)
def media_file(key: str, db: Session = Depends(get_db)):
    """Uploaded photos. Stored in the database; older ones may still be on disk in UPLOAD_DIR."""
    f = db.get(StoredFile, key)
    headers = {"Cache-Control": "public, max-age=31536000, immutable"}   # keys are unique, so never change
    if f:
        return Response(f.data, media_type=f.content_type, headers=headers)
    root = os.path.realpath(settings.upload_dir)
    path = os.path.realpath(os.path.join(root, key))
    if path.startswith(root + os.sep) and os.path.isfile(path):
        return FileResponse(path, headers=headers)
    raise HTTPException(404, "Photo not found")


@app.get("/health", tags=["System"])
def health():
    return {
        "ok": True,
        "ai": settings.llm_provider if get_llm() else None,
        "email": bool(settings.smtp_host and settings.smtp_from),
        "whatsapp": bool(settings.whatsapp_token and settings.whatsapp_phone_number_id),
        "online_store": bool(settings.store_api_base),
    }
