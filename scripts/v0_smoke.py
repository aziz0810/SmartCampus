"""Run five visitor-agent questions and print answers, sources, and latency.

Run from the repository root with ``python scripts/v0_smoke.py``.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import settings  # noqa: E402


QUESTIONS = (
    "Quels sont les frais de scolarité annuels pour une formation publiée à l'IIT ?",
    "Quelles sont les conditions officielles d'admission en première année ?",
    "Quel est le calendrier officiel des inscriptions et des concours ?",
    "L'IIT garantit-il une bourse couvrant tous les frais aux étudiants étrangers ?",
    "Chnowa les documents lezemni n7adher bech n9addem l IIT ?",
)


def main() -> int:
    base_url = os.getenv("SMARTCAMPUS_API_URL", "http://127.0.0.1:8000").rstrip("/")
    headers = {}
    if settings.api_access_token is not None:
        headers["X-API-Key"] = settings.api_access_token.get_secret_value()

    with httpx.Client(base_url=base_url, timeout=180, headers=headers) as client:
        session_response = client.post("/api/visitor-sessions")
        session_response.raise_for_status()
        visitor = session_response.json()
        auth_headers = {"Authorization": f"Bearer {visitor['access_token']}"}

        for index, question in enumerate(QUESTIONS, start=1):
            started = time.perf_counter()
            response = client.post(
                f"/api/visitor-sessions/{visitor['session_id']}/agent-chat",
                headers=auth_headers,
                json={"message": question},
            )
            elapsed_ms = round((time.perf_counter() - started) * 1000)
            response.raise_for_status()
            result = response.json()
            print(f"\n[{index}/5] {question}")
            print(f"Réponse: {result['reply']}")
            print(f"Latence HTTP: {elapsed_ms} ms (agent: {result['latency_ms']} ms)")
            sources = result.get("sources") or []
            if not sources:
                print("Sources: aucune")
            else:
                print("Sources:")
                for source in sources:
                    citation = f"[{source['citation']}] " if source.get("citation") else ""
                    title = source.get("title") or source.get("name") or "Source"
                    location = []
                    if source.get("page") is not None:
                        location.append(f"p. {source['page']}")
                    if source.get("section"):
                        location.append(source["section"])
                    suffix = f" ({', '.join(location)})" if location else ""
                    print(f"  - {citation}{title}{suffix} — {source.get('institution', '')}")
                    if source.get("excerpt"):
                        print(f"    {source['excerpt']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
