"""Perform an explicitly requested Amazon India cart handoff in Browserless.

This service only adds approved plan products to the cart. It never checks out,
places an order, enters payment details, or attempts to bypass Amazon challenges.
"""
from __future__ import annotations

from urllib.parse import quote, urlparse

from ..config import settings


class AmazonBrowserError(RuntimeError):
    pass


def _browserless_ws_url() -> str:
    token = settings.browserless_api_key.strip()
    if not token:
        raise AmazonBrowserError("BROWSERLESS_API_KEY is not configured on the API server.")
    profile = settings.browserless_profile.strip()
    if not profile:
        raise AmazonBrowserError("BROWSERLESS_PROFILE is not configured on the API server.")
    region = settings.browserless_region.strip().removeprefix("https://").removeprefix("wss://").rstrip("/")
    return (
        f"wss://{region}?token={quote(token, safe='')}&profile={quote(profile, safe='')}"
        f"&timeout={int(settings.browserless_session_timeout_ms)}"
    )



async def _challenge_present(page) -> bool:
    url = (page.url or "").lower()
    if any(part in url for part in ("/ap/signin", "/errors/validatecaptcha", "/captcha")):
        return True
    for selector in ("#captchacharacters", "form[action*='validateCaptcha']", "input[name='cvf_captcha_input']", "#ap_email"):
        try:
            if await page.locator(selector).count():
                return True
        except Exception:
            continue
    return False


