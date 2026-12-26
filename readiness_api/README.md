# Property Readiness API

Backend for getting short-term-rental properties guest-ready.

```
Property (API fields)
   │
   ▼
Inspection  ── inspector records what's there / damaged / missing (API or /inspect form, with photos)
   │
   ▼
Analysis    ── checklist rules (beds, guests, bedrooms…) + AI reads the inspector's notes
   │            → findings: what to buy and how many
   ▼
Purchase request ── grouped by the best vendor for each category ── waits for team approval
   │
   ├─ vendor (email / WhatsApp) → vendor opens private link → quotes prices & availability
   │      └─ within tolerance → confirmed · above → back to the team for approval
   └─ online store → order placed through the store API
   │
   ▼
Tracking    ── confirmed → dispatched → delivered → installed (vendor link, store API/webhook, or team)
   │
   ▼
Property stage = ready
```

Nothing is bought without a person approving the purchase request.

## Property stages

| Stage | Meaning |
|---|---|
| `awaiting_inspection` | No inspection analysed yet |
| `gaps_found` | Items needed that aren't on a purchase request yet (e.g. no vendor covers them) |
| `purchasing` | Requests waiting for approval, vendor quote or quote review |
| `in_transit` | Confirmed / dispatched |
| `awaiting_install` | Delivered, not yet installed |
| `ready` | Inspected and nothing outstanding |

## Accounts and roles

People sign in with email and password (`POST /auth/login` returns a token; send it as `Authorization: Bearer <token>`).
The first admin is created on start-up from `ADMIN_EMAIL` / `ADMIN_PASSWORD`; the admin then adds the team.

| Role | Can |
|---|---|
| Inspector | See properties, record inspections and photos |
| Manager | Everything an inspector can, plus add/edit properties, approve purchases, update deliveries, vendors, catalog |
| Admin | Everything, plus manage the team |

Other systems can call the API with an `X-API-Key` from `API_KEYS` (treated as admin).
Approvals and updates are recorded under the signed-in person's name.

## API overview

All endpoints need a signed-in user except `/health`, `/auth/login`, vendor links and the store webhook.
Account endpoints: `POST /auth/login` · `GET /auth/me` · `POST /auth/password` · `GET/POST /users` · `PATCH /users/{id}` (admin).

| Area | Endpoints |
|---|---|
| Properties | `POST /properties` · `GET /properties` · `GET/PATCH/DELETE /properties/{id}` · `GET /properties/{id}/checklist` · `GET /properties/{id}/readiness` |
| Catalog | `GET/POST /catalog` · `PATCH/DELETE /catalog/{id}` — what every property needs and how many (per bed, per guest…) |
| Inspections | `POST /properties/{id}/inspections` · `GET /properties/{id}/inspections` · `GET /inspections/{id}` · `POST /inspections/{id}/items` · `PUT /inspections/{id}/items/{item}` · `POST /inspections/{id}/photos` · `POST /inspections/{id}/submit` · `POST /inspections/{id}/reanalyse` |
| Findings | `GET/POST /properties/{id}/findings` · `PATCH /findings/{id}` (dismiss / adjust) |
| Vendors | `GET/POST /vendors` · `GET/PATCH/DELETE /vendors/{id}` |
| Purchasing | `GET /purchase-requests` · `POST /properties/{id}/purchase-requests` · `POST /properties/{id}/purchase-requests/auto` · `GET /purchase-requests/{id}` · `POST …/approve` · `…/reject` · `…/cancel` · `…/resend` · `…/quote` · `…/status` · `…/refresh` |
| Vendor link | `GET /vendor/r/{token}` (page) · `GET …/data` · `POST …/quote` · `POST …/status` |
| Reports | `GET /reports/summary` · `GET /reports/vendors` · `GET /reports/purchases.csv` |
| Owner link | `POST/DELETE /properties/{id}/owner-link` · `GET /owner/p/{token}` (page) · `GET …/data` |
| Webhook | `POST /webhooks/store` (header `X-Webhook-Secret`) |

Full interactive docs: `/docs`.

### Example

