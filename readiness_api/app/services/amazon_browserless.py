"""Authorized Amazon.in cart operations through a Browserless authenticated profile.

This service only adds products to the cart and verifies the resulting cart. It never
places an order, submits payment, bypasses CAPTCHAs, or automates account sign-in.
"""
from __future__ import annotations

from urllib.parse import quote, urlparse

from ..config import settings

AMAZON_HOSTS = {"amazon.in", "www.amazon.in"}


class BrowserlessNotConfigured(RuntimeError):
    pass


class AmazonLoginRequired(RuntimeError):
    pass


class AmazonChallengeRequired(RuntimeError):
    pass


def _connection_url() -> str:
    token = str(settings.browserless_api_key or "").strip()
    profile = str(settings.browserless_profile or "").strip()
    region = str(settings.browserless_region or "production-sfo.browserless.io").strip()
    region = region.removeprefix("https://").removeprefix("wss://").rstrip("/")
    if not token:
        raise BrowserlessNotConfigured("BROWSERLESS_API_KEY is missing from the API environment.")
    if not profile:
        raise BrowserlessNotConfigured(
            "BROWSERLESS_PROFILE is missing. Create and save an Amazon.in authenticated profile in Browserless first."
        )
    return f"wss://{region}/?token={quote(token, safe='')}&profile={quote(profile, safe='')}"


def is_configured() -> bool:
    return bool(str(settings.browserless_api_key or "").strip() and str(settings.browserless_profile or "").strip())


def _check_challenge(page) -> None:
    url = (page.url or "").lower()
    if "validatecaptcha" in url or "captcha" in url or "robot-check" in url:
        raise AmazonChallengeRequired(
            "Amazon displayed a security challenge. Complete it manually in the authorized Amazon session, then retry."
        )
    try:
        challenge = page.locator(
            "#captchacharacters, form[action*='validateCaptcha'], input[name='captcha']"
        ).count()
    except Exception:
        challenge = 0
    if challenge:
        raise AmazonChallengeRequired(
            "Amazon displayed a security challenge. Complete it manually in the authorized Amazon session, then retry."
        )


def _require_login(page) -> None:
    _check_challenge(page)
    if "/ap/signin" in (page.url or "").lower():
        raise AmazonLoginRequired(
            "The saved Browserless Amazon profile is not signed in. Re-authenticate it in Browserless Profiles and retry."
        )
    try:
        account_text = page.locator("#nav-link-accountList").inner_text(timeout=5000).strip().lower()
    except Exception:
        account_text = ""
    if not account_text or "sign in" in account_text:
        raise AmazonLoginRequired(
            "Amazon.in is not signed in in the saved Browserless profile. Re-authenticate the profile and retry."
        )


def _open_browser(playwright):
    endpoint = _connection_url()
    return playwright.chromium.connect_over_cdp(endpoint)


def check_amazon_profile() -> dict:
    """Connect to the saved profile and verify Amazon.in login without changing cart state."""
    if not is_configured():
        raise BrowserlessNotConfigured(
            "Set BROWSERLESS_API_KEY and BROWSERLESS_PROFILE in the API environment."
        )
    from playwright.sync_api import sync_playwright

    browser = None
    try:
        with sync_playwright() as playwright:
            browser = _open_browser(playwright)
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.new_page()
            page.goto("https://www.amazon.in/", wait_until="domcontentloaded", timeout=45000)
            _require_login(page)
            return {
                "status": "CONNECTED",
                "authenticated": True,
                "marketplace": "amazon.in",
                "message": "Browserless connected successfully and the saved Amazon.in profile is signed in.",
            }
    finally:
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass


def _find_add_button(page):
    selectors = (
        "#add-to-cart-button",
        "input[name='submit.add-to-cart']",
        "button[name='submit.add-to-cart']",
        "#submit.add-to-cart",
    )
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            if locator.is_visible(timeout=1200) and locator.is_enabled(timeout=1200):
                return locator
        except Exception:
            continue
    return None


def _cart_row(page, asin: str):
    selectors = (
        f"#sc-active-cart .sc-list-item[data-asin='{asin}']",
        f"#sc-active-cart [data-asin='{asin}']",
        f".sc-list-item[data-asin='{asin}']",
    )
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            if locator.count() and locator.is_visible():
                return locator
        except Exception:
            continue
    return None


def _set_and_read_quantity(row, asin: str, target: int, page) -> tuple[int | None, str | None]:
    """Set the cart row to the requested absolute quantity, reload, then read it back."""
    try:
        dropdown = row.locator("select[name='quantity']").first
        if dropdown.count() and dropdown.is_visible():
            options = dropdown.locator("option").evaluate_all(
                "els => els.map(e => e.value).filter(v => /^\\d+$/.test(v))"
            )
            if str(target) not in options:
                return None, f"Amazon's cart quantity selector does not offer quantity {target}."
            dropdown.select_option(str(target), timeout=10000)
            page.wait_for_timeout(1800)
            page.reload(wait_until="domcontentloaded", timeout=45000)
            row = _cart_row(page, asin)
            if row is None:
                return None, "The product disappeared from the active cart after the quantity update."
            refreshed_dropdown = row.locator("select[name='quantity']").first
            if refreshed_dropdown.count():
                current = refreshed_dropdown.input_value(timeout=3000)
                return int(current), None
    except Exception:
        pass

    try:
        prompt = row.locator(".a-dropdown-prompt").first
        if prompt.count():
            current_text = prompt.inner_text(timeout=3000).strip()
            current = int(current_text)
            if current == target:
                return current, None
            return current, f"Amazon did not expose a usable quantity selector; cart shows {current}, expected {target}."
    except Exception:
        pass
    return None, "Could not read the quantity from the Amazon cart row."


