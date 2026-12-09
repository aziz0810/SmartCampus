# SmartCampus AI

## Développement local (SA-9)

### Avec Docker Compose (recommandé)

Prérequis : Docker Desktop avec Docker Compose v2.

1. Copier `.env.example` vers `.env` (`Copy-Item .env.example .env` dans PowerShell).
2. Remplacer les mots de passe d’exemple dans `.env`. Ne jamais versionner ce fichier.
3. Démarrer PostgreSQL/pgvector, le backend et le frontend :

   ```powershell
   docker compose --profile apps up --build -d
   ```

4. Appliquer les migrations :

   ```powershell
   docker compose exec backend alembic upgrade head
   ```

5. Ouvrir le frontend sur [http://localhost:3000](http://localhost:3000) et Swagger sur [http://localhost:8000/docs](http://localhost:8000/docs).

`docker compose up -d db` ou `make db` démarre uniquement la base. Les applications sont dans le profil `apps` ; `make up`, `make down` et `make logs` facilitent leur gestion. `make migrate` applique les migrations et `make test` lance les tests backend dans le conteneur.

Sondes de santé : `GET /health` (le processus API répond, utilisé par le healthcheck Compose) et `GET /health/db` (la base PostgreSQL est joignable).

> **Attention :** `make reset-db` supprime le volume PostgreSQL et toutes les données locales. Le script d’initialisation de la base ne s’exécute qu’au premier démarrage d’un volume vide.

### Lancement sans conteneurs applicatifs

Prérequis : Python 3.12+, Node.js 22+ et PostgreSQL/pgvector démarré.

Dans PowerShell, depuis la racine :

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
python -m uvicorn app.main:app --app-dir backend --reload
```

Dans un second terminal :

```powershell
Set-Location frontend
npm ci
npm run dev
```

Le backend lit la connexion PostgreSQL dans `.env`. Pour le lancement natif, `DB_HOST=localhost` ; dans Compose, le service backend utilise le nom DNS `db`.

Les valeurs `VISITOR_SESSION_TTL_HOURS`, `VISITOR_SESSION_MAX_MESSAGES`, `VISITOR_MEMORY_MAX_MESSAGES` et `VISITOR_MESSAGE_MAX_LENGTH` règlent les limites des sessions anonymes.

### Stockage des fichiers (SeaweedFS, SA-42)

Les fichiers des documents officiels sont stockés hors de PostgreSQL, dans SeaweedFS (API S3) ; la base garde seulement leurs informations (`document_version`).

1. Dans `.env`, renseigner `S3_ACCESS_KEY` et `S3_SECRET_KEY` avec des valeurs aléatoires, par exemple `python -c "import secrets; print(secrets.token_hex(20))"`.
2. `make storage` (ou `docker compose up -d seaweedfs`) démarre SeaweedFS sur http://localhost:8333, accessible depuis ce PC uniquement (`S3_PORT` pour changer le port). Le bucket `smartcampus-documents` est créé au premier dépôt.

Les fichiers sont privés : sans clé, SeaweedFS répond 403 ; un téléchargement passe par un lien signé temporaire. Le service `app/services/document_files.py` vérifie le vrai type (PDF ou DOCX, sinon 415) et la taille (`DOCUMENT_MAX_UPLOAD_MB`, 20 Mo par défaut, sinon 413), calcule le SHA-256, ignore un fichier identique à la version courante, puis enregistre la nouvelle version courante et un événement `version_added`. Les tests `tests/storage/test_s3_storage.py` sont ignorés si SeaweedFS n'est pas démarré.

### Visualiser la base (pgAdmin)

`make pgadmin` (ou `docker compose --profile tools up -d pgadmin`) démarre
pgAdmin sur http://localhost:5050, accessible depuis ce PC uniquement. Chacun
voit **sa propre base locale** : au démarrage, la connexion « SmartCampus
(local) » est générée à partir de `APP_DB_NAME`, `APP_DB_USER` et
`APP_DB_PASSWORD` de **son** `.env` (dans le conteneur seulement, rien n’est
versionné), donc aucun mot de passe à saisir.

Les tables sont dans *Databases → base → Schemas → public → Tables* ; clic
droit sur la base → *ERD For Database* affiche le diagramme des relations.
pgAdmin ne démarre jamais avec l’application ; l’arrêter avec
`docker compose --profile tools stop pgadmin`. Après un changement de ces
variables dans `.env`, supprimer seulement le volume de pgAdmin
(`docker compose --profile tools rm -sf pgadmin` puis
`docker volume rm smartcampus_smartcampus_pgadmin`) et relancer `make pgadmin` ;
la base n’est pas touchée.

## Catalogue public de l’IIT

Définir `SCRAPER_CONTACT_EMAIL` dans `.env` avec l’adresse de contact du projet.

Depuis la racine, installer les dépendances puis lancer le scraper depuis `backend/` :

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
Set-Location backend
..\ .venv\Scripts\python.exe -m scraper.run
```

Le scraper vérifie `robots.txt` avant les requêtes, utilise le user-agent configuré pour le projet et découvre puis suit les liens HTTPS sur `iit.tn` à partir de `BASE_URL`. Il attend au moins deux secondes entre les requêtes et limite la collecte à 40 pages, y compris les pages découvertes.

Il retire les coordonnées de contact, les panneaux de résultats étudiants et d’actualités, ainsi que les coordonnées bancaires avant d’écrire son cache local ignoré par Git. Il n’écrit pas dans PostgreSQL.

Le catalogue généré est enregistré dans `backend/seed/iit_scraped_catalog.json` et le rapport de couverture dans `backend/scraper/output/coverage.md`.

Chaque valeur contient l’URL source, la date de consultation et un hash de contenu. Le modèle ne représente pas les conditions d’admission ni les opportunités de carrière ; ces informations figurent uniquement dans le rapport de couverture.

Les données générées doivent être vérifiées par un humain avant leur chargement en base.

## Données de démonstration

Les fichiers de `data/demo/` sont fictifs et ne décrivent pas l’offre officielle de l’IIT ou de l’ISB.

Le mot de passe des comptes de démonstration n’est pas stocké dans ces fichiers. `DEMO_PASSWORD` reste vide dans `.env.example` et doit être défini localement si le chargement de comptes de démonstration le requiert.

Ne réutiliser aucun mot de passe réel.

## Sessions visiteurs (SA-25/SA-26)

`POST /api/visitor-sessions` crée une session anonyme et retourne son jeton d’accès une seule fois.

Utiliser `Authorization: Bearer <jeton>` pour consulter ou ajouter des messages et supprimer la session.

La mémoire conserve les 20 derniers messages. Le plafond est de 100 messages utilisateur par session, avec une expiration après 24 heures par défaut. Ces paramètres sont configurables dans `.env`.

Les jetons ne sont stockés qu’en empreinte côté serveur. Les sessions expirées sont inaccessibles dès leur expiration et supprimées périodiquement. Chaque création de session purge également les entrées expirées.

Le frontend conserve le jeton dans `sessionStorage` (onglet courant) et permet la suppression explicite de la session.

La génération de réponses du chatbot relève d’un ticket séparé.

## Migrations

Les migrations versionnées sont appliquées avec `alembic upgrade head` depuis `backend/` ou avec :

```powershell
docker compose exec backend alembic upgrade head
```

### Schéma initial (SA-17)

Les modèles catalogue et comptes responsables constituent une base à réconcilier avec les spécifications finales de SA-12/13/14.

Depuis `backend/`, générer et examiner la migration initiale avant de l’appliquer :

```bash
alembic revision --autogenerate -m "initial schema"
```

Relire le fichier généré dans `migrations/versions/` et le comparer au modèle de données convenu avant d’exécuter :

```bash
alembic upgrade head
```

Les migrations doivent être relues avant application sur une base partagée.

## API catalogue (SA-20/SA-21)

Lecture publique (visiteur, candidat, responsable), listes paginées avec `page`
et `size` (1 à 100) :

| Route | Contenu |
|---|---|
| `GET /api/v1/institutions` | Établissements (IIT, ISB) |
| `GET /api/v1/formations?institution=&kind=&q=` | Formations, filtrables et recherchables |
| `GET /api/v1/formations/{id}` | Détail, spécialités, prérequis |
| `GET /api/v1/formations/{id}/tuition-fees?academic_year=` | Frais de scolarité |
| `GET /api/v1/formations/{id}/admission-conditions?entry_year=&route=` | Conditions d’admission et diplômes acceptés |
| `GET /api/v1/programs?institution=&formation_id=&specialty_id=&academic_year=` | Programmes par année |
| `GET /api/v1/programs/{id}` | Détail avec matières par semestre |

`POST`/`PATCH` sur `/api/v1/formations` et `/api/v1/programs` sont réservés aux
responsables ayant la permission `academique` ou `administration` **sur
l’établissement concerné** (403 sinon, 409 en cas de doublon). Les lignes
`is_demo: true` sont fictives et ne doivent pas être présentées comme
officielles.

## Chat visiteur avec mémoire (SA-37)

`POST /api/visitor-sessions/{id}/chat` (jeton de session) enregistre le message
du visiteur, envoie au LLM les derniers messages de la mémoire temporaire comme
historique, puis enregistre la réponse. Si le modèle est indisponible, le
message du visiteur reste enregistré (503) et peut être renvoyé.

## Documents officiels (SA-41)

API des responsables sous `/api/v1/admin/documents` (les fichiers sont stockés dans SeaweedFS, voir SA-42) :

| Route | Rôle |
| --- | --- |
| `POST /api/v1/admin/documents` | Ajouter un document (brouillon) : fichier PDF/DOCX + `title`, `category`, `institution_id`, `formation_id` (optionnel), `language` |
| `GET /api/v1/admin/documents` | Lister (filtres `institution_id`, `formation_id`, `category`, `status`, pagination) |
| `GET /api/v1/admin/documents/{id}` | Consulter : informations, versions, historique |
| `PATCH /api/v1/admin/documents/{id}` | Modifier titre, catégorie, formation ou langue |
| `POST /api/v1/admin/documents/{id}/versions` | Nouvelle version (201) ; fichier identique à la version courante : 200 `unchanged: true` |
| `POST /api/v1/admin/documents/{id}/publish` | Publier un brouillon |
| `POST /api/v1/admin/documents/{id}/withdraw` | Retirer (définitif, rien n'est effacé) |
| `GET /api/v1/admin/documents/{id}/versions/{version_id}/download` | Lien de téléchargement temporaire (5 min) |

Écriture : permission `administration` ou `direction` sur l'établissement du document (403 sinon). Lecture : toute permission responsable sur cet établissement ; un document d'un autre établissement répond 404. Chaque action est enregistrée dans `document_event` (`created`, `updated`, `version_added`, `published`, `withdrawn`). Erreurs : 409 (changement d'état impossible), 413/415 (fichier trop grand / format refusé), 422, 503 (stockage indisponible).

### Extraction du texte (SA-44)

Le service `app/services/text_extraction.py` lit le fichier d'une version dans SeaweedFS et enregistre son texte, dans l'ordre de lecture, dans la table `document_section` :

| Colonne | Contenu |
| --- | --- |
| `version_id`, `position` | Version du document et ordre de la section (1, 2, 3...) |
| `page_number` | PDF : page de la section (pour citer la source) ; DOCX : vide (pas de pages fixes) |
| `heading`, `heading_level` | Titre et niveau (1-9) : signet du PDF qui commence sur la page, ou style Word « Titre N » / « Heading N » ; vide sinon |
| `text` | Texte nettoyé (espaces normalisés, mots coupés en fin de ligne recollés) ; tableaux Word ligne par ligne, cellules séparées par ` \| ` |

PDF : une section par page avec du texte. DOCX : une nouvelle section à chaque titre Word. Le résultat est noté sur la version (`extraction_status`, `extraction_note`, `extracted_at`) :

- `ok` : texte trouvé partout ;
- `partial` : certaines pages sans texte, probablement scannées (pas d'OCR) : la note donne les numéros de page ;
- `failed` : fichier corrompu, PDF protégé par mot de passe, aucun texte, ou fichier absent du stockage.

Relancer l'extraction remplace les sections de la version (pas de doublons). Si SeaweedFS est indisponible, rien n'est modifié. Pour l'instant l'extraction se lance à la main (elle sera automatique avec SA-49) :

```bash
cd backend
python -m app.services.text_extraction <version_id> [<version_id> ...]
```

### Découpage et embeddings (SA-45/46)

Les passages de recherche sont découpés depuis les sections SA-44 et leurs vecteurs sont enregistrés dans `document_passage` (1024 dimensions avec `bge-m3`). La table garde le numéro de page et le titre de section pour citer la source. Seule la version courante d'un document publié et extraite (`ok` ou `partial`) peut être indexée.

Installer le modèle d'embedding dans Ollama :

```powershell
ollama pull bge-m3
```

Depuis la racine du dépôt, l'extraction puis l'indexation manuelle se lancent ainsi :

```powershell
$env:PYTHONPATH = "$PWD\backend"
python -m app.services.text_extraction <version_id>
python -m app.rag.index_cli <version_id>
```

Dans Docker Compose, `OLLAMA_CONTAINER_BASE_URL` configure l'adresse d'Ollama vue depuis le conteneur backend (par défaut `http://host.docker.internal:11434`). Cette adresse fonctionne aussi sur Linux grâce à `host.docker.internal:host-gateway` dans Compose. Garder `LLM_BASE_URL=http://localhost:11434` pour les commandes natives lancées sur l'hôte.

L'image pgvector demande un superutilisateur PostgreSQL pour installer l'extension `vector`. Le script `db/init/01-init.sh` l'installe pendant l'initialisation du volume; la migration répète ensuite `CREATE EXTENSION IF NOT EXISTS vector`. Pour une base existante créée sans ce script, un administrateur doit installer l'extension avant d'exécuter les migrations avec le compte applicatif non-superutilisateur.

L'indexeur imprime le nombre de passages créés. Chaque appel `index_version` doit être validé par un commit dans la transaction appelante; `remove_document` supprime les passages de toutes les versions.

### Détection des changements (SA-48)

Chaque action sur un document passe par `app/services/document_changes.py`. Dans la même transaction que l'action, elle enregistre l'événement dans `document_event` (historique : qui, quoi, quand) et, si la recherche est concernée, une tâche `pending` dans `document_sync_job`, que le traitement en arrière-plan (SA-49) exécutera. L'action, l'événement et la tâche sont enregistrés ensemble ou pas du tout.

Seuls les documents publiés sont indexés, donc un brouillon ne crée aucune tâche :

| Événement | Tâche créée |
| --- | --- |
| `published` | `index` de la version courante |
| `version_added` sur un document publié | `reindex` de la nouvelle version |
| `updated` sur un document publié | `reindex` de la version courante |
| `withdrawn` d'un document qui a été publié | `remove` (tous ses passages) |
| `created`, ou toute action sur un brouillon | aucune |

Un fichier identique (`unchanged`) ou une modification sans vrai changement n'enregistre rien.

### Indexation en arrière-plan (SA-49, Celery + Redis)

Comme prévu dans l'architecture technique, les tâches de `document_sync_job` sont exécutées par un worker **Celery**, avec **Redis** comme file d'attente. La table reste la seule source de vérité : le message Celery ne contient que l'identifiant de la tâche.

1. Après l'enregistrement d'un changement (SA-48), l'API envoie l'identifiant de la nouvelle tâche à Redis. Si Redis est indisponible, la requête réussit quand même : la tâche reste `pending`.
2. Le worker verrouille la tâche (`FOR UPDATE SKIP LOCKED`) : deux workers ne traitent jamais la même tâche. Elle passe `running` (`attempts` + 1).
3. `index` / `reindex` : extraction du texte si elle n'est pas faite (SA-44), puis passages et embeddings (SA-45) enregistrés dans `document_passage` à la place des anciens (SA-46). `remove` : suppression des passages du document.
4. Fin : `done` avec `passages_count`, ou `failed` avec la raison dans `last_error` (extraction impossible, Ollama indisponible, stockage indisponible...). Une tâche dépassée (version remplacée, document retiré) se termine `done` sans rien indexer : la tâche plus récente s'en charge.
5. **Celery beat** renvoie chaque minute les tâches encore `pending` depuis plus de `SYNC_RESEND_AFTER_SECONDS` (60 s), par exemple après une panne de Redis.

L'état est visible dans `GET /api/v1/admin/documents/{id}` (champ `sync_jobs`).

### Erreurs et relances (SA-50)

Une modification d'un document publié réindexe ses passages (les anciens sont remplacés) et un retrait les supprime (SA-48/49). Pour les erreurs, Celery beat parcourt `document_sync_job` chaque minute :

- **Erreur temporaire** (Ollama ou stockage indisponible, worker arrêté, document modifié pendant l'indexation, erreur inattendue) : la tâche reste `failed` avec sa raison et reçoit `next_retry_at`. Elle repasse `pending` après 1, 5, 15 puis 60 min, jusqu'à `SYNC_MAX_ATTEMPTS` (5) exécutions.
- **Erreur définitive** (PDF scanné sans texte, fichier ou document introuvable) : pas de relance automatique ; il faut corriger le document puis relancer.
- **Tâche bloquée** : une tâche `running` depuis plus de `SYNC_RUNNING_TIMEOUT_SECONDS` (30 min) est considérée comme interrompue (« Traitement interrompu ») puis relancée comme une erreur temporaire.
- **Relance manuelle** : `POST /api/v1/admin/documents/{id}/sync-jobs/{job_id}/retry` (droit d'écriture sur l'établissement) remet une tâche `failed` en `pending` et l'envoie au worker, même après la dernière relance automatique. 409 si la tâche n'est pas en échec, 404 si elle n'appartient pas au document.

Pas de doublons : une relance réutilise la même ligne (`attempts` + 1), un statut ne change que depuis l'état attendu (deux clics = un seul envoi), le worker ne prend que les tâches `pending`, et l'indexation remplace tous les passages du document. Un worker déclaré interrompu ne peut pas écraser le résultat de la tentative suivante.

```bash
make up            # API + worker + beat + Redis (docker compose --profile apps)
make queue         # Redis seul, pour lancer le worker sur son PC :
cd backend
celery -A app.workers.celery_app worker --loglevel=info --pool=solo   # --pool=solo sous Windows
celery -A app.workers.celery_app beat --loglevel=info
```

Sur son PC, mettre `CELERY_BROKER_URL=redis://127.0.0.1:6379/0` dans `.env` (avec `localhost`, chaque connexion prend ~4 s sous Windows). Sans `CELERY_BROKER_URL`, les tâches sont enregistrées mais jamais envoyées (cas des tests et de la CI). Le worker a besoin d'Ollama avec le modèle d'embeddings (`ollama pull bge-m3`).

## Préinscriptions, équivalences et rendez-vous (SA-70/71/72/74/75)

Toutes les routes sont sous `/api/v1`. Un candidat ne voit que ses propres
dossiers (404 sinon) ; un responsable a besoin d’une permission sur
l’établissement concerné (403 sinon). Chaque changement d’état est historisé
(`request_status_history`).

| Route | Qui | Rôle |
|---|---|---|
| `POST /preregistrations` · `POST /equivalences` | C | Créer un brouillon (409 si un dossier actif existe) |
| `GET /preregistrations` · `GET /equivalences` (`?status=`) | C, R | Lister ses dossiers / ceux de son établissement |
| `POST /{type}/{id}/submit` `{"consent": true}` | C | Soumettre avec consentement (une équivalence incomplète est resoumise) |
| `POST /{type}/{id}/transitions` `{"to_status", "reason"}` | R | Faire avancer le dossier ; refus et décisions motivés |
| `POST /preregistrations/{id}/withdraw` | C | Abandonner |
| `PUT /equivalences/{id}/courses` | C | Déclarer les cours suivis (brouillon ou incomplet) |
| `POST /equivalences/{id}/analysis` `{"program_id"}` · `GET …/analysis` | C, R | Comparer les matières et produire le rapport |
| `POST /slots` · `GET /slots` | R (entretien) · C, R | Ouvrir / voir les créneaux |
| `POST /appointments` · `GET /appointments` | C, R | Réserver (candidat) ou proposer (responsable) |
| `PATCH /appointments/{id}` `{"action"}` | C, R | `confirm`, `cancel` (C, R) ; `done`, `absent` (R) |

**Analyse d’équivalence.** Pour une entrée en année N, les matières
obligatoires des semestres 1 à 2(N−1) du programme visé sont comparées aux
cours déclarés (intitulés sans accents ni mots vides, appariement un à un).
Une matière est *validée* si l’intitulé est proche (similarité ≥ 0,6), la
note ≥ 10/20 et les crédits ≥ 75 % ; *partielle* si l’intitulé correspond
mais pas la note ou les crédits ; *non couverte* sinon. La couverture des
crédits donne une **proposition** (≥ 85 % : ACCEPTEE, ≥ 40 % : PARTIELLE,
sinon REFUSEE). La décision reste humaine : elle exige une analyse existante
et un motif, et le responsable peut s’écarter de la proposition.

## Entretien intelligent (SA-78/SA-79) et accompagnement par l’agent (SA-76)

**Banque de questions (SA-78).** Les responsables (`entretien`, `academique`
ou `administration` sur leur établissement) gèrent les questions via
`GET/POST /api/v1/interview-questions` et `PATCH /api/v1/interview-questions/{id}` :
catégorie (motivation, projet, connaissances, raisonnement, communication),
type de formation, difficulté, mots-clés, question de relance et critères
d’évaluation pondérés avec leurs indicateurs attendus (utilisés par SA-80).
Une question sans établissement est partagée et réservée à `administration`.
Banque de démonstration fictive : `python -m seed.load_interview_bank`.

**Entretien interactif (SA-79).** Après soumission de sa préinscription, le
candidat lance `POST /api/v1/preregistrations/{id}/interview-sessions`, répond
via `POST /api/v1/interview-sessions/{id}/answers` (ou abandonne via `/abandon`).
Une question par catégorie est choisie selon son profil (mots-clés en commun,
tracés dans `plan`) ; une réponse de moins de 15 mots déclenche une fois la
question de relance. Le responsable de l’établissement lit les entretiens via
`GET /api/v1/preregistrations/{id}/interview-sessions`.

**Rapport d’évaluation (SA-80).** Une fois l’entretien terminé ou abandonné,
`GET /api/v1/interview-sessions/{id}/report` (le candidat ou un responsable de
l’établissement ; 409 tant que l’entretien est en cours) compare chaque réponse
(réponse + relance) aux critères de la question :

- un indicateur est trouvé s’il figure dans la réponse (accents, majuscules et
  pluriel ignorés ; la moitié des mots suffit pour un indicateur de plusieurs
  mots ; un nombre comme « 16 h » doit être exact) ;
- un critère vaut 0 à 4 selon la part de ses indicateurs trouvés, une question
  la moyenne pondérée de ses critères ;
- le niveau (`solide` ≥ 75/100, `satisfaisant` ≥ 50, `fragile` ≥ 25,
  `insuffisant`) est calculé sur les réponses évaluées ; avec moins de deux
  réponses évaluées il est `non évaluable` ;
- points forts : critères à 3/4 ou plus ; difficultés : critères à 1/4 ou moins,
  avec les éléments non abordés ;
- **réponses à vérifier** : sans réponse, trop courte (moins de 8 mots),
  reprise de la question, texte répétitif, réponse en arabe ou en arabizi, ou
  question sans indicateur. Elles ne comptent pas dans le niveau et sont
  signalées au responsable.

Le calcul est déterministe et explicable (indicateurs trouvés et manquants par
critère). Le rapport est indicatif : il ne modifie pas la préinscription et ne
remplace pas l’avis du responsable d’entretien.

**Agent (SA-76).** L’agent dispose d’outils candidats : voir ses dossiers,
lister les créneaux, lancer une pré-analyse d’équivalence, et — après
confirmation explicite — réserver, confirmer ou annuler un rendez-vous,
soumettre ou abandonner une préinscription, soumettre une équivalence.

## Intégration continue (GitHub Actions)

Le workflow [.github/workflows/ci.yml](.github/workflows/ci.yml) s’exécute à
chaque push sur `master`, sur chaque pull request, et peut être lancé à la main
(onglet Actions → CI → Run workflow). Il contient cinq jobs indépendants :

| Job | Vérifie |
|---|---|
| Backend · tests | `pytest backend/tests` : tests unitaires + tests d’intégration sur PostgreSQL 16/pgvector (les tests Ollama réels restent ignorés) |
| Backend · migrations | PostgreSQL 16 + pgvector : `alembic upgrade head`, `alembic check` (modèles ↔ migrations), puis downgrade/upgrade |
| Évaluation LLM · tests | `pytest eval/llm_comparison/tests` (Ollama simulé, aucun modèle téléchargé) |
| Frontend · build + audit | `npm ci`, `npm run build`, `npm audit --omit=dev` |
| Docker · compose + images | validation de `docker-compose.yml` et build des images |

Aucun secret n’est nécessaire : la CI utilise des identifiants factices et
`.env.example`. Le benchmark LLM réel (avec Ollama) reste à lancer en local.
