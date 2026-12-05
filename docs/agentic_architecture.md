# Choix de l'architecture agentique — SmartCampus AI

> Document de décision d'architecture (ADR) comparant les approches agentiques envisageables pour SmartCampus AI (IIT & ISB), justifiant le choix retenu à partir des contraintes métier, de sécurité et des mesures empiriques du projet, et fixant la frontière stricte entre **décisions de l'agent**, **traitements déterministes du Backend** et **validations humaines obligatoires**.

---

## 1. Contexte et contraintes du projet

SmartCampus AI accompagne trois catégories d'acteurs ([Acteurs et processus métier](../Conception/SmartCampus%20AI%20%E2%80%94%201.%20Acteurs%20et%20processus%20m%C3%A9tier.pdf)) sur les établissements **IIT** et **ISB** :

1. **Visiteur sans compte** : accès libre au chat (texte et audio futur) via une session temporaire (`visitor_session`, TTL 24h, mémoire bornée à 20 messages, plafond 100 tours), consultation du catalogue public et première orientation — sans dépôt de pièce, ni demande formelle, ni rendez-vous.
2. **Candidat identifié** : rattachement explicite de sa conversation invitée après vérification d'appartenance (`POST /api/v1/conversations/claim-visitor-session`), gestion de profil (`candidate_profile`), préinscription, demande d'équivalence, QCM, dépôt de pièces justificatives et rendez-vous.
3. **Responsable** (périmètre `IIT` ou `ISB` + permissions `academique`, `entretien`, `direction`, `administration`) : vérification des dossiers, ajustement des recommandations, entretiens, décisions motivées, publication des sources RAG et administration des comptes.

### Contraintes techniques et résultats mesurés sur le dépôt

Les choix d'infrastructure et benchmarks déjà présents dans le dépôt imposent des contraintes concrètes :

- **Socle applicatif existant** : API unique **FastAPI** (`backend/app/main.py`), **PostgreSQL + pgvector**, files asynchrones **Celery + Redis** et stockage objet **S3 (SeaweedFS)** ([Architecture technique](../Conception/SmartCampus%20AI%20%E2%80%94%202.%20Architecture%20technique.pdf)).
- **Inférence LLM auto-hébergée** : **Ollama** en développement (`LLM_CONCURRENCY_LIMIT=2`, `qwen3:8b` primaire avec bascule `aya` sur erreur de disponibilité dans `backend/app/llm/service.py`) et **vLLM** en production.
- **Mesures réelles du benchmark interne** (`eval/llm_comparison/results/report.md` et `eval/llm_comparison/results/sa34/report.md`, sur GPU local RTX 3050 Laptop) :
  - **`qwen3-8b` (`Q4_K_M`)** :
    - Français (SA-32) : score qualité **78,7 %**, JSON valide **94,1 %**, schéma valide **86,3 %**, latence médiane **3,881 s** (p95 **11,043 s**).
    - Dialecte tunisien / Arabizi / mixte (SA-34) : score qualité **63,5 %**, JSON valide **96,4 %**, schéma valide **89,3 %**, latence médiane **7,397 s** (p95 **29,903 s**), extraction de profil **17,9 % F1** avec **1,33 valeur inventée par exécution**, détection « information non disponible » **25,0 %**.
  - **`aya-8b` (`F16`)** :
    - Dialecte / Arabizi (SA-34) : score qualité **40,8 %**, JSON valide **26,2 %**, schéma valide **23,8 %**, latence médiane **8,677 s** (p95 **46,033 s**).

> **Enseignement critique des benchmarks** : avec un modèle local 8B à ~4–7,4 s par appel et ~11–14 % d'échecs de schéma JSON sur des tâches structurées, **enchaîner de multiples appels LLM autonomes par tour utilisateur (boucles ReAct libres) rendrait le chat inutilisable en latence (20–45 s+) et exposerait le système à des hallucinations sur les frais, conditions d'admission ou décisions.**

---

## 2. Comparaison des architectures agentiques possibles

Quatre architectures ont été comparées selon la **complexité**, le **coût**, les **performances** et l'**adéquation aux besoins de SmartCampus AI** :