def add_and_verify_cart(items: list[dict]) -> dict:
    """Add approved Amazon.in items via product pages and verify cart ASIN + quantity."""
    if not is_configured():
        raise BrowserlessNotConfigured(
            "Set BROWSERLESS_API_KEY and BROWSERLESS_PROFILE in the API environment before using cloud cart automation."
        )
    if not items:
        raise ValueError("No Amazon products were selected for the cart.")

    from playwright.sync_api import sync_playwright

    results: list[dict] = []
    browser = None
    try:
        with sync_playwright() as playwright:
            browser = _open_browser(playwright)
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.new_page()
            page.set_default_timeout(12000)
            page.goto("https://www.amazon.in/", wait_until="domcontentloaded", timeout=45000)
            _require_login(page)

            for item in items:
                asin = str(item["asin"]).upper()
                quantity = int(item.get("quantity", 1))
                product_url = str(item["product_url"])
                parsed = urlparse(product_url)
                if parsed.scheme != "https" or parsed.hostname not in AMAZON_HOSTS:
                    results.append({"item_name": item["item_name"], "asin": asin, "quantity": quantity,
                                    "status": "FAILED", "message": "Only verified Amazon.in product URLs are allowed."})
                    continue
                if f"/dp/{asin}" not in parsed.path and f"/gp/product/{asin}" not in parsed.path:
                    results.append({"item_name": item["item_name"], "asin": asin, "quantity": quantity,
                                    "status": "FAILED", "message": "Product URL does not match the verified ASIN."})
                    continue

                try:
                    page.goto(product_url, wait_until="domcontentloaded", timeout=45000)
                    _require_login(page)
                    final = urlparse(page.url)
                    if final.hostname not in AMAZON_HOSTS or (f"/dp/{asin}" not in final.path and f"/gp/product/{asin}" not in final.path):
                        raise RuntimeError("Amazon redirected away from the verified product page.")
                    title = ""
                    try:
                        title = page.locator("#productTitle").inner_text(timeout=8000).strip()
                    except Exception:
                        title = ""
                    button = _find_add_button(page)
                    if button is None:
                        raise RuntimeError("Amazon did not show an enabled Add to Cart button; the item may be unavailable or require a product option.")
                    button.click(timeout=15000)
                    page.wait_for_timeout(1400)
                    _check_challenge(page)
                    results.append({"item_name": item["item_name"], "asin": asin, "quantity": quantity,
                                    "title": title[:300], "status": "ADD_ATTEMPTED", "message": "Add to Cart was clicked; final cart verification is pending."})
                except AmazonLoginRequired:
                    raise
                except AmazonChallengeRequired:
                    raise
                except Exception as exc:
                    results.append({"item_name": item["item_name"], "asin": asin, "quantity": quantity,
                                    "status": "FAILED", "message": str(exc)[:500]})

            # Verify only items for which the Add to Cart action was completed.
            page.goto("https://www.amazon.in/gp/cart/view.html", wait_until="domcontentloaded", timeout=45000)
            _require_login(page)
            page.wait_for_timeout(1000)
            verified = 0
            for result in results:
                if result["status"] != "ADD_ATTEMPTED":
                    continue
                row = _cart_row(page, result["asin"])
                if row is None:
                    result["status"] = "FAILED"
                    result["message"] = "The product was not found in the active Amazon cart after adding."
                    continue
                actual, quantity_error = _set_and_read_quantity(row, result["asin"], result["quantity"], page)
                if actual == result["quantity"] and not quantity_error:
                    result["status"] = "ADDED_VERIFIED"
                    result["cart_quantity"] = actual
                    result["message"] = "Product is present in the Amazon cart with the requested quantity."
                    verified += 1
                else:
                    result["status"] = "NEEDS_REVIEW"
                    result["cart_quantity"] = actual
                    result["message"] = quantity_error or "Cart quantity could not be verified."

            failed = len(results) - verified
            overall = "CART_UPDATED" if verified == len(items) else ("PARTIAL" if verified else "NEEDS_REVIEW")
            return {
                "status": overall,
                "marketplace": "amazon.in",
                "verified_count": verified,
                "failed_count": failed,
                "selected_items": results,
                "message": (
                    f"Verified {verified} of {len(items)} products in the Amazon.in cart. "
                    "Review the cart and complete checkout manually; no order or payment was placed."
                ),
                "checkout_required": True,
            }
    finally:
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass
