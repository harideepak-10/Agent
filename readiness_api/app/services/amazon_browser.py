"""Add approved Amazon India items to an authenticated Browserless cart.

This service stops before checkout/payment. It never bypasses sign-in, MFA,
CAPTCHA, or other Amazon security challenges.
"""
from __future__ import annotations

import logging
import time
import re
from urllib.parse import quote, urlparse, urljoin

from ..config import settings

logger = logging.getLogger(__name__)


class AmazonBrowserError(RuntimeError):
    """A safe, user-facing Amazon browser automation error."""


class AmazonAuthenticationRequired(AmazonBrowserError):
    """The page is on Amazon but authenticated account state is not confirmed."""


_profile_busy = False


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
    path = urlparse(page.url or "").path.lower()
    if path.startswith(("/ap/", "/ax/")) or any(part in path for part in ("/errors/validatecaptcha", "/captcha", "/robot-check")):
        return True

    challenge_selectors = (
        "#captchacharacters",
        "form[action*='validateCaptcha']",
        "input[name='cvf_captcha_input']",
        "#ap_email",
        "#ap_password",
        "#auth-mfa-otpcode",
        "input[autocomplete='one-time-code']",
        "input[name='otpCode']",
        "#approvalPollingPage",
    )
    for selector in challenge_selectors:
        if await _visible(page, selector):
            return True
    return False


async def _account_label(page) -> str:
    # Prefer the actual greeting, not the enclosing menu which may also contain
    # unrelated sign-in links (e.g. switch accounts). Ignore hidden elements.
    for selector in ("#nav-link-accountList-nav-line-1", "#nav-logobar-greeting", "#nav-link-accountList", "#nav-flyout-ya-signin"):
        try:
            locator = page.locator(selector).first
            if await locator.count() and await locator.is_visible():
                label = (await locator.inner_text(timeout=4000)).strip()
                if label:
                    return label
        except Exception:
            continue
    return ""


def _classify_account_label(label: str) -> str:
    """A named greeting is positive evidence; 'Hello, sign in' is not."""
    normalized = " ".join((label or "").casefold().split())
    if re.search(r"\bsign[ -]?in\b", normalized):
        return "signed_out"
    if re.match(r"^hello[, ]+\S", normalized):
        greeting = re.sub(r"^hello[, ]+", "", normalized)
        greeting = re.sub(r"\s*account\s*&\s*lists.*$", "", greeting).strip()
        if greeting and greeting not in {"guest", "customer", "there"}:
            return "signed_in"
    return "unknown"


def _on_amazon(page, domain: str) -> bool:
    return _safe_amazon_origin(page.url or "", domain)


def _safe_amazon_origin(url: str, domain: str) -> bool:
    """Never send credentials to a different host or insecure origin."""
    try:
        parsed = urlparse(url)
        return (
            parsed.scheme == "https"
            and parsed.hostname in (domain, f"www.{domain}")
            and parsed.port in (None, 443)
            and not parsed.username and not parsed.password
        )
    except ValueError:
        return False


def _safe_auth_url(url: str, domain: str, allowed_paths: tuple[str, ...]) -> bool:
    return _safe_amazon_origin(url, domain) and urlparse(url).path.rstrip("/") in allowed_paths


def _normal_auth_page(url: str, domain: str) -> bool:
    if not _safe_amazon_origin(url, domain):
        return False
    path = urlparse(url).path.lower()
    return path.startswith(("/ap/", "/ax/")) and not any(
        part in path for part in ("register", "forgot", "reset", "captcha", "challenge", "verify", "/cvf", "/mfa", "/approval")
    )


def _safe_signin_url(url: str, domain: str) -> bool:
    # The current unified Amazon sign-in flow collects an identifier through
    # /ax/claim and can serve the next normal login form at /ax/get.
    return _safe_auth_url(url, domain, ("/ap/signin", "/ax/claim", "/ax/get"))


async def _login_verification_required(page, domain: str) -> bool:
    """Distinguish a normal sign-in form from a security challenge."""
    path = urlparse(page.url or "").path.lower()
    if any(part in path for part in ("captcha", "robot-check", "/ap/cvf", "/ap/mfa", "/ap/challenge", "/ap/verify", "/ap/approval", "/ap/forgotpassword", "/ax/challenge", "/ax/verify")):
        return True
    return any([
        await _visible(page, selector) for selector in (
            "#captchacharacters", "form[action*='validateCaptcha']",
            "input[name='cvf_captcha_input']", "#auth-mfa-otpcode",
            "input[name='otpCode']", "input[autocomplete='one-time-code']",
            "#cvf-input-code", "#auth-captcha-image", "#auth-captcha-guess",
            "input[name='code']", "#approvalPollingPage",
        )
    ])


async def _visible_control(page, selectors):
    for selector in selectors:
        locator = page.locator(selector).first
        if await locator.count() and await locator.is_visible():
            return locator
    return None


