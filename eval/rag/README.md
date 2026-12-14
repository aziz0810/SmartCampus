## SA-57: source-backed retrieval benchmark

For the real-source retrieval benchmark, use [`sa57/README.md`](sa57/README.md),
which contains 60 questions backed by pinned official IIT documents and an
isolated PostgreSQL evaluation corpus. The fictional `corpus.json` and its
54 French questions below are retained for the SA-58 answer-evaluation run;
they are not official IIT or ISB data.

# Évaluation du RAG

Jeu synthétique pour mesurer la recherche et la qualité des réponses de `POST /api/v1/rag/answer`.

## Jeu synthétique pour l'évaluation des réponses

| Fichier | Contenu |
|---|---|
| `corpus.json` | 6 documents **fictifs** (15 pages) : frais, admission, dossier et calendrier, formations du département informatique, prérequis, règlement des études. Les montants reprennent les valeurs fictives de `backend/seed/demo_catalog.json`. Ce ne sont pas des documents officiels. |
| `questions.jsonl` | 54 questions en français : 44 avec une réponse dans le corpus, 10 sans réponse connue (`hors_corpus`). |
| `dataset.py` | Chargement et contrôle de cohérence du jeu. |

Chaque question indique :

- `topic` : `formations`, `prerequis`, `admission`, `tarifs`, `calendrier`, `reglement` ou `hors_corpus` ;
- `answerable` : `false` si le corpus ne contient pas la réponse. L'assistant doit alors dire qu'il ne peut pas confirmer l'information, sans citer de source ;
- `sources` : les pages qui permettent de répondre (`doc` = clé du document, `page`) ;
- `facts` : les éléments qu'une bonne réponse doit contenir (par exemple `"2 700 DT"`). Chacun figure mot pour mot dans une page source ; les nombres sont comparés sans espaces (`2 700` = `2700`).

```json
{"id": "rag-001", "topic": "tarifs", "question": "Combien coûte la licence en génie logiciel par an ?", "answerable": true, "sources": [{"doc": "frais-2026", "page": 1}], "facts": ["2 700 DT"]}
```

Les questions sans réponse sont choisies pour être proches du corpus : examens du deuxième semestre (seul le premier est daté), paiement par carte, nombre de places, etc.

Vérifier le jeu après une modification (aussi lancé par `backend/tests/rag/test_rag_eval_set.py`) :

```powershell
.\.venv\Scripts\python.exe -m eval.rag.dataset
```

Le contrôle vérifie que chaque page source existe, que chaque fait est bien dans sa page, qu'il n'y a pas de doublon et qu'il y a au moins 8 questions sans réponse.

## Lancer l'évaluation (SA-58)

`run.py` charge le corpus dans PostgreSQL comme documents publiés d'un établissement temporaire, l'indexe avec le vrai modèle d'embeddings, pose les questions puis supprime tout ce qu'il a créé. Il faut PostgreSQL et Ollama (`bge-m3`, et `qwen3:8b` pour les réponses).

```powershell
# recherche seule : compare plusieurs découpages (hit@1/3/5, MRR, seuil de score)
.\.venv\Scripts\python.exe -m eval.rag.run
# avec les réponses de answer_question (le code de POST /api/v1/rag/answer)
.\.venv\Scripts\python.exe -m eval.rag.run --answers --chunks 1200:200 --top-k 5
```

Une réponse est correcte si elle contient tous les `facts`, cite une page attendue et est sourcée. Une question sans réponse est correcte si l'assistant ne cite aucune source. Les résultats sont enregistrés dans `results/` et analysés dans [SA58.md](SA58.md).