async def _add_one(page, item: dict, domain: str) -> dict:
    asin = str(item["asin"]).upper()
    product_url = str(item["product_url"])
    parsed = urlparse(product_url)
    if parsed.scheme != "https" or parsed.hostname not in (domain, f"www.{domain}"):
        raise AmazonBrowserError(f"Refusing non-{domain} product URL for ASIN {asin}.")
    if f"/dp/{asin}" not in parsed.path and f"/gp/product/{asin}" not in parsed.path:
        raise AmazonBrowserError(f"Product URL does not match ASIN {asin}.")

    await page.goto(product_url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(1200)
    if await _challenge_present(page):
        return {"asin": asin, "item_name": item["item_name"], "quantity": item["quantity"],
                "status": "MANUAL_ACTION_REQUIRED",
                "message": "Amazon is requesting sign-in or verification. Complete it manually, then retry."}

    quantity = int(item["quantity"])
    quantity_select = page.locator("#quantity")
    try:
        if await quantity_select.count():
            await quantity_select.first.select_option(str(quantity), timeout=5000)
        elif quantity > 1:
            return {"asin": asin, "item_name": item["item_name"], "quantity": quantity,
                    "status": "MANUAL_REVIEW", "message": "Amazon did not expose a quantity selector; item was not added."}
    except Exception:
        return {"asin": asin, "item_name": item["item_name"], "quantity": quantity,
                "status": "MANUAL_REVIEW", "message": "Could not select the requested quantity; item was not added."}

    add_button = page.locator("#add-to-cart-button")
    if not await add_button.count():
        return {"asin": asin, "item_name": item["item_name"], "quantity": quantity,
                "status": "UNAVAILABLE_OR_REVIEW", "message": "Amazon did not show an Add to Cart button."}
    try:
        if not await add_button.first.is_enabled(timeout=5000):
            raise AmazonBrowserError("Add to Cart is disabled on the Amazon product page.")
        await add_button.first.click(timeout=10000)
        await page.wait_for_timeout(1800)
    except Exception as exc:
        return {"asin": asin, "item_name": item["item_name"], "quantity": quantity,
                "status": "ADD_FAILED", "message": f"Could not click Add to Cart: {str(exc)[:240]}"}

    return {"asin": asin, "item_name": item["item_name"], "quantity": quantity,
            "status": "ADD_ATTEMPTED", "message": "Add to Cart was clicked; cart verification is pending."}


async def _verify_cart(page, items: list[dict], domain: str) -> list[dict]:
    await page.goto(f"https://www.{domain}/gp/cart/view.html", wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(1200)
    if await _challenge_present(page):
        return [{"asin": item["asin"], "item_name": item["item_name"], "quantity": item["quantity"],
                 "status": "MANUAL_ACTION_REQUIRED", "message": "Amazon requires manual sign-in or verification before cart contents can be checked."}
                for item in items]

    results = []
    for item in items:
        asin = item["asin"]
        row = page.locator(f"[data-asin='{asin}']")
        try:
            count = await row.count()
        except Exception:
            count = 0
        if not count:
            results.append({"asin": asin, "item_name": item["item_name"], "quantity": item["quantity"],
                            "status": "NOT_VERIFIED", "message": "This ASIN was not found in the visible Amazon cart."})
            continue

        actual_qty = None
        try:
            qty_control = row.first.locator("select[name='quantity'], input[name='quantity'], input[data-a-id='quantity']")
            if await qty_control.count():
                tag = await qty_control.first.evaluate("el => el.tagName.toLowerCase()")
                actual_qty = (await qty_control.first.input_value()) if tag == "select" else await qty_control.first.get_attribute("value")
        except Exception:
            actual_qty = None
        if actual_qty is None or not str(actual_qty).isdigit():
            status = "PRESENT_QUANTITY_UNVERIFIED"
            message = "ASIN is visible in the cart, but its quantity could not be confirmed. Review manually."
        elif int(actual_qty) != int(item["quantity"]):
            status = "QUANTITY_MISMATCH"
            message = f"Cart shows quantity {actual_qty}; requested {item['quantity']}. Review manually."
        else:
            status = "VERIFIED_IN_CART"
            message = "ASIN and requested quantity are present in the Amazon cart. Review seller and price before checkout."
        results.append({"asin": asin, "item_name": item["item_name"], "quantity": item["quantity"],
                        "cart_quantity": int(actual_qty) if actual_qty and str(actual_qty).isdigit() else None,
                        "status": status, "message": message})
    return results


async def add_approved_items_to_cart(items: list[dict], amazon_domain: str = "amazon.in") -> dict:
    """Add only supplied, approved Amazon plan items, then inspect the cart."""
    if not settings.browserless_api_key or not settings.browserless_profile:
        raise AmazonBrowserError(
            "Amazon browser automation is not configured. Set BROWSERLESS_API_KEY and "
            "BROWSERLESS_PROFILE on the API server."
        )
    if amazon_domain != "amazon.in":
        raise AmazonBrowserError("The authenticated Browserless profile is configured for Amazon India only.")

    from playwright.async_api import async_playwright

    browser = None
    outcomes: list[dict] = []
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.connect_over_cdp(_browserless_ws_url(), timeout=30000)
            contexts = browser.contexts
            if not contexts:
                raise AmazonBrowserError("Browserless opened without its authenticated browser context.")
            context = contexts[0]  # Required: this context receives the saved Browserless profile.
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(f"https://www.{amazon_domain}/", wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(800)
            if await _challenge_present(page):
                raise AmazonBrowserError(
                    "Amazon is requesting sign-in or verification. Refresh the Browserless profile manually, then retry."
                )
            try:
                account_label = (await page.locator("#nav-link-accountList").inner_text(timeout=5000)).casefold()
            except Exception:
                account_label = ""
            if "sign in" in account_label or "hello, sign" in account_label or not account_label:
                raise AmazonBrowserError(
                    "The saved Amazon profile does not appear to be signed in. Refresh the amazon-in profile, then retry."
                )

            for item in items:
                result = await _add_one(page, item, amazon_domain)
                outcomes.append(result)
                if result["status"] != "ADD_ATTEMPTED":
                    # Stop on challenge, unavailable item, or an uncertain add operation.
                    break

            attempted = [item for item in outcomes if item["status"] == "ADD_ATTEMPTED"]
            if attempted:
                verified = await _verify_cart(page, attempted, amazon_domain)
                by_asin = {item["asin"]: item for item in verified}
                outcomes = [by_asin.get(item["asin"], item) for item in outcomes]

            verified_count = sum(1 for item in outcomes if item["status"] == "VERIFIED_IN_CART")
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
        raise AmazonBrowserError(f"Browserless Amazon cart automation failed: {str(exc)[:500]}") from exc
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
