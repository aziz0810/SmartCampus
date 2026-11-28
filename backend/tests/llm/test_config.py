import asyncio

import pytest
from pydantic import SecretStr, ValidationError

from app.config import Settings
from app.llm.factory import create_chat_service


def _settings(**values):
    return Settings(
        _env_file=None,
        app_db_name="smartcampus",
        app_db_user="test_user",
        app_db_password="test_password",
        **values,
    )


def test_model_router_defaults_and_secrets_are_configurable():
    config = _settings()
    assert config.llm_provider == "ollama"
    assert config.llm_model == "qwen3:8b"
    assert config.llm_fallback_model == "aya"
    assert config.llm_max_output_tokens == 512
    assert config.llm_timeout_seconds == 120
    assert config.api_access_token is None

    configured = _settings(api_access_token="x" * 40, llm_api_key="future-secret")
    assert isinstance(configured.api_access_token, SecretStr)
    assert configured.api_access_token.get_secret_value() == "x" * 40
    assert configured.llm_api_key.get_secret_value() == "future-secret"
    assert _settings(api_access_token="", llm_api_key="").api_access_token is None


def test_hard_token_limit_and_access_token_strength_are_enforced():
    with pytest.raises(ValidationError):
        _settings(llm_max_output_tokens=2049)
    with pytest.raises(ValidationError):
        _settings(api_access_token="weak")


def test_content_logging_cannot_be_enabled_outside_development_or_test():
    with pytest.raises(ValidationError):
        _settings(app_env="production", log_llm_content=True)
    assert _settings(log_llm_content=True).log_llm_content is True


def test_factory_loads_versioned_orientation_prompt_and_router_models():
    async def run():
        service = create_chat_service(_settings())
        try:
            assert service.model_chain == ("qwen3:8b", "aya")
            assert "You do not currently have access to official IIT or ISB documents." in service.system_prompt
        finally:
            await service.provider.close()

    asyncio.run(run())
