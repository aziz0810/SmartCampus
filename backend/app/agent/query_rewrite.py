"""Dual-path intent routing and Arabizi/Derja query expansion for retrieval.

Fast Path (LLM + MCP/Tools):
  Simple, exact, structured lookups (list formations, exact fees, profile,
  applications, appointment slots) answered directly from SQL tools.

Reasoning Path (LLM + Hybrid RAG + Fact Sheets + Tools):
  Open, broad, comparative, procedural, or dialect questions (e.g.
  "chnouma cycle ingenieur informatique eli andkom?") rewrite the query with
  French/English semantic anchors for bge-m3 and combine Formation Fact Sheets,
  full-page official passages, and structured catalog rows.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Deterministic Arabizi / Tunisian Derja -> French/English retrieval anchors.
# Indexed documents stay in their original language (bge-m3 is multilingual).
_QUERY_EXPANSIONS: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        ("informatique", "info", "genie info", "software", "logiciel", "dev", "cs"),
        "génie informatique génie logiciel computer science",
    ),
    (
        ("ingenieur", "ing", "cycle ingenieur", "engineer", "engineering", "هندسة", "مهندس"),
        "cycle ingénieur filières ingénieur objectifs programme matières admission débouchés",
    ),
    (
        ("licence", "license", "bachelor", "bsc", "undergraduate", "ليسانس", "اجازة"),
        "licence parcours programme matières admission",
    ),
    (
        ("master", "mastere", "masters", "msc", "mba", "ماستر", "ماجستير"),
        "master mastère MBA spécialisé programme admission débouchés",
    ),
    (
        ("prepa", "preparatoire", "cycle preparatoire", "تحضيري"),
        "cycle préparatoire intégré mathématiques physique informatique",
    ),
    (
        ("architecture", "archi", "هندسة معمارية"),
        "architecture école architecture programme admission débouchés",
    ),
    (
        ("data", "big data", "ia", "ai", "intelligence artificielle", "business intelligence", "bi"),
        "big data intelligence artificielle analyse de données business intelligence",
    ),
    (
        ("cyber", "cybersecurite", "reseau", "reseaux", "network", "security"),
        "réseaux cybersécurité sécurité informatique",
    ),
    (
        ("embarque", "embarques", "iot", "mecatronique", "robotique"),
        "systèmes embarqués IoT mécatronique robotique",
    ),
    (
        ("mecanique", "meca", "mechanical"),
        "génie mécanique conception fabrication",
    ),
    (
        ("industriel", "industrial", "logistique", "supply chain"),
        "génie industriel logistique supply chain production",
    ),
    (
        ("civil", "btp", "construction"),
        "génie civil bâtiment travaux publics BTP",
    ),
    (
        ("procedes", "chimie", "process"),
        "génie des procédés transformation industrielle",
    ),
    (
        ("finance", "comptabilite", "audit", "banque", "islamique"),
        "finance comptabilité audit ingénierie financière",
    ),
    (
        ("marketing", "digital", "management", "gestion", "rh", "ressources humaines", "droit"),
        "management marketing digital ressources humaines droit affaires économie",
    ),
    (
        ("frais", "prix", "tarif", "tarifs", "cout", "fee", "fees", "tuition", "9addech", "قداش", "مصاريف", "ثمن"),
        "frais de scolarité inscription tarifs paiement",
    ),
    (
        ("bourse", "bourses", "scholarship", "reduction", "منحة"),
        "bourse réduction aides financières critères",
    ),
    (
        ("admission", "inscrire", "inscription", "condition", "conditions", "dossier", "procedure", "apply", "step", "etape", "chourout", "nod5el", "5atwa", "تسجيل", "قبول", "شروط", "خطوة"),
        "conditions admission procédure inscription critères dossier préinscription",
    ),
    (
        ("debouche", "debouches", "metier", "metiers", "carriere", "career", "travail", "emploi", "آفاق"),
        "débouchés métiers carrières secteurs insertion professionnelle",
    ),
    (
        ("matiere", "matieres", "programme", "modules", "plan", "semestre", "cours", "subjects", "curriculum", "مواد"),
        "programme modules matières plan d'études semestres crédits",
    ),
    (
        ("duree", "ans", "combien d annees", "duration", "years", "سنوات", "مدة"),
        "durée formation semestres années diplôme",
    ),
    (
        ("contact", "adresse", "telephone", "email", "localisation", "located", "where", "trouve", "ou", "win", "nkalem", "عنوان", "يقع", "أتصل"),
        "contact adresse téléphone email campus localisation Sfax",
    ),
)

_DIPLOMA_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Baccalauréat", ("bac", "baccalaureat", "terminale", "lycee")),
    ("Prépa", ("prepa", "preparatoire")),
    ("Licence", ("licence", "license", "bachelor", "bsc")),
    ("Master", ("master", "mastere", "msc")),
)

_DOMAIN_LABELS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("informatique", ("informatique", "logiciel", "software", "programmation", "dev", "computer", "الاعلامية", "اعلامية", "المعلوماتية", "معلوماتية")),
    ("data / IA", ("data", "big data", "ia", "intelligence artificielle", "ai", "machine learning")),
    ("cybersécurité / réseaux", ("cyber", "cybersecurite", "reseau", "reseaux")),
    ("mécanique", ("mecanique", "mechanical", "mechanic", "meca")),
    ("électrique / mécatronique", ("electrique", "mecatronique", "embarque", "iot", "robotique")),
    ("génie civil", ("civil", "btp")),
    ("génie industriel", ("industriel", "logistique", "production")),
    ("génie des procédés", ("procedes", "chimie")),
    ("architecture", ("architecture", "archi")),
    ("finance / comptabilité", ("finance", "comptabilite", "audit", "economie")),
    ("management / marketing", ("management", "gestion", "marketing", "rh", "droit")),
)


@dataclass(frozen=True, slots=True)
class QueryAnalysis:
    normalized: str
    institutions: tuple[str, ...]
    single_institution: str | None
    kind: str | None
    is_comparison: bool
    is_catalog_overview: bool
    is_reasoning_query: bool
    rewritten_query: str
    path: str  # "fast" | "reasoning"


def normalize_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    without_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[^\w]+", " ", without_marks, flags=re.UNICODE).strip()


def has_term(normalized: str, terms: tuple[str, ...]) -> bool:
    for term in terms:
        if re.search(r"[\u0600-\u06FF]", term):
            if term in normalized:
                return True
        elif re.search(rf"(?<!\w){re.escape(term)}(?!\w)", normalized):
            return True
    return False


def detect_institutions(normalized: str) -> tuple[str, ...]:
    found: list[str] = []
    if has_term(normalized, ("iit", "safa", "sfax")) and has_term(normalized, ("iit",)):
        found.append("iit")
    if has_term(normalized, ("isb",)):
        found.append("isb")
    return tuple(found)


def detect_kind(normalized: str) -> str | None:
    if has_term(normalized, ("ingenieur", "engineer", "engineering", "cycle ingenieur", "هندسة", "مهندس")):
        return "ingenieur"
    if has_term(normalized, ("licence", "license", "bachelor", "bsc", "ليسانس", "اجازة")):
        return "licence"
    if has_term(normalized, ("mastere", "master", "masters", "msc", "ماستر", "ماجستير")):
        return "master"
    if has_term(normalized, ("mba",)):
        return "mba"
    if has_term(normalized, ("prepa", "preparatoire", "تحضيري")):
        return "prepa"
    if has_term(normalized, ("architecture", "هندسة معمارية")):
        return "architecture"
    return None


def rewrite_for_retrieval(message: str, normalized: str | None = None, *, force: bool = False) -> str:
    """Append FR/EN semantic anchors for Arabizi/Derja or short formation queries."""
    norm = normalized if normalized is not None else normalize_text(message)
    is_dialect_or_english = bool(re.search(r"[\u0600-\u06FF]", message)) or has_term(
        norm,
        ("chnouma", "chnowa", "chneya", "chnia", "ch3andkom", "3andkom", "aandkom",
         "eli", "andkom", "chnajem", "chnejem", "9addech", "kifech", "3lech",
         "what", "which", "programs", "formations", "fees", "engineering", "compare"),
    )
    if not force and not is_dialect_or_english:
        return message.strip()
    extras: list[str] = []
    seen_phrases: set[str] = set()
    for triggers, expansion in _QUERY_EXPANSIONS:
        if has_term(norm, triggers) and expansion not in seen_phrases:
            extras.append(expansion)
            seen_phrases.add(expansion)
    if not extras:
        return message.strip()
    return f"{message.strip()}\n({' ; '.join(extras[:3])})"


def extract_orientation_hints(normalized: str, institution: str | None) -> dict[str, str] | None:
    """General diploma+domain extractor (replaces the old hardcoded mechanic shortcut)."""
    diploma = next((label for label, terms in _DIPLOMA_PATTERNS if has_term(normalized, terms)), None)
    domain = next((label for label, terms in _DOMAIN_LABELS if has_term(normalized, terms)), None)
    asks_next = has_term(
        normalized,
        (
            "chnajem", "chnejem", "najem", "naamel", "options", "possibilites",
            "poursuivre", "continuer", "continue", "after", "apres", "what can i do",
            "what can i study", "orienter", "orientation", "conseiller", "recommander",
        ),
    )
    if not (diploma and domain and asks_next):
        return None
    level_map = {
        "Baccalauréat": "Terminale (Bac)",
        "Prépa": "Prépa (Bac+2)",
        "Licence": "Licence (Bac+3)",
        "Master": "Master (Bac+5)",
    }
    return {
        "diplome": f"{diploma} en {domain}",
        "niveau": level_map.get(diploma, diploma),
        "domaine": domain,
        "objectifs": f"Poursuivre mes études après {diploma} en {domain}",
        **({"institution": institution} if institution else {}),
    }


def analyze_query(message: str) -> QueryAnalysis:
    """Classify path (fast tool path vs deep RAG+reasoning path) and expand query."""
    norm = normalize_text(message)
    institutions = detect_institutions(norm)
    single_inst = institutions[0] if len(institutions) == 1 else None
    kind = detect_kind(norm)

    is_comparison = has_term(
        norm, ("compare", "comparer", "difference", "vs", "versus", "mieux", "meilleur")
    )
    offering_terms = (
        "formation", "formations", "program", "programs", "programme", "programmes",
        "specialite", "specialites", "filiere", "filieres", "major", "majors",
        "degree", "degrees", "course", "courses", "offre", "offres", "cursus",
        "chfama", "chnowa", "chnouma", "chnia", "chneya", "aandkom", "3andkom", "ch3andkom",
        "اختصاص", "تخصص", "تكوين", "تكوينات", "برامج",
    )
    deep_terms = (
        "chnouma", "chnowa", "chneya", "chnia", "objectif", "objectifs", "debouche", "debouches",
        "carriere", "career", "metier", "metiers", "matiere", "matieres", "module", "modules",
        "curriculum", "admission", "condition", "conditions", "procedure", "dossier", "bourse",
        "scholarship", "reglement", "calendrier", "contact", "difference", "compare", "comparer",
        "pourquoi", "comment", "explain", "details", "detail", "describe",
        "kifech", "3lech", "علاش", "كيفاش", "شنوة", "شنومة",
        # Eligibility, profile, conditional & orientation reasoning triggers
        "nejjem", "najem", "chnajem", "chnejem", "naamel", "candidature", "postuler",
        "eligible", "eligibilite", "accepter", "accepte", "moyenne", "bac", "technique",
        "niveau", "b1", "b2", "options", "alternatives", "o5ra", "okhra", "autre", "autres",
        "ken", "si", "est ce que", "puis je", "can i", "am i", "should i",
    )
    mentions_offering = has_term(norm, offering_terms) or kind is not None
    specific_domain = any(has_term(norm, terms) for _, terms in _DOMAIN_LABELS)
    has_deep = has_term(norm, deep_terms)
    # Fast-path catalog overview ONLY for simple "list formations/programs" queries
    # with zero eligibility, profile, comparison, or reasoning signals.
    is_catalog_overview = mentions_offering and not specific_domain and not has_deep
    is_reasoning = is_comparison or specific_domain or has_deep
    rewritten = rewrite_for_retrieval(message, norm)
    path = "reasoning" if is_reasoning else "fast"
    return QueryAnalysis(
        normalized=norm,
        institutions=institutions,
        single_institution=single_inst,
        kind=kind,
        is_comparison=is_comparison,
        is_catalog_overview=is_catalog_overview,
        is_reasoning_query=is_reasoning,
        rewritten_query=rewritten,
        path=path,
    )
