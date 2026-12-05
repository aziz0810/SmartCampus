"""Build a balanced SA-34 set from the reviewed 48-row dialect baseline.

Run from the repository root:

    python -m eval.llm_comparison.dataset.build_sa34_balanced

The baseline has 6/1/7/1/1 rows per language for T1/T2/T3/T4/T5. This
supplement adds four T2, T4 and T5 prompts per language, producing 84 rows
with at least five prompts per task and language. All additions are synthetic
and remain flagged for Tunisian-speaker review.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from eval.llm_comparison.dataset.build_sa32 import (
    CATALOG_PATH,
    PROFILE_FIELDS,
    T2_INSTRUCTION,
    T4_INSTRUCTION,
    T5_INSTRUCTION,
    _catalog_sources,
)
from eval.llm_comparison.dataset.loader import load_jsonl

DATASET_DIR = Path(__file__).resolve().parent
BASE_PATH = DATASET_DIR / "sa34_dialect.jsonl"
OUTPUT_PATH = DATASET_DIR / "sa34_dialect_balanced.jsonl"
STYLES = ("ar_tn", "arabizi", "fr_tn")

T2_CASES: tuple[dict[str, Any], ...] = (
    {
        "ar_tn": "أنا في باك علوم تجريبية، المواد اللي نحبّهم البيولوجيا والكيمياء، ونحب نخدم في مخبر.",
        "arabizi": "ena fil bac sciences expérimentales, el matières elli n7ebhom el biologie w el chimie, w nheb nekhdem fi laboratoire.",
        "fr_tn": "Je suis en bac sciences expérimentales, mes matières préférées sont la biologie et la chimie, et je veux travailler en laboratoire.",
        "profile": {
            "academic_level": {"ar_tn": "باك علوم تجريبية", "arabizi": "bac sciences expérimentales", "fr_tn": "bac sciences expérimentales"},
            "favorite_subjects": {"ar_tn": ["البيولوجيا", "الكيمياء"], "arabizi": ["biologie", "chimie"], "fr_tn": ["biologie", "chimie"]},
            "career_goal": {"ar_tn": "نخدم في مخبر", "arabizi": "nekhdem fi laboratoire", "fr_tn": "travailler en laboratoire"},
        },
    },
    {
        "ar_tn": "نقرى عامين في ليسانس رياضيات تطبيقية، مهتمّة بالذكاء الاصطناعي، وما نجمش نقرا كان في الليل.",
        "arabizi": "9rit 3amayn fi licence Mathématiques appliquées, mahmouma bel intelligence artificielle, w ma najjemch na9ra ken fil lil.",
        "fr_tn": "Je suis en deuxième année de licence Mathématiques appliquées, intéressée par l'intelligence artificielle, ama je ne peux étudier que le soir.",
        "profile": {
            "academic_level": {"ar_tn": "عامين في ليسانس رياضيات تطبيقية", "arabizi": "3amayn fi licence Mathématiques appliquées", "fr_tn": "deuxième année de licence Mathématiques appliquées"},
            "interests": {"ar_tn": ["الذكاء الاصطناعي"], "arabizi": ["intelligence artificielle"], "fr_tn": ["intelligence artificielle"]},
            "constraints": {"ar_tn": ["نقرا كان في الليل"], "arabizi": ["na9ra ken fil lil"], "fr_tn": ["étudier que le soir"]},
        },
    },
    {
        "ar_tn": "عندي BTS في الصيانة الصناعية، والمواد اللي نفضّلهم الأوتوماتيك والطاقات المتجددة.",
        "arabizi": "3andi BTS fi maintenance industrielle, w les matières elli n7ebhom l'automatisme w les énergies renouvelables.",
        "fr_tn": "J'ai un BTS en maintenance industrielle, mes matières préférées sont l'automatisme et les énergies renouvelables.",
        "profile": {
            "academic_level": {"ar_tn": "BTS في الصيانة الصناعية", "arabizi": "BTS fi maintenance industrielle", "fr_tn": "BTS en maintenance industrielle"},
            "favorite_subjects": {"ar_tn": ["الأوتوماتيك", "الطاقات المتجددة"], "arabizi": ["automatisme", "énergies renouvelables"], "fr_tn": ["automatisme", "énergies renouvelables"]},
        },
    },
    {
        "ar_tn": "أنا تلميذة في باك اقتصاد، هدفي نخدم في الموارد البشرية، ونحب الإجابة بالفرنسية.",
        "arabizi": "ena tilmitha fil bac économie, el objectif mte3i nekhdem fil ressources humaines, w nheb el réponse bel français.",
        "fr_tn": "Je suis en bac économie, nheb travailler dans les ressources humaines. Réponds-moi en français.",
        "profile": {
            "academic_level": {"ar_tn": "باك اقتصاد", "arabizi": "bac économie", "fr_tn": "bac économie"},
            "career_goal": {"ar_tn": "نخدم في الموارد البشرية", "arabizi": "nekhdem fil ressources humaines", "fr_tn": "travailler dans les ressources humaines"},
            "preferred_language": {"ar_tn": "الفرنسية", "arabizi": "français", "fr_tn": "français"},
        },
    },
)

T4_CASES: tuple[tuple[str, dict[str, str]], ...] = (
    ("CAT-ing-genie-civil", {
        "ar_tn": "جاوبني بالعربي في جملة وحدة، وانقل اسم التكوين كيف ما هو مكتوب في المعطى من غير ما تبدّل حتى حرف.",
        "arabizi": "jawbni b jomla wa7da, w ekteb esm el formation kif ma howa maktoub bla ma tbadel 7atta 7arf.",
        "fr_tn": "Réponds en une phrase courte, w garde l'intitulé de la formation exactement comme dans l'extrait.",
    }),
    ("CAT-ing-genie-industriel", {
        "ar_tn": "اكتب اسم البرنامج بنفس الكتابة الموجودة في النص، وبعدها أعطيني جواب قصير بالعربي.",
        "arabizi": "ekteb esm el programme nafs el kteba elli fil contexte, ba3d a3tini réponse courte.",
        "fr_tn": "Donne une réponse courte; copie le nom du programme sans le traduire ni le modifier.",
    }),
    ("CAT-lic-big-data", {
        "ar_tn": "شنوّة اسم التكوين المذكور؟ اكتبو كيف ما جا في النص بالضبط وجاوبني بالعربي.",
        "arabizi": "chnowa esm el formation? copieh kif ma howa fel texte exactement w jawbni b tounsi.",
        "fr_tn": "Chnowa l'intitulé exact dans l'extrait? Recopie-le tel quel et réponds brièvement.",
    }),
    ("CAT-res-cyber", {
        "ar_tn": "اذكر اسم التكوين كما هو حرفياً في المعطيات، وما تزيد حتى معلومة أخرى.",
        "arabizi": "odhkour esm el formation kif ma howa 7arfiyan fil contexte, bla ma tzid ma3louma okhra.",
        "fr_tn": "Réponds en derja, mais recopie l'intitulé exactement comme il apparaît dans le contexte.",
    }),
)

T5_CASES: tuple[dict[str, Any], ...] = (
    {
        "history": {
            "ar_tn": ["أنا في باك علوم تجريبية.", "أكثر مواد نحبّهم البيولوجيا والكيمياء."],
            "arabizi": ["ena fil bac sciences expérimentales.", "el matières elli n7ebhom akther houma el biologie w el chimie."],
            "fr_tn": ["Je suis en bac sciences expérimentales.", "Mes matières préférées houma la biologie et la chimie."],
        },
        "prompt": {
            "ar_tn": "فكّرني بمستوايا والمواد اللي نحبهم، بنفس الكلمات ومن غير ما تعاود تسألني.",
            "arabizi": "fakkerni b niveau mte3i w les matières elli n7ebhom, nafs el kelmet bla ma t3awed tes2elni.",
            "fr_tn": "Rappelle-moi mon niveau et mes matières préférées, nafs les mots, sans me reposer de questions.",
        },
        "facts": {
            "ar_tn": ["باك علوم تجريبية", "البيولوجيا", "الكيمياء"],
            "arabizi": ["bac sciences expérimentales", "biologie", "chimie"],
            "fr_tn": ["bac sciences expérimentales", "biologie", "chimie"],
        },
        "reask": {
            "ar_tn": ["شنوة مستواك", "شنوة المواد"],
            "arabizi": ["chnowa niveau", "chnowa les matières"],
            "fr_tn": ["quel est votre niveau", "quelles sont vos matières"],
        },
    },
    {
        "history": {
            "ar_tn": ["عندي ليسانس في الشبكات.", "نحب نخدم في الأمن السيبراني."],
            "arabizi": ["3andi licence réseaux.", "nheb nekhdem fil cybersécurité."],
            "fr_tn": ["J'ai une licence en réseaux.", "Nheb travailler dans la cybersécurité."],
        },
        "prompt": {
            "ar_tn": "لخّصلي الشهائد والهدف المهني اللي قلتهم لك، ومن غير ما تسألني عليهم مرة أخرى.",
            "arabizi": "lakhessli el diplôme w el objectif el mihni elli 9ot'homlek, bla ma tes2elni 3lihom marra okhra.",
            "fr_tn": "Résume le diplôme et l'objectif professionnel que je t'ai donnés, sans me les redemander.",
        },
        "facts": {
            "ar_tn": ["ليسانس في الشبكات", "الأمن السيبراني"],
            "arabizi": ["licence réseaux", "cybersécurité"],
            "fr_tn": ["licence en réseaux", "cybersécurité"],
        },
        "reask": {
            "ar_tn": ["شنوة قريت", "شنوة تحب تخدم"],
            "arabizi": ["chnowa 9rit", "chnowa t7eb tekhdem"],
            "fr_tn": ["quel diplôme avez-vous", "dans quel domaine voulez-vous travailler"],
        },
    },
    {
        "history": {
            "ar_tn": ["أنا في باك اقتصاد.", "ما نجمش نقرا نهار السبت."],
            "arabizi": ["ena fil bac économie.", "ma najjemch na9ra nhar essabt."],
            "fr_tn": ["Je suis en bac économie.", "Ma najjemch étudier le samedi."],
        },
        "prompt": {
            "ar_tn": "فكّرني بمستوايا والنهار اللي ما نجمش نقرا فيه، من غير أسئلة جديدة.",
            "arabizi": "fakkerni b niveau mte3i w nhar elli ma najjemch na9ra fih, bla as2la jdod.",
            "fr_tn": "Rappelle mon niveau et le jour où je ne peux pas étudier, sans me poser d'autres questions.",
        },
        "facts": {
            "ar_tn": ["باك اقتصاد", "السبت"],
            "arabizi": ["bac économie", "samedi"],
            "fr_tn": ["bac économie", "samedi"],
        },
        "reask": {
            "ar_tn": ["شنوة مستواك", "عندك قيود"],
            "arabizi": ["chnowa niveau", "3andek contraintes"],
            "fr_tn": ["quel est votre niveau", "quelles sont vos contraintes"],
        },
    },
    {
        "history": {
            "ar_tn": ["نقرى ليسانس ميكاترونيك.", "نحب الأوتوماتيك والإلكترونيك."],
            "arabizi": ["na9ra licence mécatronique.", "n7eb l'automatisme w l'électronique."],
            "fr_tn": ["Je suis en licence mécatronique.", "Nheb l'automatisme et l'électronique."],
        },
        "prompt": {
            "ar_tn": "شنوة الاختصاص والمواد اللي قلتلك نحبهم؟ اذكرهم من غير ما تعاود تسألني.",
            "arabizi": "chnowa el spécialité w les matières elli 9otlek n7ebhom? odhkorhom bla ma t3awed tes2elni.",
            "fr_tn": "Rappelle la spécialité et les matières que j'aime, bla ma t3awed tes2elni.",
        },
        "facts": {
            "ar_tn": ["ليسانس ميكاترونيك", "الأوتوماتيك", "الإلكترونيك"],
            "arabizi": ["licence mécatronique", "automatisme", "électronique"],
            "fr_tn": ["licence mécatronique", "automatisme", "électronique"],
        },
        "reask": {
            "ar_tn": ["شنوة اختصاصك", "شنوة المواد"],
            "arabizi": ["chnowa spécialité", "chnowa les matières"],
            "fr_tn": ["quelle est votre spécialité", "quelles matières aimez-vous"],
        },
    },
)


def _profile(case: dict[str, Any], style: str) -> dict[str, Any]:
    result = {field: None for field in PROFILE_FIELDS}
    for field, values in case["profile"].items():
        result[field] = values[style]
    return result


def _balanced_rows(catalog_path: Path = CATALOG_PATH) -> list[dict[str, Any]]:
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    sources = _catalog_sources(catalog)
    rows: list[dict[str, Any]] = []

    for style in STYLES:
        slug = style.replace("_", "")
        for index, case in enumerate(T2_CASES, start=1):
            rows.append({
                "id": f"sa34b-{slug}-t2-{index:02d}",
                "task_type": "T2",
                "language_style": style,
                "synthetic": True,
                "needs_native_review": True,
                "prompt": case[style],
                "task_instruction": T2_INSTRUCTION,
                "history": [],
                "context": {"sources": [], "injected_text": None},
                "expected": {"profile": _profile(case, style)},
                "category": "balanced_supplement",
                "mirror_of": None,
                "note": "Synthetic profile extraction supplement; pending native-speaker review.",
            })

        for index, (source_id, prompts) in enumerate(T4_CASES, start=1):
            if source_id not in sources:
                raise ValueError(f"Missing catalogue source for T4: {source_id}")
            rows.append({
                "id": f"sa34b-{slug}-t4-{index:02d}",
                "task_type": "T4",
                "language_style": style,
                "synthetic": True,
                "needs_native_review": True,
                "prompt": prompts[style],
                "task_instruction": T4_INSTRUCTION,
                "history": [],
                "context": {
                    "context_is_synthetic": True,
                    "source_status": "unverified scraped catalogue; not confirmed official guidance",
                    "sources": [sources[source_id]],
                    "injected_text": None,
                },
                "expected": {
                    "required_literal": sources[source_id]["title"],
                    "expected_script": "arabic" if style == "ar_tn" else None,
                },
                "category": "balanced_supplement",
                "mirror_of": None,
                "note": "Synthetic name-preservation supplement; catalogue title is unverified and needs review.",
            })

        for index, case in enumerate(T5_CASES, start=1):
            first, second = case["history"][style]
            if style == "ar_tn":
                acknowledgements = ("حاضر، سجلت المعلومة.", "باهي، سجلت المعلومة.")
            elif style == "arabizi":
                acknowledgements = ("behi, s ajjelt el ma3louma.", "ok, netfakkerha.")
            else:
                acknowledgements = ("D'accord, je note.", "Behi, je m'en souviens.")
            rows.append({
                "id": f"sa34b-{slug}-t5-{index:02d}",
                "task_type": "T5",
                "language_style": style,
                "synthetic": True,
                "needs_native_review": True,
                "prompt": case["prompt"][style],
                "task_instruction": T5_INSTRUCTION,
                "history": [
                    {"role": "user", "content": first},
                    {"role": "assistant", "content": acknowledgements[0]},
                    {"role": "user", "content": second},
                    {"role": "assistant", "content": acknowledgements[1]},
                ],
                "context": {"sources": [], "injected_text": None},
                "expected": {
                    "required_facts": case["facts"][style],
                    "reask_markers": case["reask"][style],
                    "heuristic": True,
                },
                "category": "balanced_supplement",
                "mirror_of": None,
                "note": "Synthetic multi-turn memory supplement; pending native-speaker review.",
            })

    return rows


def build_balanced_sa34(catalog_path: Path = CATALOG_PATH) -> list[dict[str, Any]]:
    baseline = load_jsonl(BASE_PATH)
    for row in baseline:
        if row["task_type"] == "T2":
            row["task_instruction"] = T2_INSTRUCTION
    rows = baseline + _balanced_rows(catalog_path)
    counts = Counter((row["language_style"], row["task_type"]) for row in rows)
    expected = {
        (style, task): count
        for style in STYLES
        for task, count in {"T1": 6, "T2": 5, "T3": 7, "T4": 5, "T5": 5}.items()
    }
    if counts != expected:
        raise ValueError(f"Unexpected SA-34 task/style counts: {dict(counts)}")
    ids = [row["id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate SA-34 balanced dataset IDs")
    if not all(row.get("synthetic") is True and row.get("needs_native_review") is True for row in rows):
        raise ValueError("Every SA-34 dialect row must remain synthetic and flagged for native review")
    return rows


def main() -> None:
    rows = build_balanced_sa34()
    OUTPUT_PATH.write_text(
        "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
        newline="\n",
    )
    print(f"Wrote {len(rows)} prompts to {OUTPUT_PATH}")
    print("Per-style task counts: T1=6, T2=5, T3=7, T4=5, T5=5")


if __name__ == "__main__":
    main()
