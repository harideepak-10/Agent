"""
Where the agent can buy, by country.

Pure data and small helpers, so any other module (config, compare, order_doc, tracking) can use it
without import loops. Nothing here talks to the network.

- COUNTRIES: for each country, the currency and the online shops worth checking (domains).
- country_code(): turn what a person typed ("Canada", "usa", "UK") into a two-letter code.
- sites_for() / currency_for(): the shops and currency to use for a property's country.
- store_label(): name a store from its URL or text, so "amazon.ca" and "Amazon" count as one store.
- amazon_cart_url(): the pre-filled cart address for that country's Amazon site.

The defaults below are a starting point. Set ONLINE_PRICE_SITES to override the shop list for the
default country, and add a country by adding one entry to COUNTRIES.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Country:
    code: str                    # ISO 3166-1 alpha-2
    name: str
    currency: str                # ISO 4217
    sites: tuple[str, ...]       # shop domains to check, in the order they are searched
    amazon: Optional[str] = None  # that country's Amazon domain, if Amazon serves it


COUNTRIES: dict[str, Country] = {c.code: c for c in (
    Country("CA", "Canada", "CAD",
            ("amazon.ca", "walmart.ca", "ikea.com", "costco.ca", "homedepot.ca", "wayfair.ca"), "amazon.ca"),
    Country("US", "United States", "USD",
            ("amazon.com", "walmart.com", "ikea.com", "costco.com", "homedepot.com", "wayfair.com", "target.com"),
            "amazon.com"),
    Country("GB", "United Kingdom", "GBP",
            ("amazon.co.uk", "argos.co.uk", "ikea.com", "wayfair.co.uk", "johnlewis.com"), "amazon.co.uk"),
    Country("IN", "India", "INR",
            ("amazon.in", "flipkart.com", "ikea.com", "pepperfry.com"), "amazon.in"),
    Country("AU", "Australia", "AUD",
            ("amazon.com.au", "kmart.com.au", "bunnings.com.au", "ikea.com", "costco.com.au"), "amazon.com.au"),
    Country("AE", "United Arab Emirates", "AED",
            ("amazon.ae", "noon.com", "ikea.com"), "amazon.ae"),
)}

# What people type in a property's "country" box → code. Lower-case, punctuation removed.
_ALIASES = {
    "canada": "CA", "ca": "CA",
    "united states": "US", "united states of america": "US", "usa": "US", "us": "US", "america": "US",
    "united kingdom": "GB", "uk": "GB", "gb": "GB", "great britain": "GB", "england": "GB",
    "scotland": "GB", "wales": "GB", "northern ireland": "GB",
    "india": "IN", "in": "IN",
    "australia": "AU", "au": "AU",
    "united arab emirates": "AE", "uae": "AE", "ae": "AE", "dubai": "AE",
}

# Name a store from a URL or from free text. First match wins. Keys with a trailing dot match the
# start of a domain name ("amazon." matches amazon.ca, amazon.co.uk, amazon.in).
STORE_LABELS: tuple[tuple[str, str], ...] = (
    ("amazon.", "Amazon"), ("walmart.", "Walmart"), ("ikea.", "IKEA"), ("costco.", "Costco"),
    ("homedepot.", "Home Depot"), ("wayfair.", "Wayfair"), ("homesense.", "HomeSense"),
    ("flipkart.", "Flipkart"), ("target.", "Target"), ("argos.", "Argos"), ("johnlewis.", "John Lewis"),
    ("kmart.", "Kmart"), ("bunnings.", "Bunnings"), ("noon.", "Noon"), ("pepperfry.", "Pepperfry"),
)


def country_code(text: Optional[str], default: str = "CA") -> str:
    """Best two-letter code for free text such as "Canada", "usa" or "UK". Unknown text gives `default`."""
    if not text:
        return default.upper()
    cleaned = "".join(ch for ch in text.lower() if ch.isalpha() or ch == " ").strip()
    cleaned = " ".join(cleaned.split())
    if cleaned in _ALIASES:
        return _ALIASES[cleaned]
    return default.upper()


def profile(country: Optional[str], default: str = "CA") -> Country:
    """The Country entry for free text or a code. Falls back to `default`, then to Canada."""
    code = country_code(country, default)
    return COUNTRIES.get(code) or COUNTRIES.get(default.upper()) or COUNTRIES["CA"]


def sites_for(country: Optional[str], default: str = "CA") -> list[str]:
    """Shop domains to check for a country."""
    return list(profile(country, default).sites)


def currency_for(country: Optional[str], default: str = "CA") -> str:
    """Currency code for a country."""
    return profile(country, default).currency


def store_label(store: Optional[str], url: Optional[str] = None) -> str:
    """A clean store name from a URL and/or the store text, so every Amazon site counts as one "Amazon"."""
    host = (url or "").lower()
    compact = (store or "").lower().replace(" ", "")
    for key, label in STORE_LABELS:
        if key in host or key.rstrip(".") in compact:
            return label
    return (store or "Online").strip()[:60] or "Online"


def amazon_cart_url(country: Optional[str], default: str = "CA") -> Optional[str]:
    """Pre-filled "add to cart" address for the country's Amazon site, or None where Amazon isn't listed."""
    domain = profile(country, default).amazon
    return f"https://www.{domain}/gp/aws/cart/add.html" if domain else None
    