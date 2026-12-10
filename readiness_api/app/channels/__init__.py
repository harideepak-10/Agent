
"""Outbound messages to vendors: email (SMTP) and WhatsApp (Meta Cloud API)."""
from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from pathlib import Path

import httpx

from ..config import settings

log = logging.getLogger(__name__)


class ChannelError(RuntimeError):
    pass


def send_email(
    to: str,
    subject: str,
    body: str,
    attachments: list[tuple[str, bytes, str]] | None = None,
) -> None:
    if not (settings.smtp_host and settings.smtp_from):
        raise ChannelError("Email is not configured (SMTP_HOST / SMTP_FROM)")
    if not to:
        raise ChannelError("Vendor has no email address")

    msg = EmailMessage()
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)

    for filename, content, content_type in attachments or []:
        maintype, _, subtype = content_type.partition("/")
        msg.add_attachment(
            content,
            maintype=maintype or "application",
            subtype=subtype or "octet-stream",
            filename=Path(filename).name,
        )

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as s:
            if settings.smtp_use_tls:
                s.starttls()
            if settings.smtp_user:
                s.login(settings.smtp_user, settings.smtp_password)
            s.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise ChannelError(f"Email failed: {exc}") from exc


def send_whatsapp(to: str, text: str, template_params: list[str]) -> None:
    if not (settings.whatsapp_token and settings.whatsapp_phone_number_id):
        raise ChannelError(
            "WhatsApp is not configured (WHATSAPP_TOKEN / WHATSAPP_PHONE_NUMBER_ID)"
        )
    if not to:
        raise ChannelError("Vendor has no WhatsApp number")

    number = to.replace("+", "").replace(" ", "").replace("-", "")
    url = (
        f"https://graph.facebook.com/{settings.whatsapp_api_version}/"
        f"{settings.whatsapp_phone_number_id}/messages"
    )

    if settings.whatsapp_template:
        payload = {
            "messaging_product": "whatsapp",
            "to": number,
            "type": "template",
            "template": {
                "name": settings.whatsapp_template,
                "language": {"code": settings.whatsapp_template_lang},
                "components": [{
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": p} for p in template_params
                    ],
                }],
            },
        }
    else:
        payload = {
            "messaging_product": "whatsapp",
            "to": number,
            "type": "text",
            "text": {"body": text[:4000]},
        }

    try:
        r = httpx.post(
            url,
            json=payload,
            headers={"Authorization": f"Bearer {settings.whatsapp_token}"},
            timeout=20,
        )
    except httpx.HTTPError as exc:
        raise ChannelError(f"WhatsApp failed: {exc}") from exc

    if r.status_code >= 300:
        raise ChannelError(f"WhatsApp failed ({r.status_code}): {r.text[:300]}")
