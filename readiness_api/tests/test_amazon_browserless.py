import pytest

from app.services import amazon_browserless


def test_browserless_connection_url_uses_profile_and_escapes_credentials(monkeypatch):
    monkeypatch.setattr(amazon_browserless.settings, "browserless_api_key", "key with spaces")
    monkeypatch.setattr(amazon_browserless.settings, "browserless_profile", "amazon-in-prod")
    monkeypatch.setattr(amazon_browserless.settings, "browserless_region", "production-sfo.browserless.io")
    url = amazon_browserless._connection_url()
    assert url == (
        "wss://production-sfo.browserless.io/?token=key%20with%20spaces&profile=amazon-in-prod"
    )


def test_browserless_requires_api_key_and_profile(monkeypatch):
    monkeypatch.setattr(amazon_browserless.settings, "browserless_api_key", "")
    monkeypatch.setattr(amazon_browserless.settings, "browserless_profile", "amazon-in")
    with pytest.raises(amazon_browserless.BrowserlessNotConfigured, match="BROWSERLESS_API_KEY"):
        amazon_browserless._connection_url()

    monkeypatch.setattr(amazon_browserless.settings, "browserless_api_key", "secret")
    monkeypatch.setattr(amazon_browserless.settings, "browserless_profile", "")
    with pytest.raises(amazon_browserless.BrowserlessNotConfigured, match="BROWSERLESS_PROFILE"):
        amazon_browserless._connection_url()


def test_browserless_is_configured_only_when_key_and_profile_exist(monkeypatch):
    monkeypatch.setattr(amazon_browserless.settings, "browserless_api_key", "secret")
    monkeypatch.setattr(amazon_browserless.settings, "browserless_profile", "amazon-in")
    assert amazon_browserless.is_configured() is True
    monkeypatch.setattr(amazon_browserless.settings, "browserless_api_key", "")
    assert amazon_browserless.is_configured() is False
