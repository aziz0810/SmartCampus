import json
import logging
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.agent import agent_router, conversation_agent_router, visitor_agent_router
from app.api.auth import router as auth_router
from app.api.candidates import router as candidates_router
from app.api.catalog import router as catalog_router
from app.api.conversations import router as conversations_router
from app.api.documents import router as documents_router
from app.api.interviews import router as interviews_router
from app.api.requests import router as requests_router
from app.api.rag import router as rag_router
from app.api.responsible import admin_router, responsible_router
from app.api.visitor_sessions import router as visitor_sessions_router
from app.config import settings
from app.db import get_db
from app.lifespan import lifespan
from app.llm.errors import ChatAPIError
from app.llm.router import health_router as llm_health_router
from app.llm.router import router as llm_router

logger = logging.getLogger(__name__)

app = FastAPI(title="SmartCampus AI API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
    expose_headers=["X-Request-ID"],
)
app.include_router(visitor_sessions_router)
app.include_router(visitor_agent_router)
app.include_router(auth_router)
app.include_router(conversations_router)
app.include_router(conversation_agent_router)
app.include_router(agent_router)
app.include_router(candidates_router)
app.include_router(catalog_router)
app.include_router(requests_router)
app.include_router(interviews_router)
app.include_router(responsible_router)
app.include_router(admin_router)
app.include_router(documents_router)
app.include_router(rag_router)
app.include_router(llm_router)
app.include_router(llm_health_router)


@app.exception_handler(ChatAPIError)
async def chat_api_error_handler(request, exc: ChatAPIError) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "")
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message, "request_id": request_id}},
    )


@app.middleware("http")
async def request_id_and_security_headers(request, call_next):
    request_id = str(uuid4())
    request.state.request_id = request_id
    try:
        response = await call_next(request)
    except Exception:
        # Keep unexpected failures useful for correlation without logging a
        # request body, upstream URL, response body, or exception string.
        logger.error(json.dumps({
            "event": "unhandled_api_error",
            "request_id": request_id,
            "status": 500,
            "error_code": "internal_error",
        }, separators=(",", ":")))
        response = JSONResponse(
            status_code=500,
            content={"error": {
                "code": "internal_error",
                "message": "The request could not be completed.",
                "request_id": request_id,
            }},
        )
    response.headers["X-Request-ID"] = request_id
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe: the API process is up (does not touch the database)."""
    return {"status": "ok"}


@app.get("/health/db")
def health_db(db: Session = Depends(get_db)) -> dict[str, str]:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ok"}
