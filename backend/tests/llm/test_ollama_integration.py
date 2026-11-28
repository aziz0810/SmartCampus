import asyncio
import os

import httpx
import pytest

from app.config import settings
from app.llm.ollama import OllamaChatProvider


@pytest.mark.integration
def test_configured_local_ollama_model_answers_when_opted_in():
    if os.getenv("RUN_OLLAMA_INTEGRATION") != "1":
        pytest.skip("Set RUN_OLLAMA_INTEGRATION=1 to opt into a real local model call.")

    try:
        tags_response = httpx.get(f"{settings.llm_base_url.rstrip('/')}/api/tags", timeout=3)
        tags_response.raise_for_status()
        installed = {item.get("name") for item in tags_response.json().get("models", [])}
    except (httpx.HTTPError, ValueError):
        pytest.skip("Local Ollama is not reachable.")

    model = next((candidate for candidate in (settings.llm_model, settings.llm_fallback_model) if candidate in installed), None)
    if model is None:
        pytest.skip("Neither configured model is installed in local Ollama.")

    async def run() -> None:
        provider = OllamaChatProvider(
            settings.llm_base_url,
            connect_timeout_seconds=settings.llm_connect_timeout_seconds,
            request_timeout_seconds=settings.llm_timeout_seconds,
        )
        try:
            response = await provider.chat(
                model=model,
                messages=[{"role": "user", "content": "Reply with one short greeting."}],
                temperature=0,
                max_output_tokens=16,
                keep_alive="1m",
            )
            assert response.text.strip()
        finally:
            await provider.close()

    asyncio.run(run())
