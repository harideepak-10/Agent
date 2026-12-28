"""All settings come from environment variables (or a .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from .marketplaces import country_code, currency_for, sites_for

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


def _list(name: str) -> list[str]:
    return [v.strip() for v in os.getenv(name, "").split(",") if v.strip()]


# The home market. Sets the default shops and currency; each property's own country overrides it where known.
_COUNTRY = country_code(os.getenv("MARKET_COUNTRY", "CA"))


@dataclass
class Settings:
    # --- core ---
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./readiness.db")
    public_base_url: str = os.getenv("PUBLIC_BASE_URL", "http://localhost:8010").rstrip("/")
    api_keys: list[str] = field(default_factory=lambda: _list("API_KEYS"))   # empty = auth off (dev only)
    allowed_origins: list[str] = field(default_factory=lambda: _list("ALLOWED_ORIGINS") or ["*"])
    # The team web app's address, for links in team emails. Defaults to the first ALLOWED_ORIGINS entry.
    app_url: str = (os.getenv("APP_URL") or next((o for o in _list("ALLOWED_ORIGINS") if o != "*"), "")).rstrip("/")
    upload_dir: str = os.getenv("UPLOAD_DIR", "./uploads")
    currency: str = os.getenv("CURRENCY") or currency_for(_COUNTRY)
    company_name: str = os.getenv("COMPANY_NAME", "Our team")

    # --- accounts ---
    jwt_secret: str = os.getenv("JWT_SECRET", "dev-only-change-me")
    jwt_hours: int = int(os.getenv("JWT_HOURS", "12"))
    # First admin, created on start-up when there are no users yet.
    admin_email: str = os.getenv("ADMIN_EMAIL", "")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "")
    admin_name: str = os.getenv("ADMIN_NAME", "Admin")

    # --- AI ---
    llm_provider: str = os.getenv("LLM_PROVIDER", "anthropic")   # anthropic | groq | none
    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    anthropic_model: str = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    groq_api_key: str = os.getenv("GROQ_API_KEY", "")
    groq_model: str = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    # Amazon discovery: Tavily retrieves live candidates; Claude Haiku structures/ranks them.
    tavily_api_key: str = os.getenv("TAVILY_API_KEY", "")
    amazon_haiku_model: str = os.getenv("AMAZON_HAIKU_MODEL", "claude-haiku-4-5")
    # Browserless authenticated Amazon India profile for approved cart preparation.
    browserless_api_key: str = os.getenv("BROWSERLESS_API_KEY", "")
    browserless_profile: str = os.getenv("BROWSERLESS_PROFILE", "amazon-in")
    browserless_region: str = os.getenv("BROWSERLESS_REGION", "production-sfo.browserless.io")
    browserless_session_timeout_ms: int = int(os.getenv("BROWSERLESS_SESSION_TIMEOUT_MS", "120000"))
    # Only this designated admin may receive an interactive private Amazon session URL.
    browserless_live_login_email: str = os.getenv("BROWSERLESS_LIVE_LOGIN_EMAIL", os.getenv("ADMIN_EMAIL", ""))
    # Opt-in, server-only login credentials for the designated purchasing administrator.
    amazon_auto_login: bool = os.getenv("AMAZON_AUTO_LOGIN", "false").strip().lower() in ("true", "1", "yes")
    amazon_email: str = field(default_factory=lambda: os.getenv("AMAZON_EMAIL", ""), repr=False)
    amazon_password: str = field(default_factory=lambda: os.getenv("AMAZON_PASSWORD", ""), repr=False)

    # --- purchasing ---
    # If a vendor's quote is more than this % above the approved estimate, it needs re-approval.
    quote_tolerance_percent: float = float(os.getenv("QUOTE_TOLERANCE_PERCENT", "10"))
    # Send each purchase request to every vendor serving the city and compare their quotes.
    compare_quotes: bool = os.getenv("COMPARE_QUOTES", "true").lower() == "true"
    # Online shops the AI checks prices on (Anthropic web search).
    # best_price: vendors send prices by a deadline, then the cheapest of vendors / online / catalog wins.
    # first_accept: the first vendor to accept an item at the catalog price gets it.
    pricing_mode: str = os.getenv("PRICING_MODE", "best_price").strip().lower()
    vendor_reply_hours: float = float(os.getenv("VENDOR_REPLY_HOURS", "24"))
    # Courier tracking (any carrier AfterShip supports: Canada Post, UPS, FedEx, Royal Mail, Delhivery, …)
    # for online purchases and vendor shipments.
    aftership_api_key: str = os.getenv("AFTERSHIP_API_KEY", "")
    aftership_base: str = os.getenv("AFTERSHIP_BASE", "https://api.aftership.com/tracking/2025-07").rstrip("/")
    # Lets AfterShip push courier updates to POST /webhooks/tracking (header X-Webhook-Secret). Empty = off.
    aftership_webhook_secret: str = os.getenv("AFTERSHIP_WEBHOOK_SECRET", "")
    tracking_refresh_minutes: int = int(os.getenv("TRACKING_REFRESH_MINUTES", "120"))
    # Free hosting (Render free plan) puts the API to sleep after 15 idle minutes. When this is above 0 the API
    # calls its own public /health this often so it stays awake. 0 = off (the default; local runs don't need it).
    keep_awake_minutes: int = int(os.getenv("KEEP_AWAKE_MINUTES", "0"))
    # Reminders and notifications (checked every REMINDER_CHECK_MINUTES while the API runs).
    reminder_check_minutes: int = int(os.getenv("REMINDER_CHECK_MINUTES", "15"))
    approval_reminder_hours: float = float(os.getenv("APPROVAL_REMINDER_HOURS", "24"))   # plan waiting for approval
    vendor_reminder_hours: float = float(os.getenv("VENDOR_REMINDER_HOURS", "24"))       # vendor hasn't replied (fixed price)
    install_reminder_days: float = float(os.getenv("INSTALL_REMINDER_DAYS", "2"))        # delivered, not installed
    reinspect_every_days: int = int(os.getenv("REINSPECT_EVERY_DAYS", "90"))             # 0 = no re-inspections
    # Email important notifications to admins and managers (only when SMTP is set up).
    notify_team_by_email: bool = os.getenv("NOTIFY_TEAM_BY_EMAIL", "true").lower() == "true"
    # Inspection photos the AI looks at (Anthropic only). 0 = notes only.
    ai_photo_limit: int = int(os.getenv("AI_PHOTO_LIMIT", "8"))
    # Optional India-only procurement demo; never changes property addresses or historical currencies.
    purchasing_market_override: str = os.getenv("PURCHASING_MARKET_OVERRIDE", "").strip().upper()
    # Shops checked for the home market. Defaults come from app/marketplaces.py for MARKET_COUNTRY.
    online_price_sites: list[str] = field(default_factory=lambda: _list("ONLINE_PRICE_SITES") or sites_for(_COUNTRY))
    market_country: str = _COUNTRY                              # two-letter code, used for web search location
    # Countries the team buys for, e.g. "CA,US,IN". A property's country picks its shops and currency
    # when it is in this list; anything else uses MARKET_COUNTRY.
    supported_countries: list[str] = field(default_factory=lambda: [country_code(c) for c in _list("SUPPORTED_COUNTRIES")]
                                           or [_COUNTRY])
    price_flag_pct: float = float(os.getenv("PRICE_FLAG_PCT", "25"))   # flag items this much above the typical price
    anthropic_web_search_tool: str = os.getenv("ANTHROPIC_WEB_SEARCH_TOOL", "web_search_20250305")
    # --- approvals and gap checks ---
    # A buying plan worth more than this (in the plan's currency) needs an admin to approve it; a manager can't.
    # 0 = off, so managers and admins approve everything as before.
    approval_admin_above: float = float(os.getenv("APPROVAL_ADMIN_ABOVE", "0"))
    # Rejecting a plan must come with a reason. Off by default.
    require_reject_reason: bool = os.getenv("REQUIRE_REJECT_REASON", "false").lower() == "true"
    # Before approval the agent compares the plan with the checklist and lists what is missing or doubled.
    # With this on, a plan that still has missing checklist items can't be approved until someone clears them.
    block_approval_on_gaps: bool = os.getenv("BLOCK_APPROVAL_ON_GAPS", "false").lower() == "true"
    # The same item type ordered again for a property within this many days is flagged as a possible duplicate.
    duplicate_window_days: int = int(os.getenv("DUPLICATE_WINDOW_DAYS", "30"))
    # Onboarding steps left open this many days past their due date are reported as overdue.
    onboarding_overdue_days: int = int(os.getenv("ONBOARDING_OVERDUE_DAYS", "3"))
    # --- automation ---
    # A new property gets its onboarding checklist straight away, with "Agreement signed" ticked
    # (a property can only be added once the agreement is signed). Turn off to start each one by hand.
    auto_start_onboarding: bool = os.getenv("AUTO_START_ONBOARDING", "true").lower() == "true"
    # Onboarding steps tick themselves as things happen (inspection submitted, plan approved, goods
    # delivered, items installed), not only when someone opens the tab.
    onboarding_auto_sync: bool = os.getenv("ONBOARDING_AUTO_SYNC", "true").lower() == "true"
    # Save a dated copy of a property's order record when a plan is approved, an order is confirmed,
    # goods are delivered or items are installed.
    order_record_snapshots: bool = os.getenv("ORDER_RECORD_SNAPSHOTS", "true").lower() == "true"
    # Email the order record (CSV attached) to these addresses when one of the events below happens.
    # Empty = nobody is emailed. Needs the SMTP settings below.
    order_record_emails: list[str] = field(default_factory=lambda: _list("ORDER_RECORD_EMAILS"))
    # Which events send the email: plan_approved, confirmed, delivered, installed.
    order_record_email_events: list[str] = field(
        default_factory=lambda: _list("ORDER_RECORD_EMAIL_EVENTS") or ["plan_approved", "delivered"])
    # After an inspection is analysed, draft purchase requests automatically (still need approval).
    auto_create_requests: bool = os.getenv("AUTO_CREATE_REQUESTS", "true").lower() == "true"
    max_photo_mb: int = int(os.getenv("MAX_PHOTO_MB", "10"))

    # --- Listing Builder / Guesty ---
    guesty_client_id: str = os.getenv("GUESTY_CLIENT_ID", "")
    guesty_client_secret: str = os.getenv("GUESTY_CLIENT_SECRET", "")
    guesty_api_base: str = os.getenv("GUESTY_API_BASE", "https://open-api.guesty.com/v1").rstrip("/")
    guesty_base_price: float = float(os.getenv("GUESTY_BASE_PRICE", "0"))
    guesty_timezone: str = os.getenv("GUESTY_TIMEZONE", "")
    guesty_min_nights: int = int(os.getenv("GUESTY_MIN_NIGHTS", "1"))
    guesty_max_nights: int = int(os.getenv("GUESTY_MAX_NIGHTS", "45"))
    listing_notification_email: str = os.getenv("LISTING_NOTIFICATION_EMAIL", "")
    google_drive_api_key: str = os.getenv("GOOGLE_DRIVE_API_KEY", "")

    # --- email (SMTP) ---
    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_from: str = os.getenv("SMTP_FROM", "")
    smtp_use_tls: bool = os.getenv("SMTP_USE_TLS", "true").lower() == "true"

    # --- WhatsApp (Meta WhatsApp Cloud API) ---
    whatsapp_token: str = os.getenv("WHATSAPP_TOKEN", "")
    whatsapp_phone_number_id: str = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
    # Business-initiated messages need an approved template. Body params: vendor name, request no., link.
    whatsapp_template: str = os.getenv("WHATSAPP_TEMPLATE", "")
    whatsapp_template_lang: str = os.getenv("WHATSAPP_TEMPLATE_LANG", "en")
    whatsapp_api_version: str = os.getenv("WHATSAPP_API_VERSION", "v21.0")

    # --- online store (see app/stores/rest_store.py for the expected API) ---
    store_api_base: str = os.getenv("STORE_API_BASE", "").rstrip("/")
    store_api_key: str = os.getenv("STORE_API_KEY", "")
    store_webhook_secret: str = os.getenv("STORE_WEBHOOK_SECRET", "")


settings = Settings()