async def _open_signin(page, domain: str) -> None:
    """Follow Amazon's own sign-in link, preserving its normal return parameters."""
    if _safe_signin_url(page.url or "", domain):
        return
    if not _on_amazon(page, domain) or await _login_verification_required(page, domain):
        raise AmazonAuthenticationRequired("Amazon requires manual sign-in or security verification.")
    account = page.locator("#nav-link-accountList").first
    if await account.count() and await account.is_visible():
        # Some layouts only show the sign-in link when the account menu opens.
        try:
            await account.hover(timeout=2000)
        except Exception:
            pass
    selectors = ("#nav-link-accountList", "#nav-flyout-ya-signin a", "#nav-link-accountList a", "a[href*='/ap/signin']")
    for selector in selectors:
        locator = page.locator(selector)
        for index in range(min(await locator.count(), 12)):
            link = locator.nth(index)
            if not await link.is_visible():
                continue
            href = await link.get_attribute("href")
            target = urljoin(page.url, href or "")
            if _safe_signin_url(target, domain):
                await page.goto(target, wait_until="domcontentloaded", timeout=15000)
                if not _on_amazon(page, domain):
                    raise AmazonBrowserError("Amazon sign-in opened an unexpected destination.")
                return
    raise AmazonAuthenticationRequired("Amazon did not expose a recognized sign-in link. Open the private session to sign in.")


async def _safe_login_control(page, control, domain: str, *, identifier_step=False) -> bool:
    """Check the actual form destination and method before filling or submitting."""
    # The currently rendered password page may be on another first-party
    # auth route. The actual POST destination and the normal form's purpose,
    # not just the page's URL, are the credential-safety checks.
    if not _normal_auth_page(page.url or "", domain):
        logger.info("Amazon normal login form: current page is not a recognized first-party authentication page.")
        return False
    # Use browser-resolved DOM properties, including submit-button overrides.
    form = await control.evaluate("""el => {
        const f = el.form || el.closest('form');
        if (!f) return null;
        return {
            action: el.hasAttribute('formaction') ? el.formAction : f.action,
            method: el.hasAttribute('formmethod') ? el.formMethod : f.method,
            normalPasswordForm: Array.from(f.querySelectorAll('input[name="appAction"]')).some(
                input => input.value === "SIGNIN_PWD_COLLECT"
            )
        };
    }""")
    # The unified claim collector accepts only the identifier. Never submit
    # the configured password to that endpoint or to an account creation form.
    # Live Amazon India uses /ax/claim/auth for the normal password
    # collector after the separate /ax/claim identifier step.
    allowed = ("/ap/signin", "/ax/claim") if identifier_step else ("/ap/signin", "/ax/get", "/ax/claim/auth")
    if not form:
        logger.info("Amazon normal login form: no enclosing submit form.")
        return False
    action = urljoin(page.url, str(form.get("action", "")))
    method_post = str(form.get("method", "")).lower() == "post"
    accepted = method_post and _safe_auth_url(action, domain, allowed)
    if (not accepted and not identifier_step and method_post
            and form.get("normalPasswordForm") is True
            and _normal_auth_page(action, domain)
            and urlparse(action).path.rstrip("/") != "/ax/claim"):
        # Amazon's unified sign-in flow can use a different first-party auth
        # destination. Only a form declaring the exact normal password
        # collection action qualifies, never a registration or challenge form.
        accepted = True
    if not accepted:
        # Record only a safe classification, not URLs, query strings or form data.
        path = urlparse(action).path.rstrip("/")
        route = path if re.fullmatch(r"/(?:ap|ax)/[a-zA-Z/_-]{1,40}", path) else "unrecognized"
        logger.info("Amazon authentication form rejected: route=%s post=%s first_party=%s normal_password_form=%s",
                    route, method_post, _safe_amazon_origin(action, domain), form.get("normalPasswordForm") is True)
    return bool(accepted)


async def _submit_login_step(page, field, buttons, value, domain: str, *, button_label: str) -> None:
    """Submit one recognized normal login form, never a challenge."""
    if await _login_verification_required(page, domain):
        raise AmazonAuthenticationRequired("Amazon requires manual security verification before continuing.")
    # Amazon uses both a native submit button and a styled "Continue" wrapper,
    # depending on the layout. Prefer the actual visible accessible button.
    button = None
    try:
        candidate = page.get_by_role("button", name=button_label, exact=True).first
        if await candidate.count() and await candidate.is_visible():
            button = candidate
    except Exception:
        pass
    if button is None:
        button = await _visible_control(page, buttons)
    identifier_step = button_label == "Continue"
    field_safe = await _safe_login_control(page, field, domain, identifier_step=identifier_step)
    button_safe = button is not None and await _safe_login_control(page, button, domain, identifier_step=identifier_step)
    logger.info("Amazon normal login form: step=%s visible_submit=%s input_form_safe=%s submit_form_safe=%s",
                button_label, button is not None, field_safe, button_safe)
    if not field_safe or not button_safe:
        raise AmazonAuthenticationRequired("Amazon's sign-in form could not be safely recognized. Complete sign-in manually.")
    await field.fill(value, timeout=5000)
    # Recheck the page/form before clicking in case sign-in UI changed.
    if (await _login_verification_required(page, domain) or not await _safe_login_control(page, button, domain, identifier_step=identifier_step)
            or not await button.is_enabled()):
        raise AmazonAuthenticationRequired("Amazon changed the login form. Complete verification manually.")
    await button.click(timeout=12000)
    await page.wait_for_timeout(800)
    if not _on_amazon(page, domain):
        raise AmazonBrowserError("Amazon sign-in opened an unexpected destination.")


