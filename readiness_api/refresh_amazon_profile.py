
import asyncio
import os
import sys

from dotenv import load_dotenv
from playwright.async_api import async_playwright


load_dotenv()

API_KEY = os.getenv("BROWSERLESS_API_KEY")
PROFILE = os.getenv("BROWSERLESS_PROFILE", "amazon-in")
REGION = os.getenv(
    "BROWSERLESS_REGION",
    "production-sfo.browserless.io",
)


async def main():
    if not API_KEY:
        raise RuntimeError(
            "BROWSERLESS_API_KEY is missing. "
            "Add it to readiness_api/.env"
        )

    ws_url = (
        f"wss://{REGION}"
        f"?token={API_KEY}&profile={PROFILE}"
    )

    async with async_playwright() as playwright:
        browser = await playwright.chromium.connect_over_cdp(
            ws_url
        )

        try:
            contexts = browser.contexts

            if not contexts:
                raise RuntimeError(
                    "No browser context was created."
                )

            context = contexts[0]

            pages = context.pages
            page = pages[0] if pages else await context.new_page()

            print("\nOpening Amazon India...")
            await page.goto(
                "https://www.amazon.in/",
                wait_until="domcontentloaded",
                timeout=60000,
            )

            cdp = await context.new_cdp_session(page)

            print("\nCreating Browserless Live URL...")

            live_url_result = await cdp.send(
                "Browserless.liveURL",
                {
                    "timeout": 60000,
                    "interactable": True,
                    "instructions": (
                        "Sign in to Amazon India manually, "
                        "complete verification if required, "
                        "then click Done."
                    ),
                },
            )

            if live_url_result.get("error"):
                raise RuntimeError(
                    f"Browserless Live URL error: {live_url_result['error']}"
                )

            live_url = live_url_result.get("liveURL")

            if not live_url:
                raise RuntimeError(
                    f"Could not create Live URL: {live_url_result}"
                )

            print("\nOpen this private URL in your browser:")
            print(live_url)
            print(
                "\nSign in to Amazon manually if required, "
                "complete verification, then click Done."
            )
            print("Do not share this private URL.")

            completed = asyncio.Event()

            def on_live_complete(_event):
                completed.set()

            cdp.on(
                "Browserless.liveComplete",
                on_live_complete,
            )

            try:
                await asyncio.wait_for(
                    completed.wait(),
                    timeout=85000,
                )
            except asyncio.TimeoutError:
                raise RuntimeError(
                    "Live browser timed out. Run the script "
                    "again and complete the login sooner."
                )

            # Save immediately after the Live Browser finishes.
            await page.wait_for_timeout(500)

            account_text = await page.locator(
                "#nav-link-accountList"
            ).inner_text(timeout=5000)

            if "Hello" not in account_text:
                raise RuntimeError(
                    "Amazon login could not be verified. "
                    "The profile was not refreshed."
                )

            print("\nAmazon login verified.")
            print("Saving the authenticated profile...")

            saved = await cdp.send(
                "Browserless.refreshProfile",
                {"name": PROFILE},
            )

            if not saved.get("ok"):
                raise RuntimeError(
                    f"Profile refresh failed: {saved}"
                )

            print("\nSUCCESS: Amazon profile refreshed.")
            print(saved)

        finally:
            try:
                await browser.close()
            except Exception:
                pass


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as error:
        print(f"\nERROR: {error}")
        sys.exit(1)
