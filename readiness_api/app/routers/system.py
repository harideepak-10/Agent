"""Which outside services the agent can use right now, and a way to test each one (admins only)."""
from __future__ import annotations

import re
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..channels import ChannelError, send_email, send_whatsapp
from ..config import settings
from ..db import get_db
from ..deps import admin_only
from ..llm import AnthropicClient, get_llm
from ..models import User

router = APIRouter(prefix="/system", tags=["System"])


class Connection(BaseModel):
    key: str
    name: str
    does: str
    status: str                      # on | partial | off
    note: Optional[str] = None
    missing: list[str] = []          # environment variables still to add
    test: Optional[str] = None       # "email" / "phone" = the test needs an address, "none" = no input


def _missing(*names: str) -> list[str]:
    return [n for n in names if not getattr(settings, n.lower(), "")]


def connections() -> list[Connection]:
    llm = get_llm()
    provider = settings.llm_provider.lower()
    ai_missing = [] if llm else (["GROQ_API_KEY"] if provider == "groq"
                                 else ["LLM_PROVIDER", "ANTHROPIC_API_KEY"] if provider == "none" else ["ANTHROPIC_API_KEY"])
    ai_note = (f"Using {provider} ({settings.anthropic_model if provider == 'anthropic' else settings.groq_model})." if llm
               else "Switched off: set LLM_PROVIDER to anthropic." if provider == "none" else None)

    local_url = any(h in settings.public_base_url for h in ("localhost", "127.0.0.1"))
    email_missing = _missing("SMTP_HOST", "SMTP_FROM") + ([] if settings.smtp_user else ["SMTP_USER"]) \
        + ([] if settings.smtp_password else ["SMTP_PASSWORD"])
    wa_core = _missing("WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID")
    wa_template = _missing("WHATSAPP_TEMPLATE")

    return [
        Connection(key="ai", name="AI analysis", test="none",
                   does="Reads the inspector's notes, adds items the checklist misses (like a torn curtain) and writes a short summary.",
                   status="on" if llm else "off", missing=ai_missing, note=ai_note),
        Connection(key="prices", name="Amazon and Flipkart prices", test=None,
                   does="Checks online prices for each item when a buying plan is approved.",
                   status="on" if isinstance(llm, AnthropicClient) else "off",
                   missing=[] if isinstance(llm, AnthropicClient) else ["ANTHROPIC_API_KEY"],
                   note=None if isinstance(llm, AnthropicClient) else "Needs the Anthropic key (Groq can't search the web)."),
        Connection(key="email", name="Email to vendors", test="email",
                   does="Sends vendors the item list and their private link to reply.",
                   status="on" if not _missing("SMTP_HOST", "SMTP_FROM") else "off", missing=email_missing,
                   note=f"Sending from {settings.smtp_from} via {settings.smtp_host}:{settings.smtp_port}." if settings.smtp_host and settings.smtp_from else None),
        Connection(key="whatsapp", name="WhatsApp to vendors", test="phone",
                   does="Sends vendors their private link on WhatsApp.",
                   status="off" if wa_core else "partial" if wa_template else "on", missing=wa_core + wa_template,
                   note="Add an approved template (WHATSAPP_TEMPLATE) so the first message to a vendor can be delivered." if not wa_core and wa_template else None),
        Connection(key="tracking", name="Courier tracking", test="none",
                   does="Follows courier tracking numbers (Blue Dart, Delhivery, Ekart…) and marks orders dispatched or delivered.",
                   status="on" if settings.aftership_api_key else "off", missing=_missing("AFTERSHIP_API_KEY"),
                   note=f"Checks every {max(settings.tracking_refresh_minutes, 10)} minutes." if settings.aftership_api_key else None),
        Connection(key="links", name="Vendor links", test=None,
                   does="The address vendors open to reply. It must be the API's public address.",
                   status="partial" if local_url else "on", missing=["PUBLIC_BASE_URL"] if local_url else [],
                   note=f"Links start with {settings.public_base_url}" + (" (only works on this computer)." if local_url else ".")),
    ]


