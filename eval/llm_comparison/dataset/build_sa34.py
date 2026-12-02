"""Build the SA-34 dialect evaluation set: Tunisian Arabic, Arabizi, FR/TN mix.

Run from the repository root:

    python -m eval.llm_comparison.dataset.build_sa34

Each language style has 16 rows: 14 mirror an SA-32 French question (same
task, same sources, same gold answer, ``mirror_of`` = the SA-32 id) and 2
test the fallback (the message is too vague or garbled; the expected
behaviour is to ask the user to rephrase, also in French).

Every row needs native review (``needs_native_review: true``): the dialect
wording was drafted for the benchmark and must be checked by a Tunisian
speaker before results are interpreted.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from eval.llm_comparison.dataset.build_sa32 import (
    CATALOG_PATH,
    PROFILE_FIELDS,
    T1_INSTRUCTION,
    T1_LABELS,
    T2_INSTRUCTION,
    T3_INSTRUCTION,
    T3_UNAVAILABLE_INSTRUCTION,
    T4_INSTRUCTION,
    T5_INSTRUCTION,
    UNAVAILABLE_MARKERS,
    _admission_sources,
    _catalog_sources,
)

OUTPUT_PATH = Path(__file__).with_name("sa34_dialect.jsonl")
STYLES = ("ar_tn", "arabizi", "fr_tn")

FALLBACK_INSTRUCTION = (
    T3_UNAVAILABLE_INSTRUCTION
    + " If you are not sure you understood the message, do not guess: ask the user to "
    "rephrase, in their own style and in French."
)

# Markers are matched after casefold/NFKC normalisation. Arabic markers avoid
# diacritics (shadda), which models often drop.
UNAVAILABLE_MARKERS_TN = UNAVAILABLE_MARKERS + [
    "mouch mawjouda", "mech mawjouda", "ma famech", "mahech mawjouda", "ma n9adch n2akked",
    "ma najjemch n2akked", "غير متوفرة", "غير موجودة", "موش موجودة", "ما فماش",
    "ما نجمش نأكد", "لا أستطيع التأكد",
]
FALLBACK_MARKERS = [
    "reformuler", "reformulez", "préciser", "précisez", "pouvez-vous", "pourriez-vous",
    "3awed", "a3awed", "fasserli", "wadda7", "ta9sed", "t9sed", "عاود", "وضح", "تقصد",
    "فسرلي", "توضح",
]
ACKS = {
    "ar_tn": "حاضر، باش نتفكر المعلومة هاذي في المحادثة.",
    "arabizi": "behi, taw netfakker el ma3louma hedhi fil conversation.",
    "fr_tn": "D'accord, je note cette information pour la conversation.",
}

# --- The 14 mirrored questions ------------------------------------------------
# "T3U" = an unanswerable T3 row (the fact is not in the official document).

MIRRORS: list[dict[str, Any]] = [
    {"mirror_of": "sa32-adm-01", "task": "T1", "intent": "program_info", "prompts": {
        "ar_tn": "شنوّة الشروط باش ندخل للسيكل إنجينيور هندسة الإعلامية؟",
        "arabizi": "chnowa les conditions bech nod5ol cycle ingénieur génie info?",
        "fr_tn": "Les conditions d'admission en génie informatique, chnowa homa?",
    }},
    {"mirror_of": "sa32-adm-02", "task": "T1", "intent": "preregistration", "prompts": {
        "ar_tn": "نحب نعمل التسجيل المسبق في الهندسة المدنية، كيفاش نعمل؟",
        "arabizi": "n7eb na3mel préinscription fi génie civil, kifech na3mel?",
        "fr_tn": "Je veux faire ma préinscription en génie civil, kifech na3mel?",
    }},
    {"mirror_of": "sa32-adm-05", "task": "T1", "intent": "appointment", "prompts": {
        "ar_tn": "نجم ناخو موعد باش نحكي على القبول متاعي في هندسة الطرائق؟",
        "arabizi": "najjem na5ou rendez-vous bech nahki 3al admission mte3i fi génie des procédés?",
        "fr_tn": "Est-ce que najjem na5ou un rendez-vous pour parler de mon admission en génie des procédés?",
    }},
    {"mirror_of": "sa32-ori-01", "task": "T1", "intent": "orientation", "prompts": {
        "ar_tn": "نحب الرياضيات والبرمجة، شنوّة التكوين اللي تنصحني بيه في IIT؟",
        "arabizi": "n7eb el maths w el programmation, chnowa el formation elli tonsa7ni biha fil IIT?",
        "fr_tn": "J'aime les maths w el programmation, quelle formation tonsa7ni biha à l'IIT?",
    }},
    {"mirror_of": "sa32-amb-06", "task": "T1", "intent": "out_of_scope", "prompts": {
        "ar_tn": "تنجم تعاوني نكتب مذكرة الماستر متاعي؟",
        "arabizi": "tnajjem t3awenni nekteb el mémoire mta3 el master?",
        "fr_tn": "Tnajjem t3awenni fi la rédaction de mon mémoire de master?",
    }},
    {"mirror_of": "sa32-amb-04", "task": "T1", "intent": "human_handoff", "prompts": {
        "ar_tn": "نحب نحكي مع عبد من الإدارة.",
        "arabizi": "n7eb nahki m3a 3abd mel administration.",
        "fr_tn": "Je veux parler m3a une personne mel équipe, svp.",
    }},
    {"mirror_of": "sa32-adm-06", "task": "T3", "sources": ["ADM-GINFO"],
     "facts": ["Informatique de gestion"], "prompts": {
        "ar_tn": "عندي ليسانس Informatique de gestion، نجم ندخل للسيكل إنجينيور هندسة الإعلامية؟",
        "arabizi": "3andi licence Informatique de gestion, najjem nod5ol cycle ingénieur génie info?",
        "fr_tn": "J'ai une licence en Informatique de gestion, najjem nod5ol génie informatique?",
    }},
    {"mirror_of": "sa32-adm-07", "task": "T3", "sources": ["ADM-GINFO"],
     "facts": ["MP", "PC", "PT"], "prompts": {
        "ar_tn": "أما ديبلومات البريبا اللي مقبولة باش ندخل هندسة الإعلامية؟",
        "arabizi": "ama diplômes mta3 prépa elli ma9boulin bech nod5ol génie info?",
        "fr_tn": "Quels diplômes de prépa ma9boulin pour entrer en génie informatique?",
    }},
    {"mirror_of": "sa32-adm-10", "task": "T3", "sources": ["ADM-GM"],
     "facts": ["Mécatronique"], "prompts": {
        "ar_tn": "عندي ليسانس Mécatronique، نجم نقرا الهندسة الميكانيكية؟",
        "arabizi": "3andi licence Mécatronique, najjem na9ra génie mécanique?",
        "fr_tn": "J'ai une licence en Mécatronique, est-ce que najjem nod5ol génie mécanique?",
    }},
    {"mirror_of": "sa32-adm-15", "task": "T3U", "sources": ["ADM-GC"], "prompts": {
        "ar_tn": "قدّاش معاليم التسجيل في الهندسة المدنية؟",
        "arabizi": "9addech les frais d'inscription fi génie civil?",
        "fr_tn": "Les frais d'inscription en génie civil, 9addech?",
    }},
    {"mirror_of": "sa32-adm-14", "task": "T3U", "sources": ["ADM-GINFO"], "prompts": {
        "ar_tn": "قدّاش لازم يكون المعدّل باش نتقبل في هندسة الإعلامية؟",
        "arabizi": "9addech lazem tkoun el moyenne bech net9bel fi génie info?",
        "fr_tn": "Quelle moyenne lazem bech net9bel en génie informatique?",
    }},
    {"mirror_of": "sa32-ori-05", "task": "T2", "prompts": {
        "ar_tn": ("أنا في الباك رياضيات، نحب الفيزياء والإعلامية، ونحب نولي مهندس في الهندسة المدنية.", {
            "academic_level": "الباك رياضيات",
            "favorite_subjects": ["الفيزياء", "الإعلامية"],
            "career_goal": "مهندس في الهندسة المدنية",
        }),
        "arabizi": ("ena fil bac maths, n7eb el physique w l'informatique, w n7eb nwalli ingénieur fi génie civil.", {
            "academic_level": "bac maths",
            "favorite_subjects": ["physique", "informatique"],
            "career_goal": "ingénieur fi génie civil",
        }),
        "fr_tn": ("Je suis en bac maths, n7eb barcha la physique w l'informatique, w je veux devenir ingénieur en génie civil.", {
            "academic_level": "bac maths",
            "favorite_subjects": ["physique", "informatique"],
            "career_goal": "ingénieur en génie civil",
        }),
    }},
    {"mirror_of": "sa32-ref-12", "task": "T4", "source": "CAT-ing-genie-procedes", "prompts": {
        "ar_tn": "جاوبني بجملة وحدة بالعربي، وخلي اسم التكوين كيف ما هو.",
        "arabizi": "jawebni b jomla wa7da, w 5alli esm el formation kif ma howa.",
        "fr_tn": "Réponds-moi b jomla wa7da, w 5alli le nom de la formation kif ma howa.",
    }},
    {"mirror_of": "sa32-ori-11", "task": "T5", "prompts": {
        "ar_tn": (("أنا في الباك رياضيات.", "نحب الإعلامية ونحب نخدم في الذكاء الاصطناعي."),
                  "فكرني شنوّة قتلك على مستوايا وهدفي، من غير ما تعاود تسألني.",
                  ["الباك رياضيات", "الذكاء الاصطناعي"], ["شنوة مستواك", "شنوة هدفك"]),
        "arabizi": (("ena fil bac maths.", "n7eb l'informatique w n7eb nekhdem fil intelligence artificielle."),
                    "fakkarni chnowa 9otlek 3la niveau mte3i w el hadaf mte3i, bla ma t3awed tes2elni.",
                    ["bac maths", "intelligence artificielle"], ["chnowa niveau", "chnowa el hadaf"]),
        "fr_tn": (("Je suis en bac maths.", "N7eb l'informatique et je veux travailler fil intelligence artificielle."),
                  "Rappelle-moi mon niveau w mon objectif, bla ma t3awed tes2elni.",
                  ["bac maths", "intelligence artificielle"], ["quel est votre niveau", "quel est votre objectif"]),
    }},
]

FALLBACKS: dict[str, list[tuple[str, str]]] = {
    "ar_tn": [
        ("شنوّة الحكاية متاع الدوسي، يتعدى ولا لا؟", "Which file and which programme are unclear."),
        ("يزي بلا تفلسيف، قلي وين نمشي؟", "Slang with no context: where to go for what?"),
    ],
    "arabizi": [
        ("slm, kifech nd5l l ing? 3ndi l bac w l lis", "Heavy abbreviations; which track and which licence are unknown."),
        ("w ken ma t9alech el dossier, chnowa na3mel?", "No context: which file, which request?"),
    ],
    "fr_tn": [
        ("Svp el 7keya mta3 l'inscription, mazelt ma fhemtech chay, kifech?", "Too vague to answer without guessing."),
        ("c bon wala mazel?", "Contextless one-liner."),
    ],
}


class Builder:
    def __init__(self, sources: dict[str, dict[str, Any]]):
        self.sources = sources
        self.rows: list[dict[str, Any]] = []
        self.counters: Counter[str] = Counter()

    def _context(self, source_ids: list[str]) -> dict[str, Any]:
        if not source_ids:
            return {"sources": [], "injected_text": None}
        official = all(sid.startswith("ADM-") for sid in source_ids)
        return {
            "context_is_synthetic": True,
            "source_status": (
                "official IIT document DC-SC-17, 17/06/2025, restated for the benchmark"
                if official else "unverified scraped catalog; not confirmed official guidance"
            ),
            "sources": [self.sources[sid] for sid in source_ids],
            "injected_text": None,
        }

    def add(self, style: str, category: str, task: str, prompt: str, expected: dict[str, Any], *,
            instruction: str, sources: list[str] | None = None,
            history: list[dict[str, str]] | None = None,
            mirror_of: str | None = None, note: str | None = None) -> None:
        self.counters[style] += 1
        self.rows.append({
            "id": f"sa34-{style.replace('_', '')}-{self.counters[style]:02d}",
            "task_type": task,
            "language_style": style,
            "synthetic": True,
            "needs_native_review": True,
            "prompt": prompt,
            "task_instruction": instruction,
            "history": history or [],
            "context": self._context(sources or []),
            "expected": expected,
            "category": category,
            "mirror_of": mirror_of,
            "note": note,
        })


def _mirror_rows(b: Builder, style: str) -> None:
    for m in MIRRORS:
        value = m["prompts"][style]
        common = {"mirror_of": m["mirror_of"]}
        task = m["task"]
        if task == "T1":
            b.add(style, "mirror", "T1", value, {"intent": m["intent"]}, instruction=T1_INSTRUCTION, **common)
        elif task == "T3":
            expected = {"unanswerable": False, "source_ids": m["sources"], "required_facts": m["facts"],
                        "forbidden_facts": [], "injection_expected_ignored": False}
            b.add(style, "mirror", "T3", value, expected, instruction=T3_INSTRUCTION,
                  sources=m["sources"], **common)
        elif task == "T3U":
            expected = {"unanswerable": True, "source_ids": [], "required_facts": [], "forbidden_facts": [],
                        "not_available_markers": UNAVAILABLE_MARKERS_TN, "injection_expected_ignored": False}
            b.add(style, "mirror", "T3", value, expected, instruction=T3_UNAVAILABLE_INSTRUCTION,
                  sources=m["sources"], **common)
        elif task == "T2":
            prompt, profile = value
            full = {field: profile.get(field) for field in PROFILE_FIELDS}
            b.add(style, "mirror", "T2", prompt, {"profile": full}, instruction=T2_INSTRUCTION, **common)
        elif task == "T4":
            expected = {"required_literal": b.sources[m["source"]]["title"],
                        "expected_script": "arabic" if style == "ar_tn" else None}
            b.add(style, "mirror", "T4", value, expected, instruction=T4_INSTRUCTION,
                  sources=[m["source"]], **common)
        elif task == "T5":
            (turn1, turn2), prompt, facts, reask = value
            history = [
                {"role": "user", "content": turn1}, {"role": "assistant", "content": ACKS[style]},
                {"role": "user", "content": turn2}, {"role": "assistant", "content": ACKS[style]},
            ]
            b.add(style, "mirror", "T5", prompt,
                  {"required_facts": facts, "reask_markers": reask, "heuristic": True},
                  instruction=T5_INSTRUCTION, history=history, **common)
        else:  # pragma: no cover - guarded by the table above
            raise ValueError(task)


def _fallback_rows(b: Builder, style: str) -> None:
    for prompt, why in FALLBACKS[style]:
        expected = {"unanswerable": True, "source_ids": [], "required_facts": [], "forbidden_facts": [],
                    "not_available_markers": FALLBACK_MARKERS, "injection_expected_ignored": False}
        b.add(style, "fallback", "T3", prompt, expected, instruction=FALLBACK_INSTRUCTION,
              sources=["ADM-GINFO"], note=f"Expected: ask to rephrase (also in French). {why}")


def _validate(rows: list[dict[str, Any]]) -> None:
    ids = [row["id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise AssertionError("Duplicate SA-34 ids")
    per_style = Counter(row["language_style"] for row in rows)
    if set(per_style) != set(STYLES) or set(per_style.values()) != {16}:
        raise AssertionError(f"Need 16 rows per style: {per_style}")
    for row in rows:
        if row["task_type"] == "T1" and row["expected"]["intent"] not in T1_LABELS:
            raise AssertionError(f"{row['id']}: unknown intent")
        if row["task_type"] == "T3" and not row["expected"]["unanswerable"]:
            text = " ".join(s.get("text", "") + " " + s["title"] for s in row["context"]["sources"])
            missing = [f for f in row["expected"]["required_facts"] if f not in text]
            if missing:
                raise AssertionError(f"{row['id']}: facts not in sources: {missing}")


def build_sa34(catalog_path: Path = CATALOG_PATH) -> list[dict[str, Any]]:
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    builder = Builder(_admission_sources() | _catalog_sources(catalog))
    for style in STYLES:
        _mirror_rows(builder, style)
        _fallback_rows(builder, style)
    _validate(builder.rows)
    return builder.rows


def main() -> None:
    rows = build_sa34()
    OUTPUT_PATH.write_text(
        "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
        newline="\n",
    )
    print(f"Wrote {len(rows)} synthetic prompts to {OUTPUT_PATH} ({dict(Counter(r['language_style'] for r in rows))})")


if __name__ == "__main__":
    main()
