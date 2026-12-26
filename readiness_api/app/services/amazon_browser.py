"""Add approved Amazon India items to an authenticated Browserless cart.

This service stops before checkout/payment. It never bypasses sign-in, MFA,
CAPTCHA, or other Amazon security challenges.
"""
from __future__ import annotations

import logging
from urllib.parse import quote, urlparse

from ..config import settings

logger = logging.getLogger(__name__)


class AmazonBrowserError(RuntimeError):
    """A safe, user-facing Amazon browser automation error."""


def _browserless_ws_url() -> str:
    token = settings.browserless_api_key.strip()
    if not token:
        raise AmazonBrowserError("BROWSERLESS_API_KEY is not configured on the API server.")

    profile = settings.browserless_profile.strip()
    if not profile:
        raise AmazonBrowserError("BROWSERLESS_PROFILE is not configured on the API server.")

    region = (
        settings.browserless_region.strip()
        .removeprefix("https://")
        .removeprefix("wss://")
        .strip("/")
    )
    if not region or "/" in region:
        raise AmazonBrowserError("BROWSERLESS_REGION must be a Browserless host, such as production-sfo.browserless.io.")

    timeout_ms = max(30_000, min(int(settings.browserless_session_timeout_ms), 300_000))
    # Browserless authenticated profiles are selected by their saved profile NAME.
    # CDP uses the root endpoint; /playwright is the native Playwright protocol.
    return (
        f"wss://{region}/?token={quote(token, safe='')}"
        f"&profile={quote(profile, safe='')}&timeout={timeout_ms}"
    )


async def _visible(page, selector: str) -> bool:
    try:
        locator = page.locator(selector).first
        return await locator.count() > 0 and await locator.is_visible(timeout=1500)
    except Exception:
        return False


async def _challenge_present(page) -> bool:
    """Only treat visible challenge controls or challenge URLs as a challenge."""
    url = (page.url or "").lower()
    if any(part in url for part in ("/ap/signin", "/errors/validatecaptcha", "/captcha")):
        return True

    challenge_selectors = (
        "#captchacharacters",
        "form[action*='validateCaptcha']",
        "input[name='cvf_captcha_input']",
        "#ap_email",
    )
    for selector in challenge_selectors:
        if await _visible(page, selector):
            return True
    return False


async def _account_label(page) -> str:
    try:
        return (await page.locator("#nav-link-accountList").inner_text(timeout=4000)).strip()
    except Exception:
        return ""


def _classify_account_label(label: str) -> str:
    """Return signed_in, signed_out, or unknown; missing text is NOT signed out."""
    normalized = " ".join((label or "").casefold().split())
    if not normalized:
        return "unknown"
    if "sign in" in normalized or "hello, sign" in normalized:
        return "signed_out"
    if "hello" in normalized:
        return "signed_in"
    return "unknown"


