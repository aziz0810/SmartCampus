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
    assert config.rag_top_k == 5
    assert config.rag_min_score == 0.0


def test_chunk_overlap_must_be_smaller_than_chunk_size():
    with pytest.raises(ValidationError):
        _settings(chunk_size=200, chunk_overlap=200)


@pytest.mark.parametrize("value", [0, 51])
def test_rag_top_k_must_be_between_one_and_fifty(value):
    with pytest.raises(ValidationError):
        _settings(rag_top_k=value)


@pytest.mark.parametrize("value", [-1.01, 1.01])
def test_rag_min_score_must_be_a_cosine_similarity(value):
    with pytest.raises(ValidationError):
        _settings(rag_min_score=value)


def test_rag_context_max_chars_defaults_and_bounds():
    assert _settings().rag_context_max_chars == 10000
    for value in (255, 50001):
        with pytest.raises(ValidationError):
            _settings(rag_context_max_chars=value)