| Critère | Option A : Agent unique ReAct / Tool-Calling libre | Option B : Pipeline RAG statique sans agent (règles + 1 LLM) | Option C : Essaim multi-agents autonomes (handoffs libres) | Option D : **Architecture Hybride Bornée (LangGraph Superviseur + Backend Déterministe)** ✅ |
| --- | --- | --- | --- | --- |
| **Principe** | Un seul LLM choisit ses outils en boucle `while` jusqu'à produire une réponse. | Classifieur/regex fixe suivi d'une recherche vectorielle et d'un appel LLM unique. | Plusieurs agents LLM autonomes (orientation, RAG, dossier, suivi) discutent entre eux librement. | Graphe d'états **LangGraph** borné (1–2 appels LLM max/tour), outils backend déterministes (SQL/RAG/RBAC) et points d'arrêt humains (HITL). |
| **Complexité d'implémentation** | Faible au prototype, élevée à fiabiliser (dérive d'outils, boucles infinies). | Très faible. | Très élevée (coordination, débogage non déterministe, états répartis). | **Moyenne et maîtrisée** : graphe explicite typé, nœuds testables unitairement. |
| **Coût (GPU / tokens / infra)** | Élevé : prompt volumineux (catalogue de tous les outils) répété à chaque itération. | Minimal : 1 seul appel LLM, aucun état de graphe. | Très élevé : 5 à 10+ appels LLM par requête, saturation de `LLM_CONCURRENCY_LIMIT`. | **Faible et prévisible** : 0 appel LLM pour les actions purement métier (CRUD, créneaux, soumission), 1–2 appels ciblés pour le dialogue/RAG. |
| **Performances (latence & fiabilité)** | Médiocre en local 8B : 3–5 boucles = **15–35 s**, échecs JSON cumulatifs, risque d'injection via outils. | Rapide (**~4 s**), mais rigide. | Inacceptable en temps réel local (**25–60 s+**), forte sensibilité aux échecs JSON d'`aya`/8B. | **Optimale (~4–8 s/tour)** avec streaming SSE (`TTFT` ~0,3–0,6 s) ; court-circuitage déterministe des opérations transactionnelles. |
| **Adéquation aux besoins SmartCampus** | **Insuffisante** : pas de garantie de séparation des rôles (`Visiteur`/`Candidat`/`Responsable`) ni de validation humaine systématique. | **Insuffisante** : gère mal le dialogue multi-tour en `ar_tn`/`arabizi`/`fr_tn`, l'extraction progressive du profil, le QCM et l'escalade humaine. | **Surdimensionnée et risquée** : les transitions d'état métier ne doivent jamais dépendre d'une négociation entre LLMs. | **Excellente** : supporte le multilingue dialectal, garantit l'ancrage RAG, applique strictement le RBAC côté serveur et impose les validations humaines. |

### Décision retenue : Option D — Architecture Hybride (LangGraph borné + Backend FastAPI déterministe)

Nous retenons **l'Option D**, en cohérence directe avec [Architecture technique](../Conception/SmartCampus%20AI%20%E2%80%94%202.%20Architecture%20technique.pdf) :

1. **Un superviseur LangGraph à profondeur bornée** : à chaque tour conversationnel, le graphe exécute au maximum **un routage/extraction structuré** (avec schéma Pydantic strict et repli déterministe si invalide) puis **un spécialiste ciblé** (Information RAG, Orientation, Préinscription/QCM ou Suivi).
2. **Séparation stricte LangGraph / FastAPI** : l'agent ne manipule jamais directement la base SQL ni le stockage objet ; il passe exclusivement par des **outils applicatifs typés** qui héritent du contexte d'authentification (`OptionalUser` / `CurrentUser` + `StaffPermission` + `institution_id`).
3. **Court-circuitage sans LLM dès que possible** : toute action structurée déclenchée depuis l'interface (connexion, association de session invitée, dépôt de fichier, réservation de créneau, soumission avec consentement, décision d'un responsable) passe directement par les endpoints REST déterministes de FastAPI, sans coût ni latence LLM.
4. **Exécution asynchrone hors chemin critique** : transcription audio (Whisper), extraction/contrôle de pièces jointes, indexation vectorielle (`document_sync_job`) et relances planifiées tournent dans des workers **Celery + Redis**.

