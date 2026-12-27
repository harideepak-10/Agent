"""Short-lived, owner-scoped Browserless cart operations.

Only a specifically authorized administrator can receive a private live URL.
The job holds the original browser connection while the person manually signs
in. No password, OTP, cookie value or live URL is stored in the database/logs.
This in-memory registry is intended for the project's single API worker.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
import time
from urllib.parse import urlparse
from uuid import uuid4

from ..config import settings
from .amazon_browser import AmazonAuthenticationRequired, AmazonBrowserError, add_approved_items_to_cart

logger = logging.getLogger(__name__)
TERMINAL = {"COMPLETE", "FAILED", "CANCELLED"}
_JOBS: dict[str, "CartJob"] = {}
MAX_JOBS = 30
RESULT_TTL = 300


@dataclass
class CartJob:
    owner: int
    request_id: int
    items: list[dict] = field(repr=False)
    id: str = field(default_factory=lambda: uuid4().hex)
    status: str = "CONNECTING"
    message: str = "Connecting to the saved Amazon profile…"
    live_url: str | None = field(default=None, repr=False)
    cookie_count: int | None = None
    result: dict | None = field(default=None, repr=False)
    updated_at: float = field(default_factory=time.monotonic, repr=False)
    task: asyncio.Task | None = field(default=None, repr=False)

    def set_stage(self, status: str, message: str, live_url: str | None = None):
        self.status = status
        self.message = message
        self.live_url = live_url
        self.updated_at = time.monotonic()

    def public(self) -> dict:
        # Only called for the initiating authenticated user, by the API router.
        return {"job_id": self.id, "status": self.status, "message": self.message,
                "live_url": self.live_url, "restored_cookie_count": self.cookie_count,
                "result": self.result}


def _prune():
    now = time.monotonic()
    for key, job in list(_JOBS.items()):
        if job.status in TERMINAL and now - job.updated_at > RESULT_TTL:
            del _JOBS[key]
    completed = sorted((job for job in _JOBS.values() if job.status in TERMINAL),
                       key=lambda job: job.updated_at)
    while len(_JOBS) >= MAX_JOBS and completed:
        _JOBS.pop(completed.pop(0).id, None)


def lookup(job_id: str, owner: int, request_id: int) -> CartJob | None:
    _prune()
    job = _JOBS.get(job_id)
    return job if job and job.owner == owner and job.request_id == request_id else None


def _private_browserless_url(url: str) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname or ""
    return (parsed.scheme == "https" and not parsed.username and not parsed.password
            and (host == "browserless.io" or host.endswith(".browserless.io")))


async def _recover_login(job, context, page, domain, cookie_count, reason, started_at):
    # Reserve some of the configured browser session for re-checking login and cart actions.
    # The remote service may further cap the live link lifetime.
    limit_s = max(30_000, min(int(settings.browserless_session_timeout_ms), 300_000)) / 1000
    remaining_ms = int((limit_s - (time.monotonic() - started_at) - 20) * 1000)
    if remaining_ms < 10_000:
        raise AmazonBrowserError("The Browserless session has too little time left for a manual sign-in. Try once more.")
    live_timeout = min(75_000, remaining_ms)
    job.cookie_count = cookie_count
    cdp = await context.new_cdp_session(page)
    data = await cdp.send("Browserless.liveURL", {
        "timeout": live_timeout,
        "interactable": True,
        "instructions": (
            "Sign in to the intended Amazon.in purchasing account, or complete any Amazon verification manually. "
            "Do not open checkout or buy anything. Select Done only when signed in. "
            "The approved cart operation will resume in this same session and refresh the dedicated saved profile."
        ),
    })
    link = data.get("liveURL")
    live_id = data.get("liveURLId")
    if data.get("error") or not isinstance(link, str) or not live_id or not _private_browserless_url(link):
        raise AmazonBrowserError("Browserless could not create a safe private sign-in link.")

    completion = asyncio.get_running_loop().create_future()

    def on_complete(event):
        if event.get("liveURLId") != live_id or event.get("reason") == "viewerDisconnected":
            return
        if not completion.done():
            completion.set_result(event.get("reason"))

    cdp.on("Browserless.liveComplete", on_complete)
    try:
        job.set_stage("WAITING_FOR_LOGIN",
                      reason + " Open the private Amazon session, "
                      "sign in manually if required, and choose Done. The cart will resume automatically.", link)
        # Use the provider's applied lifetime when present. Never wait beyond the
        # configured limit. A completed/closed/timed-out viewer is not proof of login.
        applied = data.get("timeout")
        wait_seconds = min(live_timeout, applied) / 1000 if isinstance(applied, (int, float)) and applied > 0 else live_timeout / 1000
        try:
            outcome = await asyncio.wait_for(completion, timeout=wait_seconds + 2)
        except asyncio.TimeoutError:
            raise AmazonBrowserError("The private login link expired; no cart action was attempted.") from None
        if outcome != "userDone":
            raise AmazonBrowserError("The private login session ended without Done; no cart action was attempted.")
        job.set_stage("VERIFYING", "Checking Amazon login before adding approved items…")
    finally:
        job.live_url = None
        try:
            cdp.remove_listener("Browserless.liveComplete", on_complete)
        except Exception:
            pass


async def _run(job, allow_handoff, before_mutation):
    async def recover(context, page, domain, cookie_count, reason, started_at):
        await _recover_login(job, context, page, domain, cookie_count, reason, started_at)

    async def check_approval():
        job.set_stage("VERIFYING", "Login confirmed. Checking the approved request and Amazon cart…")
        await before_mutation()

    def authenticating():
        job.set_stage("AUTHENTICATING", "Signing in to Amazon with the configured purchasing account…")

    try:
        job.result = await add_approved_items_to_cart(
            job.items, recover_auth=recover if allow_handoff else None,
            before_mutation=check_approval, on_authenticating=authenticating,
        )
        job.set_stage("COMPLETE", job.result["message"])
    except asyncio.CancelledError:
        job.set_stage("CANCELLED", "Cart session cancelled. Review the cart before retrying.")
        raise
    except AmazonAuthenticationRequired as exc:
        if not allow_handoff:
            job.set_stage("FAILED", "Amazon authentication could not be confirmed. The private login session is available only to the designated purchasing administrator (BROWSERLESS_LIVE_LOGIN_EMAIL or ADMIN_EMAIL).")
        else:
            job.set_stage("FAILED", str(exc))
    except AmazonBrowserError as exc:
        job.set_stage("FAILED", str(exc))
    except Exception as exc:
        logger.warning("Amazon cart job failed (%s).", type(exc).__name__)
        job.set_stage("FAILED", "Amazon cart preparation stopped unexpectedly. Review the cart before retrying.")
    finally:
        job.live_url = None


def start(owner: int, request_id: int, items: list[dict], *, allow_handoff: bool, before_mutation) -> CartJob:
    _prune()
    for job in _JOBS.values():
        # A cancelling task may still be closing its browser. Do not let a second
        # operation begin against the same shared profile until cleanup finishes.
        active = job.task is not None and not job.task.done()
        if active:
            if job.owner == owner and job.request_id == request_id and job.items == items:
                return job
            raise AmazonBrowserError("Another Amazon cart session is active. Wait for it to finish.")
    job = CartJob(owner=owner, request_id=request_id, items=items)
    _JOBS[job.id] = job
    job.task = asyncio.create_task(_run(job, allow_handoff, before_mutation))
    return job


def cancel(job: CartJob):
    # Only pre-mutation stages can be cancelled. Once cart work has started,
    # wait for verification instead of interrupting a potentially successful add.
    if job.status not in {"CONNECTING", "AUTHENTICATING", "WAITING_FOR_LOGIN"}:
        raise AmazonBrowserError("The cart operation is already verifying or finished. Wait for its result.")
    job.set_stage("CANCELLED", "Cart session cancelled; no cart action was attempted.")
    if job.task and not job.task.done():
        job.task.cancel()
