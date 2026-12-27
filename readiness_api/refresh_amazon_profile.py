"""Manually refresh the configured Amazon profile, then verify a fresh restore.

Use --check for a read-only test of the existing saved profile. The only secret
printed is the private Live URL during an explicitly requested refresh.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from app.config import settings
from app.services.amazon_browser import (
    AmazonBrowserError,
    _browserless_ws_url,
    _ensure_authenticated,
    _profile_cookie_count,
)
from playwright.async_api import async_playwright


async def _default_page(browser):
    if not browser.contexts:
        raise AmazonBrowserError("Browserless returned no default browser context.")
    context = browser.contexts[0]
    page = context.pages[0] if context.pages else await context.new_page()
    return context, page


async def _wait_for_manual_login(context, page):
    cdp = await context.new_cdp_session(page)
    result = await cdp.send("Browserless.liveURL", {
        "timeout": 60000,
        "interactable": True,
        "instructions": "Sign in to Amazon India manually, complete any verification, then choose Done.",
    })
    if result.get("error") or not result.get("liveURL") or not result.get("liveURLId"):
        raise AmazonBrowserError("Browserless could not create the manual login link.")

    completion = asyncio.get_running_loop().create_future()
    live_id = result["liveURLId"]

    def on_complete(event):
        if event.get("liveURLId") != live_id or event.get("reason") == "viewerDisconnected":
            return
        if not completion.done():
            completion.set_result(event.get("reason"))

    cdp.on("Browserless.liveComplete", on_complete)
    try:
        print("\nOpen this private URL and finish the login, then choose Done:")
        print(result["liveURL"], flush=True)
        print("Do not share the URL.", flush=True)
        reason = await asyncio.wait_for(completion, timeout=70)
        if reason != "userDone":
            raise AmazonBrowserError("Manual login did not finish with Done; profile was not changed.")
        # The viewer's Done button does not prove authentication.
        await _ensure_authenticated(page, "amazon.in")
        print("Amazon authentication confirmed. Saving the existing profile…", flush=True)
        saved = await cdp.send("Browserless.refreshProfile", {"name": settings.browserless_profile.strip()})
        if not saved.get("ok"):
            raise AmazonBrowserError("Browserless rejected the profile refresh.")
        print("Profile saved. Checking it through a NEW browser connection…", flush=True)
    except asyncio.TimeoutError:
        raise AmazonBrowserError("Manual login timed out; profile was not changed.") from None
    finally:
        cdp.remove_listener("Browserless.liveComplete", on_complete)


async def _verify_restored_profile(playwright, endpoint):
    browser = await playwright.chromium.connect_over_cdp(endpoint, timeout=30000)
    try:
        context, page = await _default_page(browser)
        count = await _profile_cookie_count(context)
        print(f"Restored Amazon cookie count: {count} (not proof of login).", flush=True)
        await _ensure_authenticated(page, "amazon.in")
    finally:
        await browser.close()


async def main(check_only=False):
    endpoint = _browserless_ws_url()
    async with async_playwright() as playwright:
        if not check_only:
            browser = await playwright.chromium.connect_over_cdp(endpoint, timeout=30000)
            try:
                context, page = await _default_page(browser)
                await page.goto("https://www.amazon.in/", wait_until="domcontentloaded", timeout=45000)
                await _wait_for_manual_login(context, page)
            finally:
                await browser.close()
        await _verify_restored_profile(playwright, endpoint)
        print("SUCCESS: a fresh connection restored an authenticated Amazon.in session.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check an existing profile without modifying it or the cart.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(main(args.check))
    except AmazonBrowserError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
    except Exception as error:
        # Playwright connection errors can embed the token/endpoint in their text.
        print(f"ERROR: Browserless profile operation failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
