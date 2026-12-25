from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore", populate_by_name=True)

    db_host: str = "localhost"
    db_port: int = 5432
    app_env: str = "development"
    app_db_name: str
    app_db_user: str
    app_db_password: str
    demo_user_password: SecretStr | None = None
    frontend_origin: str = Field(
        default="http://localhost:3000",
        min_length=1,
        max_length=2048,
        description="Comma-separated exact browser origins allowed by CORS.",
    )
    visitor_session_ttl_hours: int = Field(default=24, gt=0, le=168)
    visitor_session_max_messages: int = Field(default=100, gt=0)
    visitor_memory_max_messages: int = Field(default=20, gt=0, le=100)
    visitor_message_max_length: int = Field(default=4000, gt=0, le=20000)
    jwt_secret_key: SecretStr | None = None
    jwt_access_token_ttl_minutes: int = Field(default=30, gt=0, le=1440)
    refresh_token_ttl_days: int = Field(default=7, gt=0, le=90)
    llm_provider: Literal["ollama"] = "ollama"
    # Selected local model for the SmartCampus pilot.
    llm_model: str = Field(default="qwen3:8b", min_length=1, max_length=120)
    llm_base_url: str = Field(
        default="http://localhost:11434",
        validation_alias=AliasChoices("LLM_BASE_URL", "OLLAMA_BASE_URL"),
    )
    llm_api_key: SecretStr | None = None
    api_access_token: SecretStr | None = None
    llm_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    llm_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    llm_max_output_tokens: int = Field(default=512, ge=1, le=2048)
    llm_context_tokens: int = Field(default=8192, ge=2048, le=131072)
    llm_context_safety_tokens: int = Field(default=512, ge=0, le=8192)
    llm_temperature: float = Field(default=0.2, ge=0, le=2)
    llm_keep_alive: str = Field(default="10m", min_length=1, max_length=32)
    llm_max_retries: int = Field(default=1, ge=0, le=1)
    llm_retry_backoff_seconds: float = Field(default=0.25, ge=0, le=2)
    llm_concurrency_limit: int = Field(default=2, ge=1, le=32)
    llm_queue_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    llm_rate_limit_per_minute: int = Field(default=0, ge=0, le=10000)
    llm_warmup_on_startup: bool = False
    log_llm_content: bool = False
    # SA-45 document chunking and Ollama embeddings.
    embedding_model: str = Field(default="bge-m3", min_length=1, max_length=120)
    embedding_dimension: int = Field(default=1024, gt=0, le=16000)
    embedding_batch_size: int = Field(default=32, gt=0, le=512)
    chunk_size: int = Field(default=1200, gt=0, le=100000)
    chunk_overlap: int = Field(default=200, ge=0, le=99999)
    rag_top_k: int = Field(default=5, ge=1, le=50)
    rag_min_score: float = Field(default=0.0, ge=-1.0, le=1.0)
    rag_context_max_chars: int = Field(default=10000, ge=256, le=50000)
    agent_max_tool_calls_per_turn: int = Field(default=3, ge=1, le=10)
    agent_tool_calls_per_minute: int = Field(default=20, ge=1, le=1000)
    agent_identical_tool_calls_per_minute: int = Field(default=3, ge=1, le=50)
    agent_confirmation_ttl_minutes: int = Field(default=15, ge=1, le=120)
    # SA-42: official document files live in SeaweedFS (S3 API), not in PostgreSQL.
    s3_endpoint_url: str = Field(default="http://localhost:8333", min_length=1)
    # Address put in temporary download links when the browser cannot reach
    # s3_endpoint_url (e.g. the backend container uses http://seaweedfs:8333).
    s3_public_endpoint_url: str | None = None
    s3_access_key: SecretStr | None = None
    s3_secret_key: SecretStr | None = None
    s3_bucket: str = Field(default="smartcampus-documents", min_length=3, max_length=63)
    s3_region: str = Field(default="us-east-1", min_length=1)
    document_max_upload_mb: int = Field(default=20, gt=0, le=200)
    # SA-49: Celery task queue (Redis) for document indexing. Empty = jobs are
    # only recorded in document_sync_job and nothing is sent (tests, CI).
    celery_broker_url: str | None = None
    # Jobs still pending after this delay are sent again by Celery beat.
    sync_resend_after_seconds: int = Field(default=60, ge=10, le=3600)
    # SA-50: a job failed for a temporary reason is retried automatically
    # (after 1, 5, 15 then 60 min) until it has run this many times.
    sync_max_attempts: int = Field(default=5, ge=1, le=20)
    # A job still running after this delay is considered interrupted (worker
    # stopped) and is retried.
    sync_running_timeout_seconds: int = Field(default=1800, ge=60, le=86400)

    @field_validator(
        "s3_access_key", "s3_secret_key", "s3_public_endpoint_url", "celery_broker_url", mode="before"
    )
    @classmethod
    def empty_storage_values_are_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("frontend_origin", mode="before")
    @classmethod
    def validate_frontend_origins(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("FRONTEND_ORIGIN must be a comma-separated string of exact origins.")
        origins = [item.strip().rstrip("/") for item in value.split(",") if item.strip()]
        if not origins:
            raise ValueError("FRONTEND_ORIGIN must contain at least one browser origin.")

        normalized: list[str] = []
        for origin in origins:
            parsed = urlsplit(origin)
            try:
                _ = parsed.port
            except ValueError as exc:
                raise ValueError("FRONTEND_ORIGIN contains an invalid port.") from exc
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.hostname == "*"
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("FRONTEND_ORIGIN entries must be exact HTTP(S) origins without paths.")
            if origin not in normalized:
                normalized.append(origin)
        return ",".join(normalized)

    @property
    def frontend_origins(self) -> list[str]:
        """Return explicit CORS origins from the backward-compatible env field."""
        return [origin for origin in self.frontend_origin.split(",") if origin]

    @field_validator("api_access_token", "llm_api_key", "jwt_secret_key", mode="before")
    @classmethod
    def normalize_optional_secrets(cls, value: object, info: ValidationInfo) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if info.field_name in {"api_access_token", "jwt_secret_key"}:
            secret = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
            if len(secret) < 32:
                raise ValueError(f"{info.field_name.upper()} must contain at least 32 characters.")
        return value

    @model_validator(mode="after")
    def chunk_overlap_is_smaller_than_size(self) -> "Settings":
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("CHUNK_OVERLAP must be smaller than CHUNK_SIZE.")
        return self

    @model_validator(mode="after")
    def context_window_leaves_room_for_input(self) -> "Settings":
        if self.llm_context_tokens <= self.llm_max_output_tokens + self.llm_context_safety_tokens:
            raise ValueError(
                "LLM_CONTEXT_TOKENS must exceed LLM_MAX_OUTPUT_TOKENS plus "
                "LLM_CONTEXT_SAFETY_TOKENS."
            )
        return self

    @model_validator(mode="after")
    def content_logs_only_in_local_environments(self) -> "Settings":
        env = self.app_env.lower()
        is_local = env in {"development", "dev", "test"}
        if self.log_llm_content and not is_local:
            raise ValueError("LLM content logging is available only in development or test environments.")
        if not is_local and self.jwt_secret_key is None:
            raise ValueError("JWT_SECRET_KEY must be configured outside local development or test.")
        if env in {"production", "prod"}:
            if self.api_access_token is None:
                raise ValueError("API_ACCESS_TOKEN must be configured outside local development.")
            if self.s3_access_key is None or self.s3_secret_key is None:
                raise ValueError("S3_ACCESS_KEY and S3_SECRET_KEY must be configured outside local development.")
        return self

    @property
    def effective_jwt_secret(self) -> str:
        if self.jwt_secret_key is not None:
            return self.jwt_secret_key.get_secret_value()
        return "smartcampus-dev-only-jwt-secret-change-in-production"

    @property
    def database_url(self) -> URL:
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.app_db_user,
            password=self.app_db_password,
            host=self.db_host,
            port=self.db_port,
            database=self.app_db_name,
        )


settings = Settings()