@router.get("/connections", response_model=list[Connection], summary="What the agent can use right now")
def list_connections(_: User = Depends(admin_only)):
    return connections()


class AgentSwitchIn(BaseModel):
    enabled: bool


@router.get("/agents/tracking", summary="Read the product-tracking agent switch")
def get_tracking_agent(_: User = Depends(admin_only), db: Session = Depends(get_db)):
    from ..services.tracking import agent_enabled
    return {"key": "product_tracking", "enabled": agent_enabled(db),
            "configured": bool(settings.aftership_api_key),
            "automatic_interval_minutes": max(settings.tracking_refresh_minutes, 10)}


@router.patch("/agents/tracking", summary="Turn automatic product tracking on or off")
def update_tracking_agent(body: AgentSwitchIn, _: User = Depends(admin_only), db: Session = Depends(get_db)):
    from ..services.tracking import set_agent_enabled
    enabled = set_agent_enabled(db, body.enabled)
    db.commit()
    return {"key": "product_tracking", "enabled": enabled,
            "configured": bool(settings.aftership_api_key),
            "automatic_interval_minutes": max(settings.tracking_refresh_minutes, 10)}


def _plain(err: str) -> str:
    """Provider errors often carry a JSON body; keep just its message so the admin can read it."""
    m = re.search(r'"message"\s*:\s*"([^"]+)"', err)
    return f"{err.split(':', 1)[0]}: {m.group(1)}" if m else err[:300]


@router.post("/reminders/run", summary="Run the reminder check now instead of waiting for the next one")
def run_reminders(_: User = Depends(admin_only), db: Session = Depends(get_db)):
    from ..services import reminders
    done = reminders.run(db)
    db.commit()
    return done


class TestIn(BaseModel):
    to: Optional[str] = None


@router.post("/connections/{key}/test", summary="Try a connection: sends a test message or makes a test call")
def test_connection(key: str, body: TestIn, user: User = Depends(admin_only)):
    try:
        if key == "ai":
            llm = get_llm()
            if not llm:
                raise HTTPException(400, "AI isn't set up yet. Add the API key first.")
            reply = llm.complete_text("You check that an API connection works.", "Reply with the single word: ready")
            return {"ok": True, "message": f"AI replied: {reply.strip()[:60]}"}
        if key == "email":
            if not body.to:
                raise HTTPException(422, "Enter an email address to send the test to.")
            send_email(body.to, f"Test email from {settings.company_name}",
                       f"Hello,\n\nThis is a test from Property Readiness, sent by {user.name}. "
                       "Vendor emails will arrive like this one.\n")
            return {"ok": True, "message": f"Test email sent to {body.to}. Check the inbox (and spam)."}
        if key == "whatsapp":
            if not body.to:
                raise HTTPException(422, "Enter a WhatsApp number with country code, e.g. +91 98000 00000.")
            send_whatsapp(body.to, f"Test message from {settings.company_name} (Property Readiness).",
                          [user.name, "TEST", settings.public_base_url])
            return {"ok": True, "message": f"Test WhatsApp sent to {body.to}."}
        if key == "tracking":
            if not settings.aftership_api_key:
                raise HTTPException(400, "Courier tracking isn't set up yet. Add the AfterShip key first.")
            r = httpx.get(f"{settings.aftership_base}/couriers", timeout=20,
                          headers={"as-api-key": settings.aftership_api_key})
            if r.status_code >= 400:
                raise HTTPException(400, f"AfterShip refused the key ({r.status_code}). Check AFTERSHIP_API_KEY.")
            return {"ok": True, "message": "AfterShip accepted the key."}
    except ChannelError as e:
        raise HTTPException(400, _plain(str(e)))
    except HTTPException:
        raise
    except Exception as e:  # provider errors (bad key, no credit…) shown to the admin as-is
        raise HTTPException(400, f"Test failed: {str(e)[:300]}")
    raise HTTPException(404, "Nothing to test for this connection")
