import pytest
from pydantic import ValidationError

from app.config import Settings


def _settings(**values):
    return Settings(
        _env_file=None,
        app_db_name="smartcampus",
        app_db_user="test_user",
        app_db_password="test_password",
        **values,
    )


def test_embedding_and_chunking_settings_defaults():
    config = _settings()

    assert config.embedding_model == "bge-m3"
    assert config.embedding_dimension == 1024
    assert config.embedding_batch_size == 32
    assert config.chunk_size == 1200
    assert config.chunk_overlap == 200


def test_chunk_overlap_must_be_smaller_than_chunk_size():
    with pytest.raises(ValidationError):
        _settings(chunk_size=200, chunk_overlap=200)