```mermaid
flowchart TB
    U["Client Next.js<br/>(Visiteur / Candidat / Responsable)"] -->|"REST + SSE + JWT / Jeton invité"| API["API FastAPI<br/>(Auth, RBAC, Validation Pydantic, Rate Limit)"]

    API -->|"Actions métier directes<br/>(auth, claim session, dossiers, RDV, décisions)"| BE["Services Backend Déterministes<br/>(Machines à états, SQL, RBAC, Audit)"]
    API -->|"Tour conversationnel<br/>(avec contexte & droits utilisateur)"| SUP["Superviseur LangGraph<br/>(Budget borné : 1–2 appels LLM max)"]

    SUP -->|"Compréhension & routage"| R["Routeur / Extracteur<br/>(Langue fr / ar-tn / arabizi, intention, confiance)"]
    R -->|"Confiance faible ×1"| FB["Demande de reformulation<br/>(Règle SA-34)"]
    R -->|"Confiance faible ×2"| HO["Proposition transfert humain<br/>(human_handoff)"]

    R -->|"Information officielle"| RAG["Spécialiste Information (RAG)<br/>pgvector sur documents 'published'"]
    R -->|"Choix de parcours"| ORI["Spécialiste Orientation<br/>Matching profil ↔ catalogue"]
    R -->|"Préinscription / QCM"| PRE["Spécialiste Préinscription & QCM<br/>Aide au brouillon & génération QCM"]
    R -->|"Suivi / RDV / Équivalence"| SUI["Spécialiste Suivi<br/>Lecture seule état dossier"]

    RAG & ORI & PRE & SUI -->|"Outils filtrés par droits"| BE
    SUP <-->|"Inférence structurée / texte"| LLM["Serveur LLM (Ollama dev / vLLM prod)<br/>qwen3:8b primaire · aya fallback"]
    BE <--> PG[("PostgreSQL + pgvector")]
    BE --> CEL["Celery + Redis<br/>(Whisper, OCR, Indexation RAG, Relances)"]
    BE -->|"Points d'arrêt obligatoires"| HITL["Validations Humaines (HITL)<br/>Candidat · Responsable · Admin"]
```

---

## 3. Répartition stricte des responsabilités

### 3.1 Décisions et tâches confiées à l'Agent IA

L'agent est strictement cantonné à la **compréhension linguistique, la recommandation, la recherche ancrée et la préparation de synthèses**. Il **propose** mais **ne valide ni ne tranche jamais** une décision métier :

| Domaine | Décisions / tâches confiées à l'agent | Garde-fous techniques |
| --- | --- | --- |
| **Langue et style** | Détecter le style (`fr`, `ar-tn`, `arabizi`, `fr-tn`) et formuler la réponse dans la langue de l'utilisateur. | Validation par schéma ; consigne système vérifiée (`system_orientation_v1.md`). |
| **Routage d'intention** | Classifier l'intention (`comparer_parcours`, `information`, `orientation`, `preregistration`, `equivalence`, `suivi`, `handoff`) et choisir le spécialiste unique à activer. | Liste fermée (`Literal`) ; un seul spécialiste par tour ; si JSON invalide, repli vers réponse conversationnelle sûre. |
| **Gestion de l'incompréhension (SA-34)** | Décider de ne **pas deviner** lorsque le message est ambigu ; demander une reformulation au 1er échec, proposer un transfert humain (`human_handoff`) au 2e échec consécutif. | Compteur d'échecs conservé dans l'état de conversation backend. |
| **Extraction de profil candidat** | Proposer des valeurs structurées extraites du dialogue (`academic_level`, `favorite_subjects`, `interests`, `career_goal`, `constraints`, `preferred_language`). | Au vu du taux d'invention mesuré (`1,33`/run en SA-34), l'agent **propose** un brouillon ou met à jour des champs non critiques ; confirmation candidat requise avant préinscription. |
| **Réponse documentaire (RAG)** | Formuler les requêtes de recherche sémantique et rédiger la réponse **uniquement** à partir des passages officiels retournés, avec citations (`document_id`, page). | Obligé de répondre que l'information n'est pas disponible si aucun passage pertinent n'est fourni (`grounded: false` sinon). |
| **Recommandation & QCM** | Classer/justifier des formations adaptées au profil et générer des questions de QCM ciblées sur la formation choisie. | La liste des formations candidates provient exclusivement du catalogue SQL ; le score et le passage d'état restent côté backend. |
| **Synthèse pour responsable** | Rédiger le résumé préparatoire d'entretien (`Interview.preparation_summary`) à partir du profil, de la conversation et du QCM, ou synthétiser un dossier d'équivalence. | Texte purement informatif destiné au responsable, sans avis contraignant (`FAVORABLE` / `DEFAVORABLE`). |

