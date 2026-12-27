"""Offline tests of credential handling; no real account or network access."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.services import amazon_browser as service

HOME = "https://www.amazon.in/"
SIGNIN = HOME + "ap/signin"
OTP = HOME + "ap/cvf"
ITEM = {"item_name": "Towel", "asin": "B0G1C5746J", "quantity": 2,
        "product_url": HOME + "dp/B0G1C5746J"}


class Control:
    def __init__(self, *, visible=True, action=SIGNIN, method="post", href=None, click=None):
        self.visible = visible
        self.href = href
        self.form = {"action": action, "method": method}
        self.fill = AsyncMock()
        self.click = AsyncMock(side_effect=click)
        self.hover = AsyncMock()

    @property
    def first(self):
        return self

    def nth(self, index):
        assert index == 0
        return self

    async def count(self):
        return int(self.visible)

    async def is_visible(self, **kwargs):
        return self.visible

    async def is_enabled(self):
        return self.visible

    async def get_attribute(self, name):
        return self.href if name == "href" else None

    async def evaluate(self, source):
        return self.form


class Page:
    def __init__(self, *, final=HOME, unsafe_action=None, email_otp=False, combined=False):
        self.url = HOME
        self.stage = "home"
        self.account = Control(href=SIGNIN + "?return=home")
        self.email = Control(action=unsafe_action or SIGNIN)
        self.pw = Control()
        self.final = final
        self.email_otp = email_otp
        self.combined = combined

        async def continue_login(**kwargs):
            if self.email_otp:
                self.url, self.stage = OTP, "otp"
            else:
                self.stage = "password"

        async def submit_password(**kwargs):
            self.url = self.final
            self.stage = "otp" if self.final == OTP else ("password" if self.final == SIGNIN else "signed_in")

        self.continue_button = Control(click=continue_login)
        self.submit_button = Control(click=submit_password)

    async def goto(self, url, **kwargs):
        self.url = url
        self.stage = "email"

    async def wait_for_timeout(self, milliseconds):
        pass

    def locator(self, selector):
        if self.stage == "home" and selector == "#nav-link-accountList":
            return self.account
        if self.stage == "email":
            if selector == "#ap_email":
                return self.email
            if self.combined and selector == "#ap_password":
                return self.pw
            if self.combined and selector == "#signInSubmit":
                return self.submit_button
            if selector == "input#continue":
                return self.continue_button
        if self.stage == "password":
            if selector == "#ap_password":
                return self.pw
            if selector == "#signInSubmit":
                return self.submit_button
        if self.stage == "otp" and selector == "#auth-mfa-otpcode":
            return Control()
        return Control(visible=False)


class LoginTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.email = patch.object(service.settings, "amazon_email", "demo@example.invalid")
        self.password = patch.object(service.settings, "amazon_password", "not-a-real-password")
        self.email.start()
        self.password.start()
        self.addCleanup(self.email.stop)
        self.addCleanup(self.password.stop)

    async def test_standard_split_form_signin(self):
        page = Page()
        with patch.object(service, "_ensure_authenticated", AsyncMock()) as verify:
            await service._automatic_login(page, "amazon.in")
        page.email.fill.assert_awaited_once_with("demo@example.invalid", timeout=5000)
        page.pw.fill.assert_awaited_once_with("not-a-real-password", timeout=5000)
        page.continue_button.click.assert_awaited_once()
        page.submit_button.click.assert_awaited_once()
        verify.assert_awaited_once_with(page, "amazon.in")

    async def test_new_styled_continue_button(self):
        page = Page()
        original_locator = page.locator
        def styled_locator(selector):
            if page.stage == "email" and selector == "input#continue":
                return Control(visible=False)
            if page.stage == "email" and selector == "#continue-announce":
                return page.continue_button
            return original_locator(selector)
        page.locator = styled_locator
        with patch.object(service, "_ensure_authenticated", AsyncMock()):
            await service._automatic_login(page, "amazon.in")
        page.continue_button.click.assert_awaited_once()
        page.submit_button.click.assert_awaited_once()

    async def test_unified_identifier_claim_form_then_standard_password(self):
        page = Page()
        page.email.form["action"] = "/ax/claim?flow=example"
        page.continue_button.form["action"] = "/ax/claim?flow=example"
        async def collect_identifier(**kwargs):
            page.url, page.stage = HOME + "ax/claim", "password"
        page.continue_button.click = AsyncMock(side_effect=collect_identifier)
        with patch.object(service, "_ensure_authenticated", AsyncMock()) as verify:
            await service._automatic_login(page, "amazon.in")
        page.email.fill.assert_awaited_once()
        page.pw.fill.assert_awaited_once()
        verify.assert_awaited_once()

    async def test_live_unified_claim_auth_post_password(self):
        page = Page()
        page.email.form["action"] = "/ax/claim"
        page.continue_button.form["action"] = "/ax/claim"
        for control in (page.pw, page.submit_button):
            control.form = {"action": "/ax/claim/auth", "method": "post", "normalPasswordForm": False}
        async def collect_identifier(**kwargs):
            page.url, page.stage = HOME + "ax/claim", "password"
        page.continue_button.click = AsyncMock(side_effect=collect_identifier)
        with patch.object(service, "_ensure_authenticated", AsyncMock()) as verify:
            await service._automatic_login(page, "amazon.in")
        page.pw.fill.assert_awaited_once_with("not-a-real-password", timeout=5000)
        page.submit_button.click.assert_awaited_once()
        verify.assert_awaited_once()

    async def test_live_password_endpoint_rejects_offsite_or_get(self):
        for action, method in (
            ("https://amazon.in.evil.invalid/ax/claim/auth", "post"),
            (HOME + "ax/claim/auth", "get"),
            (HOME + "ax/claim/auth/register", "post"),
        ):
            page = Page()
            for control in (page.pw, page.submit_button):
                control.form = {"action": action, "method": method, "normalPasswordForm": False}
            with self.assertRaises(service.AmazonAuthenticationRequired):
                await service._automatic_login(page, "amazon.in")
            self.assertEqual([call.args[0] for call in page.pw.fill.await_args_list], [""])
            page.submit_button.click.assert_not_awaited()

    async def test_claim_endpoint_never_receives_password(self):
        page = Page()
        page.pw.form["action"] = HOME + "ax/claim"
        page.submit_button.form["action"] = HOME + "ax/claim"
        with self.assertRaises(service.AmazonAuthenticationRequired):
            await service._automatic_login(page, "amazon.in")
        self.assertEqual([call.args[0] for call in page.pw.fill.await_args_list], [""])
        page.submit_button.click.assert_not_awaited()

    async def test_unified_password_relative_get_route(self):
        page = Page()
        page.email.form["action"] = "/ax/claim"
        page.continue_button.form["action"] = "/ax/claim"
        page.pw.form["action"] = "get"
        page.submit_button.form["action"] = "get"
        async def collect_identifier(**kwargs):
            page.url, page.stage = HOME + "ax/claim", "password"
        page.continue_button.click = AsyncMock(side_effect=collect_identifier)
        with patch.object(service, "_ensure_authenticated", AsyncMock()) as verify:
            await service._automatic_login(page, "amazon.in")
        page.pw.fill.assert_awaited_once()
        page.submit_button.click.assert_awaited_once()
        verify.assert_awaited_once()

    async def test_normal_password_form_on_other_first_party_auth_page(self):
        page = Page()
        async def collect_identifier(**kwargs):
            page.url, page.stage = HOME + "ax/password", "password"
        page.continue_button.click = AsyncMock(side_effect=collect_identifier)
        with patch.object(service, "_ensure_authenticated", AsyncMock()) as verify:
            await service._automatic_login(page, "amazon.in")
        page.pw.fill.assert_awaited_once()
        verify.assert_awaited_once()

    async def test_declared_normal_password_action_can_use_first_party_auth_route(self):
        page = Page()
        async def collect_identifier(**kwargs):
            page.url, page.stage = HOME + "ax/password", "password"
        page.continue_button.click = AsyncMock(side_effect=collect_identifier)
        for control in (page.pw, page.submit_button):
            control.form = {"action": HOME + "ax/password", "method": "post", "normalPasswordForm": True}
        with patch.object(service, "_ensure_authenticated", AsyncMock()):
            await service._automatic_login(page, "amazon.in")
        page.pw.fill.assert_awaited_once()

    async def test_normal_password_action_cannot_override_challenge_or_offsite_rejection(self):
        for action in (HOME + "ap/cvf/verify", HOME + "ax/claim", HOME + "ap/register",
                       "https://www.amazon.in.evil.invalid/ax/password"):
            page = Page()
            for control in (page.pw, page.submit_button):
                control.form = {"action": action, "method": "post", "normalPasswordForm": True}
            with self.assertRaises(service.AmazonAuthenticationRequired):
                await service._automatic_login(page, "amazon.in")
            self.assertEqual([call.args[0] for call in page.pw.fill.await_args_list], [""])
            page.submit_button.click.assert_not_awaited()

    async def test_accessible_continue_becomes_enabled_after_email(self):
        page = Page()
        page.get_by_role = lambda role, name, exact: page.continue_button if name == "Continue" else page.submit_button
        async def enabled():
            return page.email.fill.await_count > 0
        page.continue_button.is_enabled = enabled
        with patch.object(service, "_ensure_authenticated", AsyncMock()):
            await service._automatic_login(page, "amazon.in")
        page.email.fill.assert_awaited_once()
        page.continue_button.click.assert_awaited_once()

    async def test_combined_form_signin(self):
        page = Page(combined=True)
        with patch.object(service, "_ensure_authenticated", AsyncMock()) as verify:
            await service._automatic_login(page, "amazon.in")
        page.email.fill.assert_awaited_once()
        page.pw.fill.assert_awaited_once()
        page.continue_button.click.assert_not_awaited()
        page.submit_button.click.assert_awaited_once()
        verify.assert_awaited_once()

    async def test_otp_stops_without_password_or_navigation(self):
        page = Page(email_otp=True)
        with patch.object(service, "_ensure_authenticated", AsyncMock()) as verify:
            with self.assertRaisesRegex(service.AmazonAuthenticationRequired, "OTP or security verification"):
                await service._automatic_login(page, "amazon.in")
        self.assertEqual(page.url, OTP)
        page.pw.fill.assert_not_awaited()
        page.submit_button.click.assert_not_awaited()
        verify.assert_not_awaited()

    async def test_otp_after_password_stays_on_verification_page(self):
        page = Page(final=OTP)
        with patch.object(service, "_ensure_authenticated", AsyncMock()) as verify:
            with self.assertRaisesRegex(service.AmazonAuthenticationRequired, "OTP or security verification"):
                await service._automatic_login(page, "amazon.in")
        self.assertEqual(page.url, OTP)
        page.pw.fill.assert_awaited_once()
        verify.assert_not_awaited()

    async def test_rejected_credentials_clear_password_and_do_not_retry(self):
        page = Page(final=SIGNIN)
        with patch.object(service, "_ensure_authenticated", AsyncMock()) as verify:
            with self.assertRaisesRegex(service.AmazonAuthenticationRequired, "did not complete"):
                await service._automatic_login(page, "amazon.in")
        self.assertEqual([call.args[0] for call in page.pw.fill.await_args_list], ["not-a-real-password", ""])
        page.submit_button.click.assert_awaited_once()
        verify.assert_not_awaited()

    async def test_offsite_form_is_not_filled(self):
        for action in ("https://amazon.in.evil.invalid/ap/signin", "http://www.amazon.in/ap/signin",
                       "https://www.amazon.in/gp/cart/view.html", "https://www.amazon.in:444/ap/signin"):
            page = Page(unsafe_action=action)
            with self.assertRaises(service.AmazonAuthenticationRequired):
                await service._automatic_login(page, "amazon.in")
            page.email.fill.assert_not_awaited()
            page.continue_button.click.assert_not_awaited()
            page.pw.fill.assert_not_awaited()

    async def test_get_form_is_not_filled(self):
        page = Page()
        page.email.form["method"] = "get"
        with self.assertRaises(service.AmazonAuthenticationRequired):
            await service._automatic_login(page, "amazon.in")
        page.email.fill.assert_not_awaited()

    async def test_missing_credentials_no_attempt(self):
        page = Page()
        with patch.object(service.settings, "amazon_password", ""):
            with self.assertRaisesRegex(service.AmazonAuthenticationRequired, "missing"):
                await service._automatic_login(page, "amazon.in")
        page.email.fill.assert_not_awaited()

    async def test_existing_unknown_password_only_account_is_not_used(self):
        page = Page()
        page.url, page.stage = SIGNIN, "password"
        with self.assertRaisesRegex(service.AmazonAuthenticationRequired, "username field"):
            await service._automatic_login(page, "amazon.in")
        self.assertEqual([call.args[0] for call in page.pw.fill.await_args_list], [""])
        page.submit_button.click.assert_not_awaited()

    async def test_automatic_login_refreshes_profile_before_cart(self):
        page = SimpleNamespace(url=HOME)
        cdp = SimpleNamespace(send=AsyncMock(return_value={"ok": True}))
        context = SimpleNamespace(pages=[page], cookies=AsyncMock(return_value=[]),
                                  new_cdp_session=AsyncMock(return_value=cdp))
        browser = SimpleNamespace(contexts=[context], close=AsyncMock())
        pw = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=AsyncMock(return_value=browser)))
        manager = AsyncMock()
        manager.__aenter__.return_value = pw
        manual = AsyncMock()
        approval = AsyncMock()
        with patch("playwright.async_api.async_playwright", return_value=manager), \
             patch.object(service.settings, "browserless_api_key", "test-only"), \
             patch.object(service.settings, "browserless_profile", "amazon-in"), \
             patch.object(service.settings, "amazon_auto_login", True), \
             patch.object(service, "_ensure_authenticated", AsyncMock(side_effect=service.AmazonAuthenticationRequired("Signed out"))), \
             patch.object(service, "_automatic_login", AsyncMock()) as login, \
             patch.object(service, "_verify_cart", AsyncMock(return_value=[{**ITEM, "status": "VERIFIED_IN_CART", "cart_quantity": 2}])), \
             patch.object(service, "_challenge_present", AsyncMock(return_value=False)), \
             patch.object(service, "_add_one", AsyncMock()) as add:
            result = await service.add_approved_items_to_cart([ITEM], recover_auth=manual, before_mutation=approval)
        self.assertEqual(result["status"], "CART_VERIFIED")
        self.assertTrue(result["profile_refreshed"])
        login.assert_awaited_once_with(page, "amazon.in")
        manual.assert_not_awaited()
        approval.assert_awaited_once()
        cdp.send.assert_awaited_once_with("Browserless.refreshProfile", {"name": "amazon-in"})
        add.assert_not_awaited()

    async def test_no_auto_login_without_designated_admin_recovery(self):
        page = SimpleNamespace(url=HOME)
        context = SimpleNamespace(pages=[page], cookies=AsyncMock(return_value=[]))
        browser = SimpleNamespace(contexts=[context], close=AsyncMock())
        pw = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=AsyncMock(return_value=browser)))
        manager = AsyncMock()
        manager.__aenter__.return_value = pw
        with patch("playwright.async_api.async_playwright", return_value=manager), \
             patch.object(service.settings, "browserless_api_key", "test-only"), \
             patch.object(service.settings, "browserless_profile", "amazon-in"), \
             patch.object(service.settings, "amazon_auto_login", True), \
             patch.object(service, "_ensure_authenticated", AsyncMock(side_effect=service.AmazonAuthenticationRequired("Signed out"))), \
             patch.object(service, "_automatic_login", AsyncMock()) as login, \
             patch.object(service, "_verify_cart", AsyncMock()) as verify:
            with self.assertRaises(service.AmazonAuthenticationRequired):
                await service.add_approved_items_to_cart([ITEM])
        login.assert_not_awaited()
        verify.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
