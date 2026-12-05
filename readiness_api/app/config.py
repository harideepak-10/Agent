"""All settings come from environment variables (or a .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


def _list(name: str) -> list[str]:
    return [v.strip() for v in os.getenv(name, "").split(",") if v.strip()]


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
    currency: str = os.getenv("CURRENCY", "INR")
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
    # Courier tracking (Ekart, Delhivery, Blue Dart, …) for online purchases and vendor shipments.
    aftership_api_key: str = os.getenv("AFTERSHIP_API_KEY", "")
    aftership_base: str = os.getenv("AFTERSHIP_BASE", "https://api.aftership.com/tracking/2025-07").rstrip("/")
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
    online_price_sites: list[str] = field(default_factory=lambda: _list("ONLINE_PRICE_SITES") or ["amazon.in", "flipkart.com"])
    anthropic_web_search_tool: str = os.getenv("ANTHROPIC_WEB_SEARCH_TOOL", "web_search_20250305")
    # After an inspection is analysed, draft purchase requests automatically (still need approval).
    auto_create_requests: bool = os.getenv("AUTO_CREATE_REQUESTS", "true").lower() == "true"
    max_photo_mb: int = int(os.getenv("MAX_PHOTO_MB", "10"))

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