### 3.2 Traitements réalisés par le Backend (déterministes & souverains)

Tout ce qui touche à la **sécurité, la vérité des données, la conformité et les transitions d'état** est exécuté de manière 100 % déterministe par FastAPI, PostgreSQL et Celery :

1. **Identité, authentification et contrôle d'accès (RBAC & périmètre)** :
   - Vérification des mots de passe (Argon2), émission/rotation des JWT et refresh tokens (`backend/app/auth/`).
   - Résolution de l'identité **uniquement depuis le jeton** (jamais depuis le texte du chat ou le corps de requête) :
     - **Visiteur** : accès limité à sa `visitor_session` (via `token_hash`) et au chat libre (`/api/visitor-sessions/{id}/chat`, `/api/v1/chat`), débit limité. Aucun outil d'écriture dossier/document accessible.
     - **Candidat** : chaque requête filtre sur `candidate_id = current_user.id`. Association de session invitée uniquement après vérification en temps constant de `visitor_access_token` et `consent = True`.
     - **Responsable** : vérification combinée du rôle, de la permission (`academique`, `entretien`, `direction`, `administration` dans `staff_permission`) et du périmètre établissement (`institution_id` IIT ou ISB).
2. **Protection contre les injections de prompt et fuites** :
   - Les messages utilisateur, l'historique et le texte extrait des pièces déposées sont encadrés comme **données non fiables** ; le client ne peut jamais injecter de rôle `system` ou `tool` (`app/llm/router.py`).
   - Validation stricte des bornes (longueur, JSON schema Pydantic), suppression des balises `<think>...</think>`, limitation de concurrence (`LLM_CONCURRENCY_LIMIT`) et journalisation sans contenu sensible par défaut (`LOG_LLM_CONTENT=false`).
3. **Données officielles et filtrage RAG** :
   - Interrogation SQL exacte des formations, spécialités, programmes, frais (`tuition_fee`) et prérequis (`admission_condition`) avec provenance (`is_demo`).
   - Filtrage SQL préalable dans `pgvector` par `institution_id` et `document.status = 'published'` (exclusion stricte des documents `draft` et `withdrawn`).
4. **Machines à états, calculs et traçabilité** :
   - Application des contraintes SQL et règles de transition pour `Preregistration`, `EquivalenceRequest`, `Appointment` et `Interview` (`backend/app/models/applications.py`) :
     - Contrôle d'unicité d'une demande active (`uq_preregistration_one_active`, `uq_equivalence_request_one_active`).
     - Vérification de `consent_at` et `submitted_at` avant passage de `BROUILLON` à `SOUMISE`.
     - Réservation atomique de créneau (`uq_appointment_one_active_per_slot`).
     - Correction et calcul déterministe du score QCM à partir des réponses enregistrées.
     - Journalisation immuable de chaque transition (`RequestStatusHistory`: `from_status`, `to_status`, `actor_id`, `reason`, `changed_at`) et des événements documentaires (`DocumentEvent`).
5. **Traitements asynchrones lourds (Celery + Redis)** :
   - Stockage privé S3 des pièces/audios et génération de liens signés temporaires (5 min).
   - Transcription audio Whisper, contrôle MIME/taille et extraction de texte des PDF/images, découpage/vectorisation (`document_sync_job`), et détection périodique d'inactivité pour préparation des relances.

### 3.3 Validations humaines obligatoires (Human-in-the-Loop)

Conformément aux règles métier ([Acteurs et processus métier](../Conception/SmartCampus%20AI%20%E2%80%94%201.%20Acteurs%20et%20processus%20m%C3%A9tier.pdf)), aucune conséquence académique, financière ou juridique n'est prise automatiquement par l'IA :

