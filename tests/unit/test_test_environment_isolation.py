"""Local pytest cannot inherit remote services or payment credentials."""

from sellable.config import Settings


def test_pytest_uses_local_sandbox_configuration() -> None:
    settings = Settings.from_environment()

    assert settings.environment == "development"
    assert settings.database_url.startswith("sqlite+pysqlite:///")
    assert settings.payment_provider == "simulated"
    assert settings.llm_provider == "mock"
    assert not settings.supabase_is_configured
    assert not settings.razorpay_is_configured
    assert not settings.stripe_secret_key
    assert not settings.stripe_webhook_secret
    assert not settings.shipping_webhook_secret
    assert not settings.llm_api_key
    assert not settings.admin_api_key
    assert not settings.agent_hmac_secret
    assert not settings.agent_api_key_hashes
    assert not settings.acp_enabled
    assert not settings.maintenance_worker_enabled
