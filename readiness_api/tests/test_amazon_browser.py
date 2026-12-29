"""Offline unit tests for the active amazon_browser service."""
import pytest

from app.services import amazon_browser


class FakeLocator:
    def __init__(self, text="", visible=False, count=1):
        self.text = text
        self.visible = visible
        self.n = count

    @property
    def first(self):
        return self

    async def count(self):
        return self.n

    async def is_visible(self, timeout=None):
        return self.visible

    async def inner_text(self, timeout=None):
        return self.text


class FakePage:
    def __init__(self, url="https://www.amazon.in/", locators=None):
        self.url = url
        self.locators = locators or {}

    def locator(self, selector):
        return self.locators.get(selector, FakeLocator(count=0))


def test_browserless_ws_url_uses_profile_name_and_escapes_token(monkeypatch):
    monkeypatch.setattr(amazon_browser.settings, "browserless_api_key", "key with spaces")
    monkeypatch.setattr(amazon_browser.settings, "browserless_profile", "amazon-in")
    monkeypatch.setattr(amazon_browser.settings, "browserless_region", "production-sfo.browserless.io")
    monkeypatch.setattr(amazon_browser.settings, "browserless_session_timeout_ms", 120000)

    assert amazon_browser._browserless_ws_url() == (
        "wss://production-sfo.browserless.io/?token=key%20with%20spaces"
        "&profile=amazon-in&timeout=120000"
    )


def test_browserless_requires_api_key(monkeypatch):
    monkeypatch.setattr(amazon_browser.settings, "browserless_api_key", "")
    monkeypatch.setattr(amazon_browser.settings, "browserless_profile", "amazon-in")
    with pytest.raises(amazon_browser.AmazonBrowserError, match="BROWSERLESS_API_KEY"):
        amazon_browser._browserless_ws_url()


def test_browserless_requires_profile(monkeypatch):
    monkeypatch.setattr(amazon_browser.settings, "browserless_api_key", "token")
    monkeypatch.setattr(amazon_browser.settings, "browserless_profile", "")
    with pytest.raises(amazon_browser.AmazonBrowserError, match="BROWSERLESS_PROFILE"):
        amazon_browser._browserless_ws_url()


def test_account_label_classification():
    assert amazon_browser._classify_account_label("Hello, Deepak Account & Lists") == "signed_in"
    assert amazon_browser._classify_account_label("Hello, sign in Account & Lists") == "signed_out"
    assert amazon_browser._classify_account_label("Sign in Account & Lists") == "signed_out"
    assert amazon_browser._classify_account_label("") == "unknown"
    assert amazon_browser._classify_account_label("Account & Lists") == "unknown"


@pytest.mark.asyncio
async def test_challenge_detection_ignores_hidden_signin_form():
    page = FakePage(
        url="https://www.amazon.in/",
        locators={"#ap_email": FakeLocator(visible=False, count=1)},
    )
    assert await amazon_browser._challenge_present(page) is False


@pytest.mark.asyncio
async def test_challenge_detection_flags_visible_captcha():
    page = FakePage(
        url="https://www.amazon.in/",
        locators={"#captchacharacters": FakeLocator(visible=True, count=1)},
    )
    assert await amazon_browser._challenge_present(page) is True


@pytest.mark.asyncio
async def test_challenge_detection_flags_signin_url():
    page = FakePage(url="https://www.amazon.in/ap/signin")
    assert await amazon_browser._challenge_present(page) is True
