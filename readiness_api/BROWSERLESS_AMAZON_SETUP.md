# Browserless Amazon.in profile setup

This utility refreshes an existing Browserless Authenticated Profile named `amazon-in`. It does not save Amazon passwords, bypass OTP/CAPTCHA, place orders, or make payments.

## 1. Configure the API key

Create or edit `readiness_api/.env` (not `.env.example`) and set:

```env
BROWSERLESS_API_KEY=your_real_browserless_api_key
BROWSERLESS_PROFILE=amazon-in
BROWSERLESS_REGION=production-sfo.browserless.io
```

Keep `.env` private and out of Git. Never paste the API key or Live URL into chat, tickets, or source control.

## 2. Install dependencies

From `readiness_api` run:

```powershell
python -m pip install -r requirements.txt
```

No local browser download is required; the browser runs on Browserless.

## 3. Refresh the existing profile

From `readiness_api` run:

```powershell
python refresh_amazon_profile.py
```

The script connects to Browserless using the API token and existing profile name, opens a short-lived Live URL, and asks you to sign in manually. Complete OTP/verification yourself and choose **Done** in the Live URL interface. Return to PowerShell and type `YES` only after confirming the Amazon page is signed in. The script then calls `Browserless.refreshProfile` for the existing profile.

## 4. Verify

A successful result contains `SUCCESS` and reports the profile name, cookie count, and origin count. If the session expires before you finish, rerun the script and complete the login handoff sooner.

## Safety

- The Live URL is a bearer link: anyone with it can control the browser while it is active. Keep it private.
- Do not store Amazon credentials in `.env` or source code.
- Complete OTP, CAPTCHA, and other account verification manually.
- This setup only refreshes browser authentication. It does not itself add products to cart.
- Review cart contents and complete checkout/payment manually.