async def _clear_login_password(page, domain: str) -> None:
    # Do not leave a filled password visible to a live-session viewer after a failure.
    if not _on_amazon(page, domain):
        return
    control = await _visible_control(page, ("#ap_password", "input[name='password'][type='password']"))
    if control is not None:
        try:
            await control.fill("", timeout=3000)
        except Exception:
            # Stop rather than hand off a session potentially containing a filled password.
            raise AmazonBrowserError("Automatic sign-in stopped. Start a new session to sign in manually.") from None


async def _automatic_login(page, domain: str) -> None:
    """One controlled username/password attempt, without automating MFA or CAPTCHA."""
    email, password = settings.amazon_email.strip(), settings.amazon_password
    if not email or not password:
        raise AmazonAuthenticationRequired("Automatic login is enabled but AMAZON_EMAIL or AMAZON_PASSWORD is missing. Complete sign-in manually.")
    logger.info("Amazon automatic sign-in: starting normal credential login.")
    try:
        if await _login_verification_required(page, domain):
            raise AmazonAuthenticationRequired("Amazon requests manual security verification.")
        await _open_signin(page, domain)
        if await _login_verification_required(page, domain):
            raise AmazonAuthenticationRequired("Amazon requests manual security verification.")
        if not _safe_signin_url(page.url or "", domain):
            raise AmazonAuthenticationRequired("Amazon did not open a recognized sign-in form.")
        email_field = await _visible_control(page, ("#ap_email", "#ap_email_login", "input[name='email']"))
        password_field = await _visible_control(page, ("#ap_password", "input[name='password'][type='password']"))
        if email_field is None:
            # Never submit a configured password for an unknown pre-selected account.
            raise AmazonAuthenticationRequired("Amazon did not show the username field. Confirm the intended account manually.")
        if email_field is not None and password_field is None:
            await _submit_login_step(page, email_field, (
                "input#continue", "#continue input[type='submit']", "button#continue",
                "input#continue-button", "input[type='submit'][aria-labelledby='continue-announce']",
                "input[type='submit'][value='Continue']", "#continue-announce", "#continue",
            ), email, domain, button_label="Continue")
        elif email_field is not None:
            # Some sign-in layouts show both fields together.
            if not await _safe_login_control(page, email_field, domain):
                raise AmazonAuthenticationRequired("Amazon's username field could not be safely recognized.")
            await email_field.fill(email, timeout=5000)
        if await _login_verification_required(page, domain):
            raise AmazonAuthenticationRequired("Amazon requests manual OTP or security verification.")
        # Input may be pre-filled or the username step may have navigated.
        # Only submit a password on the known, same-origin sign-in page.
        password_field = await _visible_control(page, ("#ap_password", "input[name='password'][type='password']"))
        if password_field is None:
            raise AmazonAuthenticationRequired("Amazon did not show the expected password field. Complete sign-in manually.")
        await _submit_login_step(page, password_field, ("#signInSubmit", "button[name='signInSubmit']", "input[name='signInSubmit']"), password, domain, button_label="Sign in")
        if await _login_verification_required(page, domain):
            raise AmazonAuthenticationRequired("Amazon requests manual OTP or security verification.")
        if _safe_signin_url(page.url or "", domain):
            raise AmazonAuthenticationRequired("Amazon did not complete automatic sign-in. Check the configured credentials or sign in manually.")
        if await _challenge_present(page):
            raise AmazonAuthenticationRequired("Amazon requests manual sign-in or security verification.")
        await _ensure_authenticated(page, domain)
        logger.info("Amazon automatic sign-in: authenticated account confirmed.")
    except AmazonBrowserError:
        await _clear_login_password(page, domain)
        raise
    except Exception:
        await _clear_login_password(page, domain)
        # Playwright error strings may include entered values or navigation details.
        logger.warning("Amazon automatic sign-in: normal login form did not complete.")
        raise AmazonAuthenticationRequired("Automatic Amazon sign-in did not complete. Open the private session to continue manually.") from None


async def _profile_cookie_count(context, domain: str = "amazon.in") -> int | None:
    """Count only; never log or return any cookie names or values."""
    try:
        return len(await context.cookies([f"https://www.{domain}/"]))
    except Exception:
        return None


