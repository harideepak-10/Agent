"""Offline browser regressions for the cart DOM and delayed add acknowledgement.

All URLs are intercepted by the local test fixture; no Amazon, Browserless,
credentials, or external services are contacted.
"""
import os
from pathlib import Path
import unittest

from playwright.async_api import async_playwright

from app.services import amazon_browser as service

HOME = "https://www.amazon.in/"
CART = HOME + "gp/cart/view.html"
ASIN = "B0G1C5746J"
ITEM = {"asin": ASIN, "item_name": "Bath towel", "quantity": 2,
        "product_url": HOME + "dp/" + ASIN}

GREETING = '<span id="nav-link-accountList-nav-line-1">Hello, Example</span>'
EMPTY = '<main id="sc-active-cart"><h2 id="sc-empty-cart">Your Amazon Cart is empty</h2></main>'


def row(qty=1, *, conflicting=False):
    # The same ASIN can appear in nested merchandising markup. The cart row
    # itself, not any generic data-asin element, must be the match.
    extra = '<select name="quantity"><option value="2">2</option></select>' if conflicting else ""
    return f'''<article class="sc-list-item" data-itemtype="active" data-asin="{ASIN}">
        <div data-asin="{ASIN}">Bath towel</div>
        <div class="sc-action-quantity" data-a-selector="quantity">
            <button>Minus</button><span data-a-selector="value">{qty}</span><button>Plus</button>
        </div>{extra}
        </article>'''


class LocalCartDOMTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.pw = await async_playwright().start()
        self.addAsyncCleanup(self.pw.stop)
        binary = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
        if not binary and not Path(self.pw.chromium.executable_path).exists():
            self.skipTest("Playwright Chromium is not installed; run playwright install chromium or set PLAYWRIGHT_CHROMIUM_EXECUTABLE.")
        self.browser = await self.pw.chromium.launch(
            headless=True, **({"executable_path": binary} if binary else {})
        )
        self.addAsyncCleanup(self.browser.close)
        self.context = await self.browser.new_context(offline=True, service_workers="block")
        self.addAsyncCleanup(self.context.close)
        self.page = await self.context.new_page()
        self.adds = 0
        self.cart_reads = 0
        self.unexpected = []

    async def fixture(self, route):
        request = route.request
        if request.url == ITEM["product_url"] and request.method == "GET":
            await route.fulfill(content_type="text/html", body=GREETING + f'''
                <input type="hidden" id="ASIN" value="{ASIN}">
                <div id="availability">Only 1 left in stock.</div>
                <button id="add-to-cart-button">Add to Cart</button>
                <div id="add-to-cart-confirmation" hidden>Added to Cart</div>
                <script>
                  document.querySelector("#add-to-cart-button").onclick = () => {{
                    setTimeout(async () => {{
                      await fetch("/fixture/add", {{method:"POST"}});
                      document.querySelector("#add-to-cart-confirmation").hidden = false;
                    }}, 2300);
                  }};
                </script>
            ''')
        elif request.url == HOME + "fixture/add" and request.method == "POST":
            self.adds += 1
            await route.fulfill(body="ok")
        elif request.url == CART and request.method == "GET":
            self.cart_reads += 1
            # First read after add shows an eventually-consistent empty view.
            if not self.adds or self.cart_reads == 2:
                await route.fulfill(content_type="text/html", body=GREETING + EMPTY)
            else:
                # Active container renders before the actual row. Verification
                # must wait for the real active row, then read its stepper.
                await route.fulfill(content_type="text/html", body=GREETING + f'''
                    <main id="sc-active-cart">Cart</main>
                    <section id="sc-saved-cart">{row(9)}</section>
                    <script>setTimeout(() => {{
                      document.querySelector("#sc-active-cart").innerHTML = `{row()}`;
                    }}, 850)</script>
                ''')
        else:
            self.unexpected.append((request.method, request.url))
            await route.abort()

    async def test_delayed_add_and_cart_render_partial_stock_verified_without_duplicate(self):
        await self.context.route("**/*", self.fixture)
        initial = await service._verify_cart(self.page, [ITEM], "amazon.in")
        self.assertEqual(initial[0]["status"], "NOT_VERIFIED")
        attempt = await service._add_one(self.page, ITEM, "amazon.in")
        self.assertEqual(attempt["add_confirmation"], "observed")
        self.assertEqual(attempt["attempted_quantity"], 1)
        checks = await service._verify_after_add(self.page, [attempt], "amazon.in")
        result = service._merge_cart_verification(attempt, checks[0])
        self.assertEqual(result["status"], "PARTIALLY_VERIFIED_IN_CART")
        self.assertEqual(result["cart_quantity"], 1)
        self.assertEqual(result["remaining_quantity"], 1)
        self.assertEqual(self.adds, 1)
        self.assertEqual(self.cart_reads, 3)
        self.assertEqual(self.unexpected, [])

    async def test_saved_for_later_does_not_count_and_conflicting_quantity_needs_review(self):
        async def fixture(route):
            self.cart_reads += 1
            body = (EMPTY + f'<section id="sc-saved-cart">{row(2)}</section>' if self.cart_reads == 1
                    else f'<main id="sc-active-cart">{row(1, conflicting=True)}</main>')
            await route.fulfill(content_type="text/html", body=GREETING + body)
        await self.context.route("**/*", fixture)
        first = await service._verify_cart(self.page, [ITEM], "amazon.in")
        self.assertEqual(first[0]["status"], "NOT_VERIFIED")
        second = await service._verify_cart(self.page, [ITEM], "amazon.in")
        self.assertEqual(second[0]["status"], "PRESENT_QUANTITY_UNVERIFIED")
        self.assertIsNone(second[0]["cart_quantity"])

    async def test_different_visible_variant_never_clicked(self):
        async def fixture(route):
            await route.fulfill(content_type="text/html", body=GREETING + '''
                <input type="hidden" id="ASIN" value="B012345678">
                <div id="availability">Only 1 left in stock.</div>
                <button id="add-to-cart-button" onclick="document.title='CLICKED'">Add to Cart</button>
            ''')
        await self.context.route("**/*", fixture)
        result = await service._add_one(self.page, ITEM, "amazon.in")
        self.assertEqual(result["status"], "MANUAL_REVIEW")
        self.assertNotEqual(await self.page.title(), "CLICKED")


if __name__ == "__main__":
    unittest.main()
