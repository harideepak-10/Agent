# Browserless Amazon.in Cart Integration

## What this integration does

- Uses Tavily + Claude Haiku to discover and rank Amazon.in product candidates.
- Uses a saved Browserless authenticated profile and Playwright over Chrome DevTools Protocol.
- Opens each approved product page, attempts the visible **Add to Cart** action, then checks the active Amazon cart for the ASIN and requested quantity.
- Reports each product as `ADDED_VERIFIED`, `NEEDS_REVIEW`, or `FAILED`.
- Does not submit checkout, place orders, enter payment details, or bypass Amazon sign-in, CAPTCHA, MFA, or other security checks.
- Cart addition never changes the purchase request to bought, ordered, delivered, or installed.

## 1. Create and save the Amazon.in profile in Browserless

1. Sign in to the Browserless dashboard.
2. Open **Profiles** / **Authenticated Profiles** and choose **New Profile**.
3. Choose **Sign in via remote browser**.
4. Set the profile name to `amazon-in` (or choose another name and use that exact name in `BROWSERLESS_PROFILE`).
5. Set the start URL to `https://www.amazon.in/`.
6. Open the remote browser, sign in to the authorized company Amazon.in account yourself, and complete any legitimate verification steps.
7. Use **Save profile** in the Browserless remote-browser toolbar. Confirm that the saved profile appears in the dashboard.

Do not send the API token or a live-browser URL in chat, tickets, or logs. A live-browser URL can grant access to the authenticated session.

## 2. Add environment variables

Add these under the FastAPI backend's environment settings in Render (not the React frontend):

```env
BROWSERLESS_API_KEY=YOUR_BROWSERLESS_API_TOKEN
BROWSERLESS_PROFILE=amazon-in
BROWSERLESS_REGION=production-sfo.browserless.io
```

- `BROWSERLESS_API_KEY`: the API key from your Browserless dashboard.
- `BROWSERLESS_PROFILE`: the exact saved profile name from step 1.
- `BROWSERLESS_REGION`: the Browserless regional hostname. The default above is the documented SFO endpoint; use the endpoint/region assigned or recommended in your Browserless dashboard if different.

Keep the token out of `.env.example`, Git, frontend variables (`VITE_*`), and source code. For local development, put the real value only in the ignored `readiness_api/.env` file.

## 3. Install and deploy

The backend requirements now include `playwright`. Browserless hosts the actual browser, so this integration does not require `playwright install` or a local Chrome download.

After adding the environment variables, redeploy the FastAPI service on Render. In the Purchases page, an admin should see **Amazon cloud browser** and click **Test Amazon session**. It should report that Browserless connected and the saved Amazon.in profile is signed in.

## 4. Use the purchase flow

1. Approve the buying plan and choose Amazon.in for the intended products.
2. Confirm the selection.
3. The backend discovers candidate products with Tavily + Haiku, then sends the verified ASIN, Amazon.in product URL, and requested quantity to Browserless.
4. Browserless visits the product page and attempts the visible Add to Cart control.
5. The backend opens the cart and verifies each selected ASIN and quantity.
6. Review the per-item result in Purchases / Amazon product search.
7. The admin must review seller, price, delivery address, delivery date, and the cart before manually completing checkout/payment.

## 5. Result meanings

- `ADDED_VERIFIED`: the ASIN was present in the active cart and the requested quantity was read back after a cart reload.
- `NEEDS_REVIEW`: the item appeared in the cart but the requested quantity could not be set or confirmed.
- `FAILED`: the product could not be added or was not found in the active cart.
- `CART_UPDATED`: all selected products were verified.
- `PARTIAL`: some products were verified and others need review.

If Amazon asks for sign-in again, CAPTCHA, MFA, or another security challenge, the automation stops and reports that manual action is required. Re-authenticate the profile through the Browserless dashboard; do not attempt to bypass the challenge.

## 6. Validation boundary

Automated tests validate the API configuration, ASIN/URL checks, product-discovery handoff, and result handling. A real Amazon cart test still requires the company's authorized Browserless profile and live Amazon account. Test first with one low-risk product and quantity 1. Verify the cart manually before using a larger buying plan.