| Moment du parcours | Acteur valideur | Ce que l'IA / le système prépare | Action humaine obligatoire | Trace conservée en base |
| --- | --- | --- | --- | --- |
| **Rattachement conversation invitée** | **Candidat** | Détecte la session visiteur active après connexion/inscription. | Accord explicite (`consent = true`) après vérification d'appartenance. | `Conversation.visitor_session_id` + copie vers `ConversationMessage`. |
| **Soumission préinscription / équivalence** | **Candidat** | Pré-remplit le brouillon (`BROUILLON`) à partir du profil et des échanges. | Vérification des données et consentement explicite de soumission (`BROUILLON → SOUMISE`). | `consent_at`, `submitted_at`, entrée dans `RequestStatusHistory`. |
| **Prise / modification de rendez-vous** | **Candidat** (et Responsable) | Propose des créneaux ouverts (`PROPOSE`). | Confirmation ou annulation explicite (`CONFIRME` / `ANNULE`). | `confirmed_at` ou `cancelled_at` + `cancel_reason`. |
| **Recommandation de formation** | **Responsable académique** | Score et justification générés à partir du profil et du catalogue. | Confirmation ou ajustement de la recommandation dans son périmètre. | Décision et commentaire sur la recommandation. |
| **Vérification & décision d'équivalence** | **Responsable académique** | Contrôle technique du fichier + synthèse comparative programme/acquis. | Validation des pièces (`EN_VERIFICATION → INCOMPLETE / EN_EVALUATION`) puis décision finale (`ACCEPTEE`, `PARTIELLE`, `REFUSEE`) avec **motif obligatoire**. | `decided_by_id`, `decided_at`, `decision_reason`, `RequestStatusHistory`. |
| **Entretien et décision d'admission** | **Responsable d'entretien** | Synthèse préparatoire (`A_PREPARER`: profil, chat, QCM, points à approfondir). | Conduite de l'entretien, saisie des `observations` et de l'avis (`FAVORABLE`, `COMPLEMENT_REQUIS`, `DEFAVORABLE`) déclenchant `ADMISE` ou `REFUSEE`. | `Interview.interviewer_id`, `observations`, `result`, `completed_at`, `RequestStatusHistory`. |
| **Abandon pour inactivité** | **Responsable / Administration** | Le planificateur détecte l'inactivité et envoie les relances autorisées. | Validation humaine avant passage forcé à `ABANDONNEE` sur dossier sans réponse. | `RequestStatusHistory` avec `actor_id` et motif. |
| **Sources officielles (RAG & Catalogue)** | **Administration / Responsable académique** | Extraction de texte, indexation vectorielle et pré-collecte web (`needs_review=true`). | Contrôle humain des fiches scrapées, publication (`published`) ou retrait (`withdrawn`) des documents officiels. | `Document.status`, `published_at`, `withdrawn_at`, `DocumentEvent`. |
| **Escalade `human_handoff`** | **Responsable** (périmètre concerné) | Contexte conversationnel transmis après demande explicite ou double échec de compréhension. | Prise en charge directe de la demande du visiteur ou du candidat. | Événement de handoff et lecture autorisée de la conversation. |

---

## 4. Alignement avec le code existant et plan d'intégration incrémentale

Cette architecture s'appuie directement sur les briques déjà en place dans le dépôt :

1. **Briques déjà opérationnelles** :
   - Routeur LLM résilient `qwen3:8b` / `aya` (`backend/app/llm/`), prompt système durci (`system_orientation_v1.md`), chat visiteur avec mémoire glissante (`POST /api/visitor-sessions/{id}/chat`).
   - Authentification Argon2/JWT, RBAC (`candidat`, `responsable`, `StaffPermission`), API catalogue (`/api/v1/institutions`, `/formations`, `/programs`) et rattachement explicite de conversation invitée (`POST /api/v1/conversations/claim-visitor-session`).
   - Schéma PostgreSQL complet pour profils, conversations permanentes, documents officiels, préinscriptions, équivalences, rendez-vous, entretiens et historique d'états (`backend/app/models/`).
2. **Prochaines étapes d'implémentation (Sprints suivants)** :
   - **Étape 1 — Superviseur LangGraph + RAG `pgvector`** : remplacer l'appel direct `ChatService.chat()` pour les requêtes orientées par un graphe LangGraph à 2 étapes bornées (`route_and_extract` → `rag_answer` / `orientation` / `handoff`), avec `grounded: true` et citations réelles issues des documents `published`.
   - **Étape 2 — Outils backend typés par rôle** : exposer aux nœuds LangGraph des adaptateurs en lecture/brouillon héritant du `CurrentUser` (aucun accès visiteur aux outils candidat/responsable).
   - **Étape 3 — Workflows asynchrones & HITL** : brancher Celery/Redis (indexation `document_sync_job`, Whisper, relances) et les endpoints responsables de validation (`/interviews/{id}`, `/equivalences/{id}/transitions`, `/recommendations/{id}`).