```bash
API=http://localhost:8010
TOKEN=$(curl -s -X POST $API/auth/login -H "Content-Type: application/json" \
  -d '{"email":"you@company.com","password":"change-me"}' | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")
AUTH="Authorization: Bearer $TOKEN"
curl -X POST $API/properties -H "$AUTH" -H "Content-Type: application/json" -d '{
  "code":"GOA-0142","name":"Sea Breeze","bedrooms":3,"bathrooms":2,"beds":4,"max_guests":8,
  "has_kitchen":true,"self_checkin":false,"street":"12 Beach Road","city":"Goa","country":"India",
  "site_contact_name":"Suresh","site_contact_phone":"+91 90000 00000"}'

curl -X POST $API/vendors -H "$AUTH" -H "Content-Type: application/json" -d '{
  "name":"Goa Home Supplies","email":"orders@shop.example","whatsapp":"+919800000000",
  "channel":"email_and_whatsapp","categories":["*"],"cities":["Goa"]}'

curl -X POST $API/properties/1/inspections -H "$AUTH" -H "Content-Type: application/json" -d '{
  "inspector_name":"Anu","submit":true,"general_notes":"Curtains in bedroom 2 are torn",
  "items":[{"catalog_item_id":1,"present_qty":2},{"catalog_item_id":6,"present_qty":6,"damaged_qty":1},
           {"name":"Bathroom mirror","category":"Bathroom","condition":"damaged","present_qty":1,"damaged_qty":1}]}'

curl "$API/purchase-requests?property_id=1&status=pending_approval" -H "$AUTH"
curl -X POST $API/purchase-requests/1/approve -H "$AUTH" -H "Content-Type: application/json" -d '{"approved_by":"Deepak"}'
```

## Connections

Step-by-step setup for AI, email, WhatsApp and courier tracking is in
[SETUP-CONNECTIONS.md](../SETUP-CONNECTIONS.md). The API can also report what's switched on and send a test
(`GET /system/connections`, `POST /system/connections/{key}/test`, admin only).

## Buying channels

**Vendor by email / WhatsApp** — set the SMTP and/or WhatsApp variables. The vendor gets the item list and a private
link where they enter prices, availability and later dispatch/delivery. If sending fails, the request stays `approved`
and its events include the link so you can share it by hand; fix the settings and call `/resend`.
WhatsApp: the first message to a vendor must use an approved template (`WHATSAPP_TEMPLATE`, body params: vendor
name, request number, link).

**Online store** — set `STORE_API_BASE` / `STORE_API_KEY` and give a vendor `"channel": "online_store"`.
`app/stores/__init__.py` documents the two calls the connector makes (create order, get order). Adapt
`RestStore` for your store's real API. Stores can push updates to `/webhooks/store`.

## Listing Builder Agent

The Listing Builder is available from each property's **Listing Builder** tab (admin / manager). It creates a reviewable draft from saved property facts, stores multiple drafts, supports manual edits, and keeps listing photos with the database so they survive deploys. Uploaded photos can be replaced before sending the draft to Guesty. Publicly shared Google Drive folders can be imported when `GOOGLE_DRIVE_API_KEY` is configured. Private Drive folders require a separate OAuth/service-account setup.

Workflow: generate draft → edit and add real property photos → approve → create the listing in Guesty as **unlisted** → explicitly choose **Go live** → email the listing optimization team. The API never automatically makes a new Guesty listing visible to guests.

| Action | Endpoint |
|---|---|
| List drafts for a property | `GET /properties/{id}/listings` |
| Generate and save a draft | `POST /properties/{id}/listings/generate` |
| Read / edit a draft | `GET/PATCH /listing-drafts/{id}` |
| Approve | `POST /listing-drafts/{id}/approve` |
| Upload photo / add HTTPS photo URL | `POST /listing-drafts/{id}/photos` · `POST /listing-drafts/{id}/photos/link` |
| Import a public Drive folder | `POST /listing-drafts/{id}/photos/import-drive` |
| Edit / reorder / delete photos | `PATCH/DELETE /listing-drafts/{id}/photos/{photo_id}` · `POST /listing-drafts/{id}/photos/reorder` |
| Create unlisted Guesty listing | `POST /listing-drafts/{id}/publish` |
| Make the Guesty listing live | `POST /listing-drafts/{id}/go-live` |
| Notify Angel Host / listing optimization | `POST /listing-drafts/{id}/notify-angel-host` |

Set these environment variables before using external integrations:

- `GUESTY_CLIENT_ID` and `GUESTY_CLIENT_SECRET`: Guesty Open API OAuth credentials.
- `GUESTY_BASE_PRICE`: optional prefill for new drafts; each property's actual nightly rate must be reviewed and saved on its draft before publishing.
- `GUESTY_TIMEZONE`, `GUESTY_MIN_NIGHTS`, `GUESTY_MAX_NIGHTS`: optional defaults for new drafts. Each listing stores its own timezone, rate and currency; the local IANA timezone and nightly rate must be confirmed before publishing. Currency is prefilled from the property's country.
- `GOOGLE_DRIVE_API_KEY`: enables import from folders shared as **Anyone with the link**.
- `LISTING_NOTIFICATION_EMAIL`: the Angel Host / listing optimization recipient. SMTP must also be configured (`SMTP_HOST`, `SMTP_FROM`, etc.).

Guesty API references: [OAuth authentication](https://open-api-docs.guesty.com/reference/authentication-2), [create a listing](https://open-api-docs.guesty.com/reference/propertieslistingcreate), [update listing descriptions](https://open-api-docs.guesty.com/docs/listing-descriptions), and [list / unlist properties](https://open-api-docs.guesty.com/docs/list-and-unlist-properties).

## AI

With `ANTHROPIC_API_KEY` (or Groq) set, the analysis also reads inspector notes and adds items the checklist
doesn't cover (e.g. "torn curtain") plus a short summary. Without a key the checklist rules still work.
With Anthropic, it also looks at the inspection photos (up to `AI_PHOTO_LIMIT`, default 8) and adds things it can
clearly see, such as stains, tears or breakage, naming the photo in the item's note. Groq reads the notes only.

## Notifications and reminders

The bell in the web app shows what the agent did and what needs someone. Purchase events (a vendor replied or
can't supply, a send failed, an order is on the way or delivered) and finished inspections become notifications;
things the team did themselves don't. Inspectors only see the ones for everyone (guest-ready, inspection due).
API: `GET /notifications`, `GET /notifications/unread`, `POST /notifications/seen`.

Every `REMINDER_CHECK_MINUTES` (15) the API also:

| What | When | Setting |
|---|---|---|
| Reminds the team about a plan waiting for approval | after 24 hours | `APPROVAL_REMINDER_HOURS` |
| Sends a vendor who hasn't replied one reminder | halfway to the reply time, or after 24 hours for fixed prices | `VENDOR_REMINDER_HOURS` |
| Tells the team to pick suppliers | when best-price replies close | `VENDOR_REPLY_HOURS` |
| Reminds the team to install delivered items | after 2 days | `INSTALL_REMINDER_DAYS` |
| Says a ready property is due for inspection | 90 days after the last one (per property: *Inspect again every*) | `REINSPECT_EVERY_DAYS` (0 = off) |

Each reminder goes out once. With email set up, approvals, vendor replies, problems, deliveries and inspections
due are also emailed to admins and managers (`NOTIFY_TEAM_BY_EMAIL=false` to stop; links use `APP_URL`, which
defaults to the first `ALLOWED_ORIGINS` entry). Admins can run the check at once with `POST /system/reminders/run`.

## Reports

Admins and managers get a **Reports** page: money spent per month, by category and by property, how much was saved
against catalog prices, what's waiting to be ordered, and the typical days from first inspection to guest-ready.
Each vendor has a scorecard (replies, reply time, orders won, price against catalog, delivery time), also shown on
the Vendors page. API: `GET /reports/summary?months=12`, `GET /reports/vendors`, `GET /reports/purchases.csv`
(every ordered line, for a spreadsheet).

## Owner link

On a property page, **Share with owner** makes a private link (`/owner/p/{token}`) the owner can open without
signing in. It shows the progress steps, what's still to do, last and next inspection, money spent and recent
inspection photos, but never which vendors are used. The link can be emailed to the owner, copied, or turned off
(`POST` / `DELETE /properties/{id}/owner-link`).

## Install on a phone, and offline

The web app is installable (Add to Home Screen) and caches itself plus the last data it loaded, so pages still open
with a weak signal; a banner says when you're offline. An inspection in progress is saved on the device as you go
and comes back if the page is closed (photos have to be added again). Sending still needs a connection.

## Run locally

```bash
python -m venv venv
venv\Scripts\activate            # Windows
pip install -r requirements.txt
copy .env.example .env           # edit it
uvicorn app.main:app --reload --port 8010
```

- API docs: http://localhost:8010/docs
- Web app: see `../web/README.md` (React)

## Tests

```bash
pytest -q
```

## Production notes

- Use Postgres (`DATABASE_URL`). Tables are created and updated on start-up by the Alembic migrations in
  `alembic/versions/` (see *Changing the database* below). Databases from before Alembic are upgraded automatically.
- Render's free plan puts the API to sleep after 15 idle minutes, and the first request then takes about a minute.
  `KEEP_AWAKE_MINUTES=10` (set in `render.yaml`) makes the API call its own `/health` so it stays awake, and
  `.github/workflows/keep-awake.yml` wakes it every 14 minutes in case it fell asleep anyway. One always-on
  service fits in Render's 750 free hours a month. A paid plan doesn't sleep; then set `KEEP_AWAKE_MINUTES=0`.
- Set `JWT_SECRET` to a long random value and change the admin password after first sign-in.
- Photos are shrunk to at most 1600 px (JPEG) and kept in the database (`stored_files`), so they survive deploys
  on hosts whose disk resets (like Render's free plan). Each photo is about 200–400 KB; served at `/media/{key}`.
- Catalog prices are estimates. Update them with `PATCH /catalog/{id}` to match your suppliers.

## Changing the database

After changing `app/models.py`, make a migration and commit it with the change:

```bash
cd readiness_api
alembic revision --autogenerate -m "add vendor rating"
```

Read the new file in `alembic/versions/` first. Autogenerate can't tell a rename from a drop-and-add, and it
doesn't add new values to an existing Postgres enum; write those steps by hand. The app applies new migrations
when it starts, so a deploy is all it takes. `pytest` fails if the models and the migrations don't match.

## Amazon.in product discovery (optional)

Set `TAVILY_API_KEY` and `ANTHROPIC_API_KEY` in the API service environment. Amazon discovery uses Tavily Search to retrieve Amazon.in candidates and Claude Haiku (`AMAZON_HAIKU_MODEL`, default `claude-haiku-4-5`) to rank and structure those candidates. The app accepts only Amazon.in product URLs with an ASIN parsed from a `/dp/` or `/gp/product/` URL. A price is shown only when it can be parsed from the returned source snippet.

After the complete buying plan is approved, staff can search Amazon products from the buying-plan screen and create a multi-item Amazon cart handoff. The handoff opens an Amazon.in cart URL in the staff member's browser. Amazon may reject or partially process the request; the app does not claim that items were added, and it does not automate checkout or payment. Staff must verify the cart, seller, price, availability, delivery address and quantity on Amazon, then use the existing purchase confirmation and tracking workflow after the purchase is actually completed.

The cart URL flow is experimental until tested with real Amazon.in ASINs in a signed-in browser. Do not store Amazon passwords, OTPs, cookies, or payment details in the app.


## Amazon India authenticated cart automation

The approved purchase-plan flow can use a Browserless authenticated profile to open verified Amazon India product pages, set the requested quantity, click **Add to Cart**, and inspect the Amazon cart for each ASIN and quantity. It stops before checkout and payment. Amazon sign-in, MFA, CAPTCHA, or other verification challenges are not bypassed; the operation stops and asks an administrator to refresh/verify the session manually.

Set these environment variables on the API server (local `.env` for development and the same variables in Render for production):

```env
BROWSERLESS_API_KEY=your_private_browserless_api_token
BROWSERLESS_PROFILE=amazon-in
BROWSERLESS_REGION=production-sfo.browserless.io
BROWSERLESS_SESSION_TIMEOUT_MS=120000
```

The Browserless profile must already exist under the same API token. Keep the token in `.env` / the hosting provider's secret environment settings; never commit it or put it in `.env.example`. Install dependencies with `pip install -r requirements.txt`.

When an approved buying plan is confirmed, only lines assigned to Amazon are searched and passed to the Browserless session. Non-Amazon marketplace lines are returned separately and are not sent to Amazon. A product is reported as verified only when its ASIN and requested quantity can be read in the visible cart. The admin must review the cart, seller, price, delivery details, and complete checkout manually. Cart preparation does not mark any purchase request as bought, delivered, or installed.