async def _ensure_authenticated(page, domain: str) -> None:
    await page.goto(f"https://www.{domain}/", wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(1200)

    if await _challenge_present(page):
        raise AmazonBrowserError(
            "Amazon is requesting sign-in or verification. Complete it manually in the Browserless "
            "profile, save the profile again, and retry."
        )

    label = await _account_label(page)
    state = _classify_account_label(label)
    if state == "signed_in":
        logger.info("Amazon profile authentication check passed (account greeting visible).")
        return
    if state == "signed_out":
        logger.warning("Amazon profile authentication check failed (sign-in prompt visible).")
        raise AmazonBrowserError(
            "The saved Amazon profile is signed out. Sign in to Amazon.in in the Browserless "
            "profile, save it again, and retry."
        )

    # A missing/changed header selector is inconclusive. Check Amazon's account page
    # rather than incorrectly declaring the profile signed out.
    await page.goto(f"https://www.{domain}/gp/your-account", wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(1000)
    if await _challenge_present(page):
        raise AmazonBrowserError(
            "Amazon requires sign-in or verification before the saved profile can be used. "
            "Complete it manually and refresh the Browserless profile."
        )

    final_url = (page.url or "").lower()
    title = ""
    try:
        title = (await page.title())[:120]
    except Exception:
        pass

    if "/ap/signin" in final_url or "/ap/cvf" in final_url:
        logger.warning("Amazon authentication check reached a sign-in route.")
        raise AmazonBrowserError(
            "The saved Amazon profile is not authenticated. Sign in to Amazon.in in Browserless, "
            "save the profile, and retry."
        )

    # Positive evidence only: account page marker plus a meaningful account heading.
    account_markers = ("#yourAccount", "#account", "div.a-box-group")
    marker_visible = False
    for selector in account_markers:
        if await _visible(page, selector):
            marker_visible = True
            break

    heading_text = ""
    try:
        heading_text = (await page.locator("h1").first.inner_text(timeout=2000)).casefold()
    except Exception:
        pass

    if marker_visible and ("your account" in heading_text or "your orders" in heading_text):
        logger.info("Amazon profile authentication check passed (account page visible).")
        return

    # Do not log the account label: it can contain the user's name.
    logger.warning(
        "Amazon authentication state inconclusive: url_path=%s title=%r account_label_present=%s",
        urlparse(page.url or "").path[:120],
        title,
        bool(label),
    )
    raise AmazonBrowserError(
        "Amazon's login state could not be confirmed. No cart action was attempted. "
        "Open the Browserless amazon-in profile, confirm Amazon.in is signed in, save the profile, and retry."
    )


async def _add_one(page, item: dict, domain: str) -> dict:
    asin = str(item["asin"]).upper()
    product_url = str(item["product_url"])
    quantity = int(item["quantity"])
    parsed = urlparse(product_url)

    if parsed.scheme != "https" or parsed.hostname not in (domain, f"www.{domain}"):
        raise AmazonBrowserError(f"Refusing non-{domain} product URL for ASIN {asin}.")
    if f"/dp/{asin}" not in parsed.path and f"/gp/product/{asin}" not in parsed.path:
        raise AmazonBrowserError(f"Product URL does not match ASIN {asin}.")

    await page.goto(product_url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(1200)

    if await _challenge_present(page):
        return {
            "asin": asin, "item_name": item["item_name"], "quantity": quantity,
            "status": "MANUAL_ACTION_REQUIRED",
            "message": "Amazon is requesting sign-in or verification. Complete it manually, then retry.",
        }

    quantity_select = page.locator("#quantity")
    try:
        if await quantity_select.count() and await quantity_select.first.is_visible():
            await quantity_select.first.select_option(str(quantity), timeout=5000)
        elif quantity > 1:
            return {
                "asin": asin, "item_name": item["item_name"], "quantity": quantity,
                "status": "MANUAL_REVIEW",
                "message": "Amazon did not expose a quantity selector; item was not added.",
            }
    except Exception:
        return {
            "asin": asin, "item_name": item["item_name"], "quantity": quantity,
            "status": "MANUAL_REVIEW",
            "message": "Could not select the requested quantity; item was not added.",
        }

    add_button = page.locator("#add-to-cart-button")
    if not await add_button.count() or not await add_button.first.is_visible():
        return {
            "asin": asin, "item_name": item["item_name"], "quantity": quantity,
            "status": "UNAVAILABLE_OR_REVIEW",
            "message": "Amazon did not show an Add to Cart button.",
        }

    try:
        if not await add_button.first.is_enabled(timeout=5000):
            raise AmazonBrowserError("Add to Cart is disabled on the Amazon product page.")
        await add_button.first.click(timeout=10000)
        await page.wait_for_timeout(1800)
    except Exception as exc:
        return {
            "asin": asin, "item_name": item["item_name"], "quantity": quantity,
            "status": "ADD_FAILED",
            "message": f"Could not click Add to Cart: {str(exc)[:240]}",
        }

    return {
        "asin": asin, "item_name": item["item_name"], "quantity": quantity,
        "status": "ADD_ATTEMPTED",
        "message": "Add to Cart was clicked; cart verification is pending.",
    }


async def _verify_cart(page, items: list[dict], domain: str) -> list[dict]:
    await page.goto(f"https://www.{domain}/gp/cart/view.html", wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(1200)

    if await _challenge_present(page):
        return [
            {
                "asin": item["asin"], "item_name": item["item_name"], "quantity": item["quantity"],
                "status": "MANUAL_ACTION_REQUIRED",
                "message": "Amazon requires manual sign-in or verification before cart contents can be checked.",
            }
            for item in items
        ]

    results = []
    for item in items:
        asin = str(item["asin"]).upper()
        row = page.locator(f"[data-asin='{asin}']")
        try:
            count = await row.count()
        except Exception:
            count = 0

        if not count:
            results.append({
                "asin": asin, "item_name": item["item_name"], "quantity": item["quantity"],
                "status": "NOT_VERIFIED",
                "message": "This ASIN was not found in the visible Amazon cart.",
            })
            continue

        actual_qty = None
        try:
            qty_control = row.first.locator(
                "select[name='quantity'], input[name='quantity'], input[data-a-id='quantity']"
            )
            if await qty_control.count():
                tag = await qty_control.first.evaluate("el => el.tagName.toLowerCase()")
                actual_qty = (
                    await qty_control.first.input_value()
                    if tag == "select"
                    else await qty_control.first.get_attribute("value")
                )
        except Exception:
            actual_qty = None

        if actual_qty is None or not str(actual_qty).isdigit():
            status = "PRESENT_QUANTITY_UNVERIFIED"
            message = "ASIN is visible in the cart, but its quantity could not be confirmed. Review manually."
            cart_quantity = None
        elif int(actual_qty) != int(item["quantity"]):
            status = "QUANTITY_MISMATCH"
            message = f"Cart shows quantity {actual_qty}; requested {item['quantity']}. Review manually."
            cart_quantity = int(actual_qty)
        else:
            status = "VERIFIED_IN_CART"
            message = "ASIN and requested quantity are present in the Amazon cart. Review seller and price before checkout."
            cart_quantity = int(actual_qty)

        results.append({
            "asin": asin, "item_name": item["item_name"], "quantity": item["quantity"],
            "cart_quantity": cart_quantity, "status": status, "message": message,
        })
    return results


async def add_approved_items_to_cart(items: list[dict], amazon_domain: str = "amazon.in") -> dict:
    """Add only supplied approved items, then verify ASINs and quantities in cart."""
    if not settings.browserless_api_key or not settings.browserless_profile:
        raise AmazonBrowserError(
            "Amazon browser automation is not configured. Set BROWSERLESS_API_KEY and "
            "BROWSERLESS_PROFILE on the API server."
        )
    if amazon_domain != "amazon.in":
        raise AmazonBrowserError("The authenticated Browserless profile is configured for Amazon India only.")
    if not items:
        raise AmazonBrowserError("No approved Amazon items were supplied.")

    from playwright.async_api import async_playwright

    browser = None
    outcomes: list[dict] = []
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.connect_over_cdp(_browserless_ws_url(), timeout=30000)
            contexts = browser.contexts
            if not contexts:
                raise AmazonBrowserError(
                    "Browserless connected but returned no default browser context. "
                    "The saved profile could not be used."
                )

            # Critical: do not create a new context; Browserless hydrates the saved profile
            # into the default context only.
            context = contexts[0]
            page = context.pages[0] if context.pages else await context.new_page()
            logger.info(
                "Browserless CDP connected: default_context_count=%d existing_page_count=%d",
                len(contexts), len(context.pages),
            )

            await _ensure_authenticated(page, amazon_domain)

            for item in items:
                result = await _add_one(page, item, amazon_domain)
                outcomes.append(result)
                if result["status"] != "ADD_ATTEMPTED":
                    break

            attempted = [item for item in outcomes if item["status"] == "ADD_ATTEMPTED"]
            if attempted:
                verified = await _verify_cart(page, attempted, amazon_domain)
                by_asin = {item["asin"]: item for item in verified}
                outcomes = [by_asin.get(item["asin"], item) for item in outcomes]

            verified_count = sum(item["status"] == "VERIFIED_IN_CART" for item in outcomes)
            all_verified = verified_count == len(items)
            return {
                "status": "CART_VERIFIED" if all_verified else "PARTIAL_OR_REVIEW_REQUIRED",
                "marketplace": amazon_domain,
                "cart_url": f"https://www.{amazon_domain}/gp/cart/view.html" if verified_count else None,
                "selected_items": outcomes,
                "verified_count": verified_count,
                "requested_count": len(items),
                "message": (
                    "All requested Amazon items were found in the cart. Review the cart and complete checkout manually."
                    if all_verified else
                    "Some or all items could not be verified in the cart. Review the item results; no checkout or payment was performed."
                ),
            }
    except AmazonBrowserError:
        raise
    except Exception as exc:
        # Do not include the WebSocket URL, token, cookies, or profile contents in logs/errors.
        logger.exception("Browserless Amazon cart automation failed (%s).", type(exc).__name__)
        safe_message = str(exc).split("token=")[0][:300]
        raise AmazonBrowserError(
            f"Browserless Amazon cart automation failed ({type(exc).__name__}). "
            f"Check API logs for the diagnostic event. {safe_message}"
        ) from exc
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                logger.debug("Browserless browser close raised an exception.", exc_info=True)
