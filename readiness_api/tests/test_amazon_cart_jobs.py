"""No network or real credentials: tests for the private same-session handoff."""
import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.services import amazon_cart_jobs as jobs
from app.services import amazon_browser as service

ITEM = {"item_name": "Towel", "asin": "B0G1C5746J", "quantity": 2,
        "product_url": "https://www.amazon.in/dp/B0G1C5746J"}


class JobTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        jobs._JOBS.clear()

    async def asyncTearDown(self):
        tasks = [j.task for j in jobs._JOBS.values() if j.task and not j.task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        jobs._JOBS.clear()

    async def test_same_owner_can_resume_but_other_users_cannot_read(self):
        unblock = asyncio.Event()

        async def runner(*args, **kwargs):
            await unblock.wait()
            return {"message": "Verified"}
        with patch.object(jobs, "add_approved_items_to_cart", side_effect=runner):
            job = jobs.start(1, 7, [ITEM], allow_handoff=True, before_mutation=AsyncMock())
            self.assertIs(job, jobs.start(1, 7, [ITEM], allow_handoff=True, before_mutation=AsyncMock()))
            self.assertIs(jobs.lookup(job.id, 1, 7), job)
            self.assertIsNone(jobs.lookup(job.id, 2, 7))
            self.assertIsNone(jobs.lookup(job.id, 1, 8))
            with self.assertRaises(service.AmazonBrowserError):
                jobs.start(2, 8, [ITEM], allow_handoff=False, before_mutation=AsyncMock())
            unblock.set()
            await job.task
            self.assertEqual(job.status, "COMPLETE")
            self.assertIsNone(job.live_url)

    async def test_manual_link_waits_for_done_and_clears_private_url(self):
        cdp = SimpleNamespace(send=AsyncMock(return_value={
            "liveURL": "https://production-sfo.browserless.io/live/private-test", "liveURLId": "one", "timeout": 30000
        }), remove_listener=lambda *args: None)
        registered = asyncio.Event()
        callbacks = {}
        def on(event, callback):
            callbacks[event] = callback
            registered.set()
        cdp.on = on
        context = SimpleNamespace(new_cdp_session=AsyncMock(return_value=cdp))
        job = jobs.CartJob(1, 7, [ITEM])
        task = asyncio.create_task(jobs._recover_login(job, context, object(), "amazon.in", 0, "unknown", time.monotonic()))
        await registered.wait()
        await asyncio.sleep(0)
        self.assertEqual(job.status, "WAITING_FOR_LOGIN")
        self.assertEqual(job.cookie_count, 0)
        self.assertTrue(job.public()["live_url"].startswith("https://"))
        callback = callbacks["Browserless.liveComplete"]
        callback({"liveURLId": "other", "reason": "userDone"})
        callback({"liveURLId": "one", "reason": "viewerDisconnected"})
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        callback({"liveURLId": "one", "reason": "userDone"})
        await task
        self.assertEqual(job.status, "VERIFYING")
        self.assertIsNone(job.public()["live_url"])

    async def test_expiration_never_resumes(self):
        cdp = SimpleNamespace(send=AsyncMock(return_value={
            "liveURL": "https://production-sfo.browserless.io/live/test", "liveURLId": "one"
        }), remove_listener=lambda *args: None)
        cdp.on = lambda event, cb: cb({"liveURLId": "one", "reason": "timeout"})
        context = SimpleNamespace(new_cdp_session=AsyncMock(return_value=cdp))
        job = jobs.CartJob(1, 7, [ITEM])
        with self.assertRaises(service.AmazonBrowserError):
            await jobs._recover_login(job, context, object(), "amazon.in", None, "unknown", time.monotonic())
        self.assertIsNone(job.live_url)

    def test_live_url_cannot_be_off_site_or_plain_http(self):
        for url in ("https://browserless.io.evil.example/live/x", "http://production-sfo.browserless.io/live/x",
                    "https://secret@browserless.io/live/x", "javascript:alert(1)"):
            self.assertFalse(jobs._private_browserless_url(url))
        self.assertTrue(jobs._private_browserless_url("https://production-sfo.browserless.io/live/x"))

    async def test_same_session_authentication_then_approved_mutation(self):
        page = SimpleNamespace(url="https://www.amazon.in/")
        cdp = SimpleNamespace(send=AsyncMock(return_value={"ok": True}))
        context = SimpleNamespace(pages=[page], cookies=AsyncMock(return_value=[]),
                                  new_cdp_session=AsyncMock(return_value=cdp))
        browser = SimpleNamespace(contexts=[context], close=AsyncMock())
        pw = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=AsyncMock(return_value=browser)))
        manager = AsyncMock()
        manager.__aenter__.return_value = pw
        flow = []
        async def auth(*args):
            flow.append("auth")
            if len(flow) == 1:
                raise service.AmazonAuthenticationRequired("Login unconfirmed")
        async def recovery(ctx, pg, *args):
            self.assertIs(ctx, context)
            self.assertIs(pg, page)
            flow.append("manual_done")
        async def approval():
            flow.append("approval")
        async def verify(pg, items, domain):
            self.assertIs(pg, page)
            flow.append("cart")
            return [{**ITEM, "status": "VERIFIED_IN_CART", "cart_quantity": 2}]
        with patch("playwright.async_api.async_playwright", return_value=manager), \
             patch.object(service.settings, "browserless_api_key", "test-only"), \
             patch.object(service.settings, "browserless_profile", "amazon-in"), \
             patch.object(service, "_ensure_authenticated", side_effect=auth), \
             patch.object(service, "_verify_cart", side_effect=verify), \
             patch.object(service, "_challenge_present", AsyncMock(return_value=False)), \
             patch.object(service, "_add_one", AsyncMock()) as add:
            result = await service.add_approved_items_to_cart([ITEM], recover_auth=recovery, before_mutation=approval)
        self.assertEqual(flow, ["auth", "manual_done", "auth", "approval", "cart", "cart"])
        self.assertEqual(result["status"], "CART_VERIFIED")
        self.assertTrue(result["profile_refreshed"])
        self.assertEqual(pw.chromium.connect_over_cdp.await_count, 1)
        add.assert_not_awaited()

    async def test_approval_revoked_after_login_stops_before_cart(self):
        page = SimpleNamespace(url="https://www.amazon.in/")
        context = SimpleNamespace(pages=[page], cookies=AsyncMock(return_value=[]))
        browser = SimpleNamespace(contexts=[context], close=AsyncMock())
        pw = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=AsyncMock(return_value=browser)))
        manager = AsyncMock()
        manager.__aenter__.return_value = pw
        with patch("playwright.async_api.async_playwright", return_value=manager), \
             patch.object(service.settings, "browserless_api_key", "test-only"), \
             patch.object(service.settings, "browserless_profile", "amazon-in"), \
             patch.object(service, "_ensure_authenticated", AsyncMock()), \
             patch.object(service, "_verify_cart", AsyncMock()) as verify, \
             patch.object(service, "_add_one", AsyncMock()) as add:
            with self.assertRaises(service.AmazonBrowserError):
                await service.add_approved_items_to_cart([ITEM], before_mutation=AsyncMock(side_effect=service.AmazonBrowserError("revoked")))
        verify.assert_not_awaited()
        add.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
