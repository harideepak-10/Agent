"""Property Readiness API.

Run:  uvicorn app.main:app --reload --port 8010
Docs: http://localhost:8010/docs      Inspection form: http://localhost:8010/inspect
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from .catalog import seed_catalog
from .config import settings
from .db import Base, SessionLocal, engine
from .llm import get_llm
from .routers import catalog, findings, inspections, properties, purchasing, vendor_portal, vendors

logging.basicConfig(level=logging.INFO)
WEB = Path(__file__).resolve().parent / "web"


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed_catalog(db)
    os.makedirs(settings.upload_dir, exist_ok=True)
    yield


app = FastAPI(
    title="Property Readiness API",
    version="1.0.0",
    description=(
        "Inspect a property → AI works out what's missing → purchase requests (approved by your team) go to a "
        "vendor by email/WhatsApp or to an online store → track to delivery and installation.\n\n"
        "Send your key in the `X-API-Key` header."
    ),
    lifespan=lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_methods=["*"], allow_headers=["*"])

for r in (properties.router, catalog.router, inspections.router, findings.router, vendors.router,
          purchasing.router, purchasing.webhooks, vendor_portal.router):
    app.include_router(r)

os.makedirs(settings.upload_dir, exist_ok=True)
app.mount("/media", StaticFiles(directory=settings.upload_dir), name="media")


@app.get("/health", tags=["System"])
def health():
    return {
        "ok": True,
        "ai": settings.llm_provider if get_llm() else None,
        "email": bool(settings.smtp_host and settings.smtp_from),
        "whatsapp": bool(settings.whatsapp_token and settings.whatsapp_phone_number_id),
        "online_store": bool(settings.store_api_base),
        "auth": bool(settings.api_keys),
    }


@app.get("/inspect", response_class=HTMLResponse, include_in_schema=False)
def inspection_form():
    return HTMLResponse((WEB / "inspect.html").read_text(encoding="utf-8"))
