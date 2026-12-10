# Switching on the agent's connections

Out of the box the app works on its own: inspections, buying plans and approvals all run. These connections let
the agent do more by itself. Set them up in any order; each one works without the others.

| Connection | What it adds | Cost |
|---|---|---|
| AI analysis | Reads the inspector's notes, adds items the checklist misses, writes a summary | Anthropic API, pay per use |
| Amazon and Flipkart prices | Checks online prices when a buying plan is approved | Comes with the Anthropic key |
| Email to vendors | Sends vendors the item list and their link to reply | Free with Gmail |
| WhatsApp to vendors | Sends vendors their link on WhatsApp | Meta charges per conversation |
| Courier tracking | Follows tracking numbers and marks orders delivered | AfterShip, free plan to start |

## Where the keys go

Keys never go into the code or the web app. Add them in Render:

1. Open the Render dashboard, then the **property-readiness-api** service.
2. Go to **Environment**, click **Edit**, add or fill in the variable, and click **Save, rebuild and deploy**.
3. When the deploy finishes, try it in the web app as described under each connection below.

---

## 1. AI analysis (and online prices)

1. Go to [console.anthropic.com](https://console.anthropic.com) and sign in or create an account.
2. Under **Billing**, add a little prepaid credit.
3. Under **API keys**, click **Create key** and copy it. It starts with `sk-ant-`. You only see it once.
4. In Render, set:

   | Variable | Value |
   |---|---|
   | `LLM_PROVIDER` | `anthropic` |
   | `ANTHROPIC_API_KEY` | the key you copied |

5. To check it, submit an inspection with a note such as "curtain in bedroom 2 is torn". The findings should
   include the curtain and a short summary. On a buying plan, **Preview Amazon / Flipkart prices** should show prices.

The Amazon and Flipkart price check turns on with the same key. A free Groq key (`LLM_PROVIDER=groq`,
`GROQ_API_KEY`) can do the analysis, but it cannot search the web, so there are no online prices with Groq.

## 2. Email to vendors (Gmail)

Use a Gmail account for the business, for example `purchases.yourcompany@gmail.com`.

1. In that Google account, turn on **2-Step Verification** (Security settings).
2. Go to [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords), make an app password
   called "Property Readiness" and copy the 16 letters.
3. In Render, set:

   | Variable | Value |
   |---|---|
   | `SMTP_HOST` | `smtp.gmail.com` |
   | `SMTP_PORT` | `587` |
   | `SMTP_USER` | the Gmail address |
   | `SMTP_PASSWORD` | the 16-letter app password (not your normal password) |
   | `SMTP_FROM` | the Gmail address |
   | `COMPANY_NAME` | your company name, used to sign the emails |

4. To check it, add yourself as a vendor with your own email and approve a small buying plan. The request should
   arrive (look in spam too), and the order should show **Sent** rather than **Not sent**.

Any other email service works the same way (Zoho, Outlook, Brevo, SendGrid): use its SMTP host, port, user and password.

## 3. WhatsApp to vendors (Meta WhatsApp Cloud API)

This takes the longest because Meta has to approve a message template.

1. Go to [developers.facebook.com](https://developers.facebook.com), create an app of type **Business** and add **WhatsApp**.
2. Under **WhatsApp → API setup**, add and verify the business phone number. Copy the **Phone number ID**.
3. Make a token that doesn't expire. The token on the API setup page lasts only 24 hours.
   1. In **Business settings → System users**, add a system user (Admin).
   2. Give it the app and the WhatsApp account.
   3. Click **Generate token** and tick `whatsapp_business_messaging` and `whatsapp_business_management`.
4. Under **WhatsApp → Message templates**, create a template in the *Utility* category, for example named
   `vendor_request`, with this body:

   ```
   Hello {{1}}, we have a new purchase request {{2}} for you. Please open this link to see the items and reply: {{3}}
   ```

   The app fills in {{1}} with the vendor's name, {{2}} with the request number and {{3}} with the vendor's link.
   Wait until it shows **Active**.
5. In Render, set:

   | Variable | Value |
   |---|---|
   | `WHATSAPP_TOKEN` | the system user token |
   | `WHATSAPP_PHONE_NUMBER_ID` | the phone number ID |
   | `WHATSAPP_TEMPLATE` | the template name, e.g. `vendor_request` |
   | `WHATSAPP_TEMPLATE_LANG` | the template's language code. Only needed if it isn't `en` (for example `en_US`) |

6. To check it, add yourself as a vendor with your WhatsApp number (with the country code) and approve a small
   buying plan. The request should arrive on WhatsApp.

Without a template, WhatsApp only delivers to people who messaged your number in the last 24 hours.

## 4. Courier tracking (AfterShip)

1. Create an account at [aftership.com](https://www.aftership.com).
2. Go to **Settings → API keys**, create a key and copy it.
3. In Render, set `AFTERSHIP_API_KEY` to that key.
4. To check it, add a real tracking number to an order. Within two hours its status should follow the courier.

When a vendor or store adds a tracking number, the agent checks it every two hours (`TRACKING_REFRESH_MINUTES`)
and moves the order to dispatched or delivered.

## 5. Vendor links

`PUBLIC_BASE_URL` must be the API's own public address, for example `https://property-readiness-api.onrender.com`.
It is already set in `render.yaml`. If Render gave the service a different address, change it here, or vendors'
links won't open.

## If a test fails

The card shows the reason from the provider. Common ones:

- **AI: "invalid x-api-key" or "credit balance is too low".** Copy the key again, or add credit.
- **Email: "Username and Password not accepted".** Use the app password, not the Gmail password.
- **WhatsApp: "Invalid OAuth access token".** The token expired. Use a system user token (step 3).
- **WhatsApp: "Template name does not exist".** The name or language in Render doesn't match the template.
- **Tracking: "refused the key (401)".** Copy the AfterShip key again.
