"""Manually index one or more document versions from the backend environment."""

from __future__ import annotations

import argparse
import asyncio
import sys

from app.config import settings
from app.rag.embeddings import OllamaEmbeddingProvider
from app.services.document_passages import index_version


async def _index_versions(version_ids: list[int]) -> int:
    from app.db import SessionLocal

    provider = OllamaEmbeddingProvider(
        settings.llm_base_url,
        connect_timeout_seconds=settings.llm_connect_timeout_seconds,
        request_timeout_seconds=settings.llm_timeout_seconds,
    )
    failed = False
    try:
        for version_id in version_ids:
            with SessionLocal() as db:
                try:
                    count = await index_version(db, version_id, provider)
                    db.commit()
                except Exception as exc:
                    db.rollback()
                    print(
                        f"version {version_id}: failed ({type(exc).__name__})",
                        file=sys.stderr,
                    )
                    failed = True
                else:
                    print(f"version {version_id}: {count} passages indexed")
    finally:
        await provider.close()
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Index current published document versions.")
    parser.add_argument("version_ids", nargs="+", type=int)
    args = parser.parse_args(argv)
    return asyncio.run(_index_versions(args.version_ids))


if __name__ == "__main__":
    raise SystemExit(main())
