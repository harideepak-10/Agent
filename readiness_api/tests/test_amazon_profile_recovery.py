"""Offline regression tests for profile restoration and active-cart results.

Run without API keys, browser calls or third-party test dependencies:
  python -m unittest discover -s tests -p test_amazon_profile_recovery.py
"""
import contextlib
import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.services import amazon_browser as service
import refresh_amazon_profile as refresh


class Locator:
    def __init__(self, text="", count=0, visible=False, children=None):
        self.text, self.n, self.visible = text, count, visible
        self.children = children or {}

    @property
    def first(self):
        return self

    async def count(self):
        return self.n

    async def is_visible(self, **kwargs):
        return self.visible

    async def inner_text(self, **kwargs):
        return self.text

    async def input_value(self, **kwargs):
        return self.text

    def locator(self, selector):
        return self.children.get(selector, Locator())


def visible(text="", children=None):
    return Locator(text, 1, True, children)


class Page:
    def __init__(self, pages=None):
        self.url = "https://www.amazon.in/"
        self.pages = pages or {}
        self.visits = []

    async def goto(self, url, **kwargs):
        self.visits.append(url)
        entry = self.pages.get(url, {})
        self.url = entry.get("redirect", url)
        self.locators = entry.get("locators", {})

    async def wait_for_timeout(self, delay):
        pass

    def locator(self, selector):
        return getattr(self, "locators", {}).get(selector, Locator())


HOME = "https://www.amazon.in/"
ACCOUNT = HOME + "gp/css/homepage.html"
CART = HOME + "gp/cart/view.html"
GREETING = "#nav-link-accountList-nav-line-1"
ASIN = "B0G1C5746J"
ITEM = {"asin": ASIN, "item_name": "Towel", "quantity": 2, "product_url": HOME + "dp/" + ASIN}


