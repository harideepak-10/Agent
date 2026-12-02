# Property Data Collection Agent

Part of the STR property onboarding pipeline (Intake → **Data Collection** → Media → Listing Content → Pricing → Compliance → Guesty Sync).

This service talks to the property owner, collects every detail needed to list the property, validates each answer, keeps asking for what's missing, and hands a Guesty-ready payload to the Guesty Sync agent.

## Required sections

| # | Section | Required fields | Optional |
|---|---------|-----------------|----------|
| 1 | Property basics | name, type, bedrooms, bathrooms, beds, max guests | size (sq ft) |
| 2 | Address | street, city, state, postal code, country | unit |
| 3 | Owner contact | name, email, phone | emergency contact |
| 4 | Amenities | amenities list (min 3) | notes |
| 5 | House rules | check-in time, check-out time, smoking, pets, parties | quiet hours, other rules |
| 6 | Access & check-in | check-in method, access instructions | door/lockbox code |
| 7 | Wi-Fi | network name, password | |
| 8 | Parking | parking available; instructions *(only if available)* | |
| 9 | Safety | smoke detector, CO detector, fire extinguisher, first aid kit | |
| 10 | Housekeeping | cleaning provider, linens provided | trash instructions |
| 11 | Photos | photo links (min 1) | needs photographer |

All sections and fields are defined in `app/sections.py` — edit there to change what's collected.

## How it works

1. **Start** — `POST /sessions` with `property_id`, `owner_name` and any `prefill` data from the Intake agent. Returns the first message to send the owner.
2. **Owner replies** — `POST /sessions/{id}/messages` with the owner's text (from email/WhatsApp/form). The LLM extracts field values, each is validated (`app/validation.py`), and the agent replies with the next batch of questions (max 5 at a time, set by `MAX_QUESTIONS_PER_MESSAGE`).
3. **Bad answers** (invalid email, unknown property type, etc.) are rejected and asked again with the reason.
4. **Conflicts** — if the owner's answer differs from intake data, it's flagged in `/status` for ops to resolve.
5. **Ops** can fill or fix fields directly with `PATCH /sessions/{id}/fields`.
6. When all required fields are in, status → `ready_for_review`. Ops calls `POST /sessions/{id}/approve` → `approved`.
7. Guesty Sync agent reads `GET /sessions/{id}/guesty-payload`.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/sections` | Section/field schema |
| POST | `/sessions` | Start a session |
| GET | `/sessions?property_id=` | List sessions |
| POST | `/sessions/{id}/messages` | Owner message → agent reply |
| GET | `/sessions/{id}/status` | Per-section progress, rejected, conflicts |
| PATCH | `/sessions/{id}/fields` | Ops manual update |
| POST | `/sessions/{id}/approve` | Approve for listing |
| GET | `/sessions/{id}/data?mask=true` | Collected data by section |
| GET | `/sessions/{id}/guesty-payload` | Draft Guesty listing payload |
| GET | `/sessions/{id}/history` | Conversation log |

## Setup

```bash
python -m venv venv
venv\Scripts\activate            # Windows
pip install -r requirements.txt
copy .env.example .env           # then add your API key
uvicorn app.main:app --reload --port 8010
```

Open http://localhost:8010/docs to try it.

LLM: set `LLM_PROVIDER=anthropic` or `groq`. Without a key the service still runs (template questions, ops-entered data) but won't extract from owner messages.

## Tests

```bash
pytest -q
```

Tests use a fake LLM, so no API key is needed.

## Notes / next steps

- `app/guesty_mapper.py` field names are a draft — verify against Guesty Open API docs before the Sync agent goes live (especially `privateDescription`).
- Storage is SQLite (`app/store.py`); swap for Postgres/Django models when integrating.
- Sensitive fields (Wi-Fi password, door code) are masked in `/data` by default.
