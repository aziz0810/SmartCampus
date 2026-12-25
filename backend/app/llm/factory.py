from pathlib import Path

from app.config import Settings, settings
from app.llm.ollama import OllamaChatProvider
from app.llm.service import ChatService

PROMPT_FILE = Path(__file__).resolve().parent / "prompts" / "system_orientation_v1.md"


def create_chat_service(config: Settings = settings) -> ChatService:
    system_prompt = PROMPT_FILE.read_text(encoding="utf-8")
    provider = OllamaChatProvider(
        config.llm_base_url,
        connect_timeout_seconds=config.llm_connect_timeout_seconds,
        request_timeout_seconds=config.llm_timeout_seconds,
        context_tokens=config.llm_context_tokens,
    )
    return ChatService(
        provider=provider,
        system_prompt=system_prompt,
        model=config.llm_model,
        temperature=config.llm_temperature,
        max_output_tokens=config.llm_max_output_tokens,
        keep_alive=config.llm_keep_alive,
        max_retries=config.llm_max_retries,
        retry_backoff_seconds=config.llm_retry_backoff_seconds,
        concurrency_limit=config.llm_concurrency_limit,
        queue_timeout_seconds=config.llm_queue_timeout_seconds,
        rate_limit_per_minute=config.llm_rate_limit_per_minute,
        context_tokens=config.llm_context_tokens,
        context_safety_tokens=config.llm_context_safety_tokens,
    )