async def _ensure_authenticated(page, domain: str) -> None:
    response = await page.goto(f"https://www.{domain}/", wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(1200)
    if response is not None and response.status >= 400:
        raise AmazonBrowserError(f"Amazon home page returned HTTP {response.status}. No cart action was attempted.")
    if not _on_amazon(page, domain):
        raise AmazonBrowserError("Amazon opened an unexpected destination. No cart action was attempted.")
    if await _challenge_present(page):
        logger.warning("Amazon authentication: sign-in or verification required.")
        raise AmazonAuthenticationRequired(
            "Amazon is requesting sign-in or verification. No cart action was attempted."
        )

    state = _classify_account_label(await _account_label(page))
    if state == "signed_in":
        logger.info("Amazon authentication: named account greeting confirmed.")
        return

    # Recheck even when the home-page header says sign in. The header can be
    # stale or include a sign-in link for a different account. A read-only
    # account page is safe; no cart mutation occurs until sign-in is confirmed.
    response = await page.goto(f"https://www.{domain}/gp/css/homepage.html", wait_until="domcontentloaded", timeout=20000)
    await page.wait_for_timeout(1000)
    if response is not None and response.status >= 400:
        if response.status == 404:
            raise AmazonAuthenticationRequired("Amazon account page was not found. Login state is unconfirmed.")
        raise AmazonBrowserError(f"Amazon account page returned HTTP {response.status}. No cart action was attempted.")
    if not _on_amazon(page, domain):
        raise AmazonBrowserError("Amazon account check opened an unexpected destination. No cart action was attempted.")
    if await _challenge_present(page):
        logger.warning("Amazon authentication: account page requested sign-in or verification; home_header=%s", state)
        raise AmazonAuthenticationRequired(
            "Amazon requested sign-in or verification when the saved session opened the account page. "
            "No cart action was attempted. Use the profile check/refresh utility."
        )
    account_state = _classify_account_label(await _account_label(page))
    if account_state == "signed_in":
        logger.info("Amazon authentication: named greeting confirmed on account page.")
        return
    logger.warning("Amazon authentication not confirmed: home_header=%s account_header=%s", state, account_state)
    if account_state == "signed_out":
        raise AmazonAuthenticationRequired(
            "Amazon shows a sign-in prompt in the restored Browserless session. "
            "No cart action was attempted. Use the profile check/refresh utility."
        )
    raise AmazonAuthenticationRequired(
        "Amazon login could not be confirmed from the restored session. "
        "No cart action was attempted. Use the profile check/refresh utility."
    )


async def _visible_stock_limit(page) -> int | None:
    """Use only the current listing's visible inventory notice; unknown is not zero."""
    try:
        availability = page.locator("#availability").first
        if not await availability.count() or not await availability.is_visible():
            return None
        message = " ".join((await availability.inner_text(timeout=3000)).split()).casefold()
        match = re.search(r"\bonly\s+([0-9]+)\s+left\s+in\s+stock\b", message)
        if match:
            return int(match.group(1))
        if re.search(r"\b(?:currently unavailable|temporarily out of stock|out of stock)\b", message):
            return 0
    except Exception:
        pass
    return None


def _merge_cart_verification(attempt: dict, verified: dict) -> dict:
    """Preserve the approved quantity, stock evidence, and verified shortfall."""
    result = {**attempt, **verified}
    requested = int(result["quantity"])
    # Final cart observation is authoritative; never carry a stale quantity
    # forward if the item disappeared or could not be read.
    actual = verified.get("cart_quantity")
    result["cart_quantity"] = actual
    result.pop("remaining_quantity", None)
    if not isinstance(actual, int) or actual < 0:
        stock = result.get("available_stock")
        if verified["status"] == "NOT_VERIFIED":
            result["message"] = (
                (f"Amazon reported only {stock} unit(s) in stock. " if stock is not None and stock < requested else "")
                + "The selected ASIN was not found in the active cart after verification. "
                  "No units can be confirmed; check the cart before retrying."
            )
        return result
    if (verified["status"] == "QUANTITY_MISMATCH" and 0 < actual < requested
            and actual <= attempt.get("attempted_quantity", requested)):
        result["status"] = "PARTIALLY_VERIFIED_IN_CART"
        result["remaining_quantity"] = requested - actual
        stock = result.get("available_stock")
        if stock is not None and stock < requested:
            detail = f"Amazon reported only {stock} unit(s) in stock. "
        elif result.get("offered_quantity") is not None:
            detail = f"Amazon offered quantity {result['offered_quantity']} within the approved request. "
        else:
            detail = ""
        result["message"] = (f"{detail}Verified {actual} of {requested} requested units in the cart. "
                             f"{requested - actual} unit(s) still needed.")
        if "attempted_quantity" not in attempt:
            result["message"] += " Existing cart quantity retained; no duplicate units were added."
    elif verified["status"] == "VERIFIED_IN_CART":
        result["remaining_quantity"] = 0
    return result


# Positive evidence that Amazon has finished the normal Add to Cart action.
# These are only timing signals; the active cart ASIN + quantity is still
# the sole source of truth about whether anything was added.
_ADD_CONFIRMATIONS = (
    "#attachDisplayAddBaseAlert:visible",
    "#sw-atc-details-single-container:visible",
    "#NATC_SMART_WAGON_CONF_MSG_SUCCESS:visible",
    "#huc-v2-order-row-confirm-text:visible",
    "#add-to-cart-confirmation:visible",
)
_CART_PATH = "/gp/cart/view.html"
_CART_ROW_BASE = (
    "#sc-active-cart :is(.sc-list-item[data-asin], [data-itemtype='active'][data-asin], "
    "[data-item-index][data-asin], [data-itemid][data-asin], [data-item-id][data-asin])"
)
_CART_ROWS = f"{_CART_ROW_BASE}:visible"
_CART_EMPTY = (
    "#sc-empty-cart", "#sc-empty-cart-body",
    "#sc-active-cart .sc-your-amazon-cart-is-empty",
    "#sc-active-cart .sc-empty-cart",
    '#sc-active-cart :text-is("Your Amazon Cart is empty")',
    'h1:text-is("Your Amazon Cart is empty"), h2:text-is("Your Amazon Cart is empty")',
)
_CART_QUANTITY_INPUT = "select[name='quantity'], input[name='quantity'], input[data-a-id='quantity'], input[data-a-selector='quantity']"
_CART_QUANTITY_TEXT = (
    "[data-a-selector='quantity'] [data-a-selector='value']:visible",
    "[data-a-selector='quantity-stepper'] [data-a-selector='value']:visible",
    ".sc-action-quantity [data-a-selector='value']:visible",
    ".sc-quantity [data-a-selector='value']:visible",
    ".sc-action-quantity .a-dropdown-prompt:visible",
    ".sc-quantity .a-dropdown-prompt:visible",
)


async def _wait_after_add(page, domain: str) -> str:
    """Wait for normal UI acknowledgement before leaving an asynchronous add.

    No extra add clicks or checkout actions. An unacknowledged click is an
    uncertain operation and must be verified in the cart before proceeding.
    """
    for _ in range(11):
        if not _on_amazon(page, domain):
            return "unexpected_destination"
        if await _challenge_present(page) or _classify_account_label(await _account_label(page)) == "signed_out":
            return "challenge"
        if urlparse(page.url or "").path == _CART_PATH:
            return "cart_opened"
        for selector in _ADD_CONFIRMATIONS:
            if await _visible(page, selector):
                return "observed"
        await page.wait_for_timeout(600)
    return "not_observed"


def _positive_quantity(value) -> int | None:
    text = str(value or "").strip()
    if re.fullmatch(r"[0-9]+", text) and int(text) > 0:
        return int(text)
    return None


async def _read_cart_quantity(row) -> int | None:
    """Read the current active-row quantity, including the newer stepper UI.

    A stale HTML attribute, unrelated dropdown, hidden recommendation or
    ambiguous quantity is not evidence of an actual cart quantity.
    """
    values = set()
    control = row.locator(_CART_QUANTITY_INPUT)
    for i in range(await control.count()):
        candidate = control.nth(i)
        try:
            qty = _positive_quantity(await candidate.input_value(timeout=1500))
            if qty is not None:
                values.add(qty)
        except Exception:
            continue
    for selector in _CART_QUANTITY_TEXT:
        controls = row.locator(selector)
        for i in range(await controls.count()):
            try:
                qty = _positive_quantity(await controls.nth(i).inner_text(timeout=1500))
                if qty is not None:
                    values.add(qty)
            except Exception:
                continue
    return next(iter(values)) if len(values) == 1 else None


async def _cart_layout_ready(page) -> bool:
    # An active-cart container alone can appear while Amazon is still loading
    # its items. Require actual active rows or an explicit empty-cart marker.
    for selector in _CART_EMPTY:
        if await _visible(page, selector):
            return True
    return await _visible(page, "#sc-active-cart") and await page.locator(_CART_ROWS).count() > 0


async def _add_one(page, item: dict, domain: str) -> dict:
    asin = str(item["asin"]).upper()
    product_url = str(item["product_url"])
    quantity = int(item["quantity"])
    parsed = urlparse(product_url)

    if not _safe_amazon_origin(product_url, domain):
        raise AmazonBrowserError(f"Refusing non-{domain} product URL for ASIN {asin}.")
    if not re.search(rf"/(?:dp|gp/product)/{re.escape(asin)}(?:/|$)", parsed.path):
        raise AmazonBrowserError(f"Product URL does not match ASIN {asin}.")

    response = await page.goto(product_url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(1200)
    if response is not None and response.status >= 400:
        raise AmazonBrowserError(f"Amazon product page returned HTTP {response.status}. No add action was attempted for {asin}.")

    if await _challenge_present(page) or _classify_account_label(await _account_label(page)) == "signed_out":
        return {
            "asin": asin, "item_name": item["item_name"], "quantity": quantity,
            "status": "MANUAL_ACTION_REQUIRED",
            "message": "Amazon is requesting sign-in or verification. Complete it manually, then retry.",
        }

    if not _on_amazon(page, domain) or not re.search(
        rf"/(?:dp|gp/product)/{re.escape(asin)}(?:/|$)", urlparse(page.url or "").path
    ):
        return {
            "asin": asin, "item_name": item["item_name"], "quantity": quantity,
            "status": "MANUAL_REVIEW", "message": "Amazon redirected away from the selected product. No item was added.",
        }

    # A redirected/selected variant can expose a different ASIN in the buy box
    # even when the original URL still contains the approved ASIN.
    variant = page.locator("input#ASIN, #addToCart input[name='ASIN']")
    for i in range(await variant.count()):
        try:
            active_asin = (await variant.nth(i).input_value(timeout=1500)).strip().upper()
        except Exception:
            continue
        if re.fullmatch(r"[A-Z0-9]{10}", active_asin) and active_asin != asin:
            return {"asin": asin, "item_name": item["item_name"], "quantity": quantity,
                    "status": "MANUAL_REVIEW", "message": "Amazon is showing a different product variant. No item was added."}

    add_button = page.locator("#add-to-cart-button")
    stock = await _visible_stock_limit(page)
    base = {"asin": asin, "item_name": item["item_name"], "quantity": quantity}
    if stock is not None:
        base["available_stock"] = stock
    if stock == 0:
        return {**base, "status": "OUT_OF_STOCK", "remaining_quantity": quantity,
                "message": "Amazon shows this listing is out of stock. No units were added."}
    if not await add_button.count() or not await add_button.first.is_visible():
        return {**base, "status": "UNAVAILABLE_OR_REVIEW",
                "message": "Amazon did not show an Add to Cart button. No units were added."}

    target = min(quantity, stock) if stock is not None else quantity
    # Amazon can omit the selector when only a single unit is available.
    # Read the real available options and never submit a quantity Amazon does
    # not offer. No forced clicks, hidden field mutation, or guessed stock.
    try:
        quantity_select = page.locator("#quantity")
        if await quantity_select.count():
            control = quantity_select.first
            options = await control.evaluate("""el => el.tagName === 'SELECT' && !el.disabled
                ? Array.from(el.options).filter(o => !o.disabled && !(o.parentElement?.tagName === 'OPTGROUP' && o.parentElement.disabled))
                    .map(o => o.value) : null""")
            current = await control.input_value(timeout=3000)
            if options is None:
                # A fixed one-unit control is fine when the requested or
                # explicitly stocked quantity is one; never edit a hidden input.
                if target != 1 or str(current) != "1":
                    raise ValueError("Unrecognized or disabled quantity control")
            else:
                offered = sorted({int(v) for v in options if str(v).isdigit() and 1 <= int(v) <= target})
                if not offered:
                    return {**base, "status": "MANUAL_REVIEW",
                            "message": "Amazon did not offer any quantity within the approved request. No units were added."}
                target = offered[-1]
                if str(current) != str(target):
                    # Standard native selection only, then read back the actual choice.
                    await control.select_option(str(target), timeout=5000)
                    if str(await control.input_value(timeout=3000)) != str(target):
                        raise ValueError("Quantity could not be confirmed")
        elif target != 1:
            return {**base, "status": "MANUAL_REVIEW",
                    "message": "Amazon did not expose a quantity selector or confirm one available unit. No units were added."}
        # With no selector the ordinary Add to Cart button adds one unit.
        # We use it only for a one-unit request or an explicit one-unit stock limit.
    except Exception as exc:
        logger.info("Amazon quantity selection failed (%s) for approved listing %s.", type(exc).__name__, asin)
        return {**base, "status": "MANUAL_REVIEW",
                "message": "Could not safely select an available quantity; item was not added."}

    base["attempted_quantity"] = target
    if target < quantity and stock is None:
        base["offered_quantity"] = target

    if not await add_button.first.is_enabled(timeout=5000):
        return {**base, "status": "UNAVAILABLE_OR_REVIEW",
                "message": "Amazon disabled Add to Cart. No units were added."}
    if await _challenge_present(page) or not _on_amazon(page, domain):
        return {**base, "status": "MANUAL_ACTION_REQUIRED",
                "message": "Amazon requested verification before the add action. No units were added."}
    try:
        await add_button.first.click(timeout=10000)
        acknowledgement = await _wait_after_add(page, domain)
    except Exception as exc:
        logger.warning("Amazon Add to Cart action uncertain: %s", type(exc).__name__)
        if not _on_amazon(page, domain) or await _challenge_present(page):
            return {**base, "status": "MANUAL_ACTION_REQUIRED",
                    "message": "Amazon requested verification or opened an unexpected page. Review the cart manually."}
        # A click timeout is not proof that the server rejected the add.
        # Inspect the cart read-only; never issue a second click.
        return {**base, "status": "ADD_ATTEMPTED", "add_confirmation": "uncertain",
                "message": "Amazon did not acknowledge the add action. Checking the actual cart before any further action."}

    if acknowledgement in ("challenge", "unexpected_destination"):
        return {
            **base, "status": "MANUAL_ACTION_REQUIRED",
            "message": "Amazon requested verification or opened an unexpected page. Review the cart before retrying.",
        }

    logger.info("Amazon Add to Cart acknowledgement: %s (ASIN %s, attempted quantity %d)",
                acknowledgement, asin, target)
    return {
        **base, "status": "ADD_ATTEMPTED", "add_confirmation": acknowledgement,
        "message": "Add to Cart was clicked; cart verification is pending.",
    }


async def _verify_cart(page, items: list[dict], domain: str) -> list[dict]:
    response = await page.goto(f"https://www.{domain}{_CART_PATH}", wait_until="domcontentloaded", timeout=45000)
    if response is not None and response.status >= 400:
        raise AmazonBrowserError(f"Amazon cart returned HTTP {response.status}. Cart contents could not be verified.")

    # Wait for active rows or an explicit empty state instead of reading an
    # incomplete shell. Stop immediately on a sign-in/challenge page.
    ready = False
    previous_ready = False
    for _ in range(11):
        if await _challenge_present(page) or _classify_account_label(await _account_label(page)) == "signed_out":
            return [
                {"asin": str(item["asin"]).upper(), "item_name": item["item_name"], "quantity": item["quantity"],
                 "status": "MANUAL_ACTION_REQUIRED",
                 "message": "Amazon requires manual sign-in or verification before cart contents can be checked."}
                for item in items
            ]
        if not _on_amazon(page, domain) or urlparse(page.url or "").path != _CART_PATH:
            raise AmazonBrowserError("Amazon redirected away from the cart. Cart contents could not be verified.")
        current_ready = await _cart_layout_ready(page)
        if current_ready and previous_ready:
            ready = True
            break
        previous_ready = current_ready
        await page.wait_for_timeout(500)
    if not ready:
        raise AmazonBrowserError("Amazon cart layout could not be recognized or was still loading. No further cart action was attempted.")

    results = []
    for item in items:
        asin = str(item["asin"]).upper()
        row = page.locator(f"{_CART_ROW_BASE}[data-asin='{asin}']:visible")
        try:
            count = await row.count()
        except Exception:
            raise AmazonBrowserError("Could not inspect the active Amazon cart row. No further cart action was attempted.") from None

        if count > 1:
            results.append({
                "asin": asin, "item_name": item["item_name"], "quantity": item["quantity"],
                "status": "PRESENT_QUANTITY_UNVERIFIED", "message": "Multiple matching active cart rows; review manually.",
            })
            continue
        if not count:
            results.append({
                "asin": asin, "item_name": item["item_name"], "quantity": item["quantity"],
                "status": "NOT_VERIFIED",
                "message": "This ASIN was not found in the visible Amazon cart.",
            })
            continue

        try:
            actual_qty = await _read_cart_quantity(row.first)
        except Exception:
            actual_qty = None

        if actual_qty is None:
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


async def _verify_after_add(page, items: list[dict], domain: str) -> list[dict]:
    """Read the cart up to three times if an attempted add is not yet visible.

    This does not click Add to Cart again, mutate quantities, or retry a
    challenge. An unresolved result remains a manual-review result.
    """
    results = await _verify_cart(page, items, domain)
    attempted = {str(item["asin"]).upper() for item in items if item.get("status") == "ADD_ATTEMPTED"}
    for _ in range(2):
        if any(r["status"] == "MANUAL_ACTION_REQUIRED" for r in results):
            break
        if not any(r["asin"] in attempted and r["status"] in ("NOT_VERIFIED", "PRESENT_QUANTITY_UNVERIFIED")
                   for r in results):
            break
        await page.wait_for_timeout(900)
        if not _on_amazon(page, domain) or await _challenge_present(page):
            return [{**r, "status": "MANUAL_ACTION_REQUIRED", "cart_quantity": None,
                     "message": "Amazon requested verification or opened an unexpected page. Review the cart manually."}
                    for r in results]
        results = await _verify_cart(page, items, domain)
    return results


async def add_approved_items_to_cart(
    items: list[dict], amazon_domain: str = "amazon.in", *,
    recover_auth=None, before_mutation=None, on_authenticating=None,
) -> dict:
    """Serialize operations on the shared profile within this API worker."""
    global _profile_busy
    if _profile_busy:
        raise AmazonBrowserError("The Amazon account is already preparing another cart. Wait for it to finish.")
    _profile_busy = True
    try:
        return await _run_cart(items, amazon_domain, recover_auth, before_mutation, on_authenticating)
    finally:
        _profile_busy = False


async def _run_cart(items, amazon_domain, recover_auth, before_mutation, on_authenticating=None) -> dict:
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

    requested_asins = [str(item["asin"]).upper() for item in items]
    if len(set(requested_asins)) != len(requested_asins):
        raise AmazonBrowserError("The same Amazon listing was selected for multiple items. Review the combined quantity manually.")

    from playwright.async_api import async_playwright

    browser = None
    outcomes: list[dict] = []
    try:
        async with async_playwright() as playwright:
            started_at = time.monotonic()
            browser = await playwright.chromium.connect_over_cdp(_browserless_ws_url(), timeout=30000)
            try:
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

                cookie_count = await _profile_cookie_count(context, amazon_domain)
                logger.info("Browserless restored Amazon cookie count=%s", cookie_count)
                refreshed = None
                try:
                    await _ensure_authenticated(page, amazon_domain)
                except AmazonAuthenticationRequired as exc:
                    if recover_auth is None:
                        raise
                    if not _on_amazon(page, amazon_domain):
                        raise AmazonBrowserError("Amazon opened an unexpected destination. No cart action was attempted.")
                    reason = str(exc)
                    authenticated = False
                    # Only the same designated administrator who may receive a
                    # private handoff may initiate credential-based recovery.
                    if settings.amazon_auto_login:
                        if on_authenticating is not None:
                            on_authenticating()
                        try:
                            await _automatic_login(page, amazon_domain)
                            authenticated = True
                        except AmazonAuthenticationRequired as login_exc:
                            reason = str(login_exc)
                            logger.info("Amazon automatic sign-in requires manual continuation.")
                    if not authenticated:
                        # Keep the original CDP session open while the administrator
                        # completes login or verification. Do not retry credentials.
                        if not _on_amazon(page, amazon_domain):
                            raise AmazonBrowserError("Amazon opened an unexpected destination. No cart action was attempted.")
                        await recover_auth(context, page, amazon_domain, cookie_count, reason, started_at)
                        await _ensure_authenticated(page, amazon_domain)
                    # Refresh the dedicated profile only after confirmed login.
                    try:
                        cdp = await context.new_cdp_session(page)
                        saved = await cdp.send("Browserless.refreshProfile", {"name": settings.browserless_profile.strip()})
                        refreshed = bool(saved.get("ok"))
                    except Exception:
                        refreshed = False
                    if not refreshed:
                        logger.warning("Amazon session authenticated; profile refresh unavailable. Continuing in the same session.")
                    else:
                        logger.info("Amazon authenticated Browserless profile refreshed.")
                if before_mutation is not None:
                    await before_mutation()

                # Inspect first: a retry must not add the same quantity again,
                # and we must not overwrite existing items with other quantities.
                existing = await _verify_cart(page, items, amazon_domain)
                by_asin = {item["asin"]: item for item in existing}
                stopped = False
                for item in items:
                    existing_item = by_asin[str(item["asin"]).upper()]
                    if stopped:
                        outcomes.append({**item, "status": "NOT_ATTEMPTED",
                                         "message": "Stopped after a previous item needed review."})
                        continue
                    if existing_item["status"] == "VERIFIED_IN_CART":
                        outcomes.append(existing_item)
                        continue
                    if existing_item["status"] != "NOT_VERIFIED":
                        inspected = _merge_cart_verification(existing_item, existing_item)
                        outcomes.append(inspected)
                        if inspected["status"] != "PARTIALLY_VERIFIED_IN_CART":
                            stopped = True
                        continue
                    result = await _add_one(page, item, amazon_domain)
                    # If Amazon did not acknowledge the click, inspect this
                    # item now rather than navigate to a different product.
                    # Further items may proceed only after positive evidence.
                    if (len(items) > 1 and result["status"] == "ADD_ATTEMPTED"
                            and result.get("add_confirmation") in ("uncertain", "not_observed")):
                        if _on_amazon(page, amazon_domain) and not await _challenge_present(page):
                            checked = await _verify_after_add(page, [result], amazon_domain)
                            result = _merge_cart_verification(result, checked[0])
                        else:
                            result = {**result, "status": "MANUAL_ACTION_REQUIRED",
                                      "message": "Amazon requested verification. Review the cart before retrying."}
                    outcomes.append(result)
                    if result["status"] not in ("ADD_ATTEMPTED", "VERIFIED_IN_CART", "PARTIALLY_VERIFIED_IN_CART",
                                                "OUT_OF_STOCK", "UNAVAILABLE_OR_REVIEW"):
                        stopped = True

                # Never navigate past a security challenge to inspect the cart.
                if (not any(item["status"] == "MANUAL_ACTION_REQUIRED" for item in outcomes)
                        and _on_amazon(page, amazon_domain) and not await _challenge_present(page)):
                    attempted = [item for item in outcomes if item["status"] in (
                        "ADD_ATTEMPTED", "VERIFIED_IN_CART", "PARTIALLY_VERIFIED_IN_CART")]
                    if attempted:
                        verified = await _verify_after_add(page, attempted, amazon_domain)
                        by_asin = {item["asin"]: item for item in verified}
                        outcomes = [_merge_cart_verification(item, by_asin[item["asin"]])
                                    if item["asin"] in by_asin else item for item in outcomes]
                else:
                    outcomes = [
                        {**item, "status": "MANUAL_ACTION_REQUIRED", "cart_quantity": None, "remaining_quantity": None,
                         "message": "Amazon requested verification; confirm the actual cart manually."}
                        if item["status"] in ("ADD_ATTEMPTED", "VERIFIED_IN_CART", "PARTIALLY_VERIFIED_IN_CART") else item
                        for item in outcomes
                    ]

                verified_count = sum(item["status"] == "VERIFIED_IN_CART" for item in outcomes)
                partial_count = sum(item["status"] == "PARTIALLY_VERIFIED_IN_CART" for item in outcomes)
                all_verified = verified_count == len(items)
                cart_present = verified_count + partial_count > 0
                verified_units = sum(
                    int(item.get("cart_quantity") or 0) for item in outcomes
                    if item["status"] in ("VERIFIED_IN_CART", "PARTIALLY_VERIFIED_IN_CART")
                )
                requested_units = sum(int(item["quantity"]) for item in items)
                if all_verified:
                    message = "All requested Amazon items and quantities were verified in the saved account cart. Review the cart and complete checkout manually."
                elif cart_present:
                    message = (f"Verified {verified_units} of {requested_units} requested units in the Amazon cart. "
                               f"{max(0, requested_units - verified_units)} unit(s) still need to be sourced or verified. "
                               "Review each item; no checkout or payment was performed.")
                else:
                    message = "No selected units could be verified in the cart. Review the item results; no checkout or payment was performed."
                return {
                    "status": "CART_VERIFIED" if all_verified else "PARTIAL_OR_REVIEW_REQUIRED",
                    "marketplace": amazon_domain,
                    "cart_url": f"https://www.{amazon_domain}/gp/cart/view.html" if cart_present else None,
                    "selected_items": outcomes,
                    "verified_count": verified_count,
                    "partial_count": partial_count,
                    "requested_count": len(items),
                    "verified_units": verified_units,
                    "requested_units": requested_units,
                    "profile_refreshed": refreshed,
                    "message": message,
                }
            finally:
                try:
                    await browser.close()
                except Exception:
                    logger.debug("Browserless browser close raised an exception.")
    except AmazonBrowserError:
        raise
    except Exception as exc:
        # Do not include the WebSocket URL, token, cookies, or profile contents in logs/errors.
        logger.warning("Browserless Amazon cart automation failed (%s).", type(exc).__name__)
        raise AmazonBrowserError(
            f"Browserless Amazon cart automation failed ({type(exc).__name__}). "
            "Check API logs for the diagnostic event and review the cart before retrying."
        ) from None
