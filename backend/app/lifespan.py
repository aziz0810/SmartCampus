import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.llm.base import LLMError
from app.llm.factory import create_chat_service
from app.rag.factory import create_embedding_provider
from app.services.visitor_sessions import purge_expired_visitor_sessions

logger = logging.getLogger(__name__)
CLEANUP_INTERVAL_SECONDS = 300


async def _cleanup_expired_sessions() -> None:
    while True:
        try:
            await asyncio.to_thread(purge_expired_visitor_sessions)
        except SQLAlchemyError:
            logger.exception("Failed to purge expired visitor sessions.")
        await asyncio.sleep(CLEANUP_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    chat_service = create_chat_service()
    embedding_provider = create_embedding_provider()
    app.state.chat_service = chat_service
    app.state.embedding_provider = embedding_provider
    cleanup_task = asyncio.create_task(_cleanup_expired_sessions())
    try:
        if settings.llm_warmup_on_startup:
            try:
                await chat_service.provider.warmup(
                    model=chat_service.model,
                    keep_alive=chat_service.keep_alive,
                )
            except LLMError:
                logger.warning(json.dumps({
                    "event": "llm_warmup_failed",
                    "provider": settings.llm_provider,
                    "model": chat_service.model,
                }, separators=(",", ":")))
        yield
    finally:
        cleanup_task.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup_task
        try:
            await chat_service.provider.close()
        finally:
            await embedding_provider.close()
