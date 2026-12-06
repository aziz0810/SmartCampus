from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.documents import DocumentPassage


def test_document_passage_embedding_uses_json_on_sqlite():
    engine = create_engine("sqlite:///:memory:")
    try:
        DocumentPassage.__table__.create(engine)
        with Session(engine) as db:
            db.add(
                DocumentPassage(
                    version_id=1,
                    chunk_index=0,
                    text="SQLite vector type test",
                    content_sha256="a" * 64,
                    embedding=[0.25] * 1024,
                    embedding_model="bge-m3",
                )
            )
            db.commit()
            stored = db.scalar(select(DocumentPassage))

        assert stored is not None
        assert len(stored.embedding) == 1024
        assert stored.embedding[0] == 0.25
    finally:
        engine.dispose()