class ProfileRegressionTests(unittest.IsolatedAsyncioTestCase):
    def test_signed_out_hello_not_accepted(self):
        for label in ("Hello, sign in", "Hello, Sign in Account & Lists", "Sign in"):
            self.assertEqual(service._classify_account_label(label), "signed_out")
        for label in ("Hello", "Hello, Account & Lists", "Hello, Guest", ""):
            self.assertEqual(service._classify_account_label(label), "unknown")
        self.assertEqual(service._classify_account_label("Hello, Example"), "signed_in")

    async def test_dedicated_greeting_overrides_unrelated_menu_text(self):
        page = Page({HOME: {"locators": {
            GREETING: visible("Hello, Example"),
            "#nav-link-accountList": visible("Hello, Example Account & Lists Sign in"),
        }}})
        await service._ensure_authenticated(page, "amazon.in")
        self.assertEqual(page.visits, [HOME])

    async def test_home_prompt_rechecked_on_account_page(self):
        page = Page({
            HOME: {"locators": {GREETING: visible("Hello, sign in")}},
            ACCOUNT: {"locators": {GREETING: visible("Hello, Example")}},
        })
        await service._ensure_authenticated(page, "amazon.in")
        self.assertEqual(page.visits, [HOME, ACCOUNT])

    async def test_actual_sign_in_redirect_stops(self):
        page = Page({
            HOME: {"locators": {GREETING: visible("Hello, sign in")}},
            ACCOUNT: {"redirect": HOME + "ap/signin"},
        })
        with self.assertRaisesRegex(service.AmazonBrowserError, "sign-in or verification"):
            await service._ensure_authenticated(page, "amazon.in")

    async def test_hidden_greeting_is_not_authentication(self):
        page = Page({HOME: {"locators": {GREETING: Locator("Hello, Example", 1, False)}}})
        with self.assertRaisesRegex(service.AmazonBrowserError, "could not be confirmed"):
            await service._ensure_authenticated(page, "amazon.in")

    async def test_refresh_reconnects_after_saving_and_closing(self):
        order = []
        browser = SimpleNamespace(close=AsyncMock(side_effect=lambda: order.append("close")))
        playwright = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=AsyncMock(return_value=browser)))
        manager = AsyncMock()
        manager.__aenter__.return_value = playwright
        async def save(context, page):
            order.append("save")
        async def verify(pw, endpoint):
            order.append("fresh-check")
        with patch.object(refresh, "async_playwright", return_value=manager), \
             patch.object(refresh, "_browserless_ws_url", return_value="wss://example.invalid"), \
             patch.object(refresh, "_default_page", AsyncMock(return_value=(None, Page()))), \
             patch.object(refresh, "_wait_for_manual_login", side_effect=save), \
             patch.object(refresh, "_verify_restored_profile", side_effect=verify), \
             contextlib.redirect_stdout(io.StringIO()):
            await refresh.main()
        self.assertEqual(order, ["save", "close", "fresh-check"])

    async def test_done_does_not_save_signed_out_profile(self):
        cdp = SimpleNamespace(
            send=AsyncMock(return_value={"liveURL": "https://example.invalid", "liveURLId": "test-id"}),
            remove_listener=lambda *args: None,
        )
        # A temporary viewer disconnect is not the final handoff result.
        def register(event, callback):
            callback({"liveURLId": "test-id", "reason": "viewerDisconnected"})
            callback({"liveURLId": "test-id", "reason": "userDone"})
        cdp.on = register
        context = SimpleNamespace(new_cdp_session=AsyncMock(return_value=cdp))
        page = Page({HOME: {"locators": {GREETING: visible("Hello, sign in")}},
                     ACCOUNT: {"redirect": HOME + "ap/signin"}})
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(service.AmazonBrowserError):
                await refresh._wait_for_manual_login(context, page)
        self.assertEqual([c.args[0] for c in cdp.send.await_args_list], ["Browserless.liveURL"])

    async def test_timeout_does_not_save_profile(self):
        cdp = SimpleNamespace(
            send=AsyncMock(return_value={"liveURL": "https://example.invalid", "liveURLId": "test-id"}),
            on=lambda event, cb: cb({"liveURLId": "test-id", "reason": "timeout"}),
            remove_listener=lambda *args: None,
        )
        context = SimpleNamespace(new_cdp_session=AsyncMock(return_value=cdp))
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(service.AmazonBrowserError, "did not finish with Done"):
                await refresh._wait_for_manual_login(context, Page())
        self.assertEqual(cdp.send.await_count, 1)

    async def test_saved_for_later_does_not_count_as_active_cart(self):
        page = Page({CART: {"locators": {
            "#sc-active-cart": visible(),
            f"[data-asin='{ASIN}']": visible(),
        }}})
        result = await service._verify_cart(page, [ITEM], "amazon.in")
        self.assertEqual(result[0]["status"], "NOT_VERIFIED")

    async def test_cart_checks_quantity_in_visible_active_row(self):
        selector = "select[name='quantity'], input[name='quantity'], input[data-a-id='quantity']"
        page = Page({CART: {"locators": {
            "#sc-active-cart": visible(),
            f"#sc-active-cart [data-asin='{ASIN}']:visible": visible(children={selector: visible("2")}),
        }}})
        result = await service._verify_cart(page, [ITEM], "amazon.in")
        self.assertEqual(result[0]["status"], "VERIFIED_IN_CART")
        self.assertEqual(result[0]["cart_quantity"], 2)
        result = await service._verify_cart(page, [{**ITEM, "quantity": 3}], "amazon.in")
        self.assertEqual(result[0]["status"], "QUANTITY_MISMATCH")

    async def test_unrecognized_cart_fails_closed(self):
        with self.assertRaisesRegex(service.AmazonBrowserError, "layout could not be recognized"):
            await service._verify_cart(Page(), [ITEM], "amazon.in")

    async def test_mock_browser_adds_requested_quantity_and_verifies_cart(self):
        cart_locators = {"#sc-active-cart": visible(), GREETING: visible("Hello, Example")}
        select = visible("1")
        select.evaluate = AsyncMock(return_value=["1", "2", "3"])
        async def select_value(value, **kwargs):
            select.text = value
        select.select_option = AsyncMock(side_effect=select_value)
        button = visible()
        button.is_enabled = AsyncMock(return_value=True)
        async def click(**kwargs):
            qty = select.select_option.await_args.args[0]
            cart_locators[f"#sc-active-cart [data-asin='{ASIN}']:visible"] = visible(children={
                "select[name='quantity'], input[name='quantity'], input[data-a-id='quantity']": visible(qty),
            })
        button.click = AsyncMock(side_effect=click)
        page = Page({
            HOME: {"locators": {GREETING: visible("Hello, Example")}},
            CART: {"locators": cart_locators},
            ITEM["product_url"]: {"locators": {GREETING: visible("Hello, Example"),
                                              "#quantity": select, "#add-to-cart-button": button}},
        })
        context = SimpleNamespace(pages=[page], cookies=AsyncMock(return_value=[]))
        browser = SimpleNamespace(contexts=[context], close=AsyncMock())
        pw = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=AsyncMock(return_value=browser)))
        manager = AsyncMock()
        manager.__aenter__.return_value = pw
        with patch("playwright.async_api.async_playwright", return_value=manager), \
             patch.object(service.settings, "browserless_api_key", "test-only"), \
             patch.object(service.settings, "browserless_profile", "amazon-in"):
            response = await service.add_approved_items_to_cart([ITEM])
        select.select_option.assert_awaited_once_with("2", timeout=5000)
        button.click.assert_awaited_once()
        self.assertEqual(response["status"], "CART_VERIFIED")
        self.assertEqual(response["selected_items"][0]["cart_quantity"], 2)
        self.assertEqual(page.visits, [HOME, CART, ITEM["product_url"], CART])
        browser.close.assert_awaited_once()

    async def test_only_one_stock_adds_one_and_verifies_partial_cart(self):
        cart_locators = {"#sc-active-cart": visible(), GREETING: visible("Hello, Example")}
        button = visible()
        button.is_enabled = AsyncMock(return_value=True)
        async def click(**kwargs):
            cart_locators[f"#sc-active-cart [data-asin='{ASIN}']:visible"] = visible(children={
                "select[name='quantity'], input[name='quantity'], input[data-a-id='quantity']": visible("1"),
            })
        button.click = AsyncMock(side_effect=click)
        page = Page({
            HOME: {"locators": {GREETING: visible("Hello, Example")}},
            CART: {"locators": cart_locators},
            ITEM["product_url"]: {"locators": {GREETING: visible("Hello, Example"),
                    "#availability": visible("Only 1 left in stock."), "#add-to-cart-button": button}},
        })
        context = SimpleNamespace(pages=[page], cookies=AsyncMock(return_value=[]))
        browser = SimpleNamespace(contexts=[context], close=AsyncMock())
        pw = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=AsyncMock(return_value=browser)))
        manager = AsyncMock()
        manager.__aenter__.return_value = pw
        with patch("playwright.async_api.async_playwright", return_value=manager), \
             patch.object(service.settings, "browserless_api_key", "test-only"), \
             patch.object(service.settings, "browserless_profile", "amazon-in"):
            response = await service.add_approved_items_to_cart([ITEM])
            retry = await service.add_approved_items_to_cart([ITEM])
        button.click.assert_awaited_once()
        self.assertEqual(response["status"], "PARTIAL_OR_REVIEW_REQUIRED")
        self.assertEqual(response["verified_count"], 0)
        self.assertEqual(response["partial_count"], 1)
        self.assertEqual(response["verified_units"], 1)
        self.assertEqual(response["requested_units"], 2)
        self.assertEqual(response["cart_url"], CART)
        line = response["selected_items"][0]
        self.assertEqual(line["quantity"], 2)
        self.assertEqual(line["available_stock"], 1)
        self.assertEqual(line["cart_quantity"], 1)
        self.assertEqual(line["remaining_quantity"], 1)
        self.assertEqual(line["status"], "PARTIALLY_VERIFIED_IN_CART")
        self.assertIn("only 1 unit(s) in stock", line["message"])
        self.assertEqual(retry["partial_count"], 1)
        self.assertIn("no duplicate", retry["selected_items"][0]["message"])

    async def test_quantity_dropdown_limits_to_available_option(self):
        for stock_notice in ("Only 1 left in stock.", "In stock"):
            select = visible("1")
            select.evaluate = AsyncMock(return_value=["1"])
            select.select_option = AsyncMock()
            button = visible()
            button.is_enabled = AsyncMock(return_value=True)
            button.click = AsyncMock()
            page = Page({ITEM["product_url"]: {"locators": {
                GREETING: visible("Hello, Example"), "#quantity": select,
                "#availability": visible(stock_notice), "#add-to-cart-button": button,
            }}})
            result = await service._add_one(page, ITEM, "amazon.in")
            self.assertEqual(result["status"], "ADD_ATTEMPTED")
            self.assertEqual(result["attempted_quantity"], 1)
            self.assertEqual(result["quantity"], 2)
            select.select_option.assert_not_awaited()
            button.click.assert_awaited_once()
            if stock_notice == "In stock":
                self.assertNotIn("available_stock", result)
                self.assertEqual(result["offered_quantity"], 1)

    async def test_out_of_stock_and_unknown_quantities_do_not_add(self):
        for availability, status in (("Currently unavailable.", "OUT_OF_STOCK"),
                                     ("In stock", "MANUAL_REVIEW")):
            button = visible()
            button.click = AsyncMock()
            page = Page({ITEM["product_url"]: {"locators": {
                GREETING: visible("Hello, Example"), "#availability": visible(availability),
                "#add-to-cart-button": button,
            }}})
            result = await service._add_one(page, ITEM, "amazon.in")
            self.assertEqual(result["status"], status)
            button.click.assert_not_awaited()

    async def test_nonconfirmed_selection_never_clicks_add(self):
        select = visible("1")
        select.evaluate = AsyncMock(return_value=["1", "2"])
        select.select_option = AsyncMock()  # Selection did not actually change.
        button = visible()
        button.click = AsyncMock()
        page = Page({ITEM["product_url"]: {"locators": {
            GREETING: visible("Hello, Example"), "#quantity": select, "#add-to-cart-button": button,
        }}})
        result = await service._add_one(page, ITEM, "amazon.in")
        self.assertEqual(result["status"], "MANUAL_REVIEW")
        button.click.assert_not_awaited()

    def test_final_verification_does_not_report_stale_or_excess_quantity(self):
        attempt = {**ITEM, "status": "PARTIALLY_VERIFIED_IN_CART", "cart_quantity": 1, "remaining_quantity": 1}
        lost = service._merge_cart_verification(attempt, {**ITEM, "status": "NOT_VERIFIED"})
        self.assertIsNone(lost["cart_quantity"])
        self.assertNotIn("remaining_quantity", lost)
        excess = service._merge_cart_verification(attempt, {**ITEM, "status": "QUANTITY_MISMATCH", "cart_quantity": 3})
        self.assertEqual(excess["status"], "QUANTITY_MISMATCH")

    async def test_retry_does_not_add_already_verified_item(self):
        page = Page()
        context = SimpleNamespace(pages=[page], cookies=AsyncMock(return_value=[]))
        browser = SimpleNamespace(contexts=[context], close=AsyncMock())
        pw = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=AsyncMock(return_value=browser)))
        manager = AsyncMock()
        manager.__aenter__.return_value = pw
        result = {**ITEM, "status": "VERIFIED_IN_CART", "cart_quantity": 2}
        with patch("playwright.async_api.async_playwright", return_value=manager), \
             patch.object(service.settings, "browserless_api_key", "test-only"), \
             patch.object(service.settings, "browserless_profile", "amazon-in"), \
             patch.object(service, "_ensure_authenticated", AsyncMock()), \
             patch.object(service, "_verify_cart", AsyncMock(return_value=[result])), \
             patch.object(service, "_add_one", AsyncMock()) as add:
            response = await service.add_approved_items_to_cart([ITEM])
        add.assert_not_awaited()
        self.assertEqual(response["status"], "CART_VERIFIED")
        browser.close.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
