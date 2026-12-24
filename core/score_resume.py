"""Локальная оценка: насколько резюме покрывает ключевые навыки эталонных вакансий.

Для каждой эталонной вакансии (golden_vacancies.json) три слоя требований
(треб_общие / треб_ключевые / треб_нишевые) режутся на фразы (';' разделитель)
и сверяются с текстом резюме. Взвешенная оценка покрытия, опционально —
сравнение с предыдущей версией резюме (--before).

Веса: общие 0.25, ключевые 0.5, нишевые 0.25.

Ядро — load_golden/split_years/tokens_of/resume_years/make_checker/score_vacancy/
aggregate: чистые функции. CLI — main().
Коды выхода: 0 = ок; 1 = ошибка (например, golden-файл не найден).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
DEFAULT_GOLDEN = os.path.join(DATA, "golden_vacancies.json")

LAYERS = ["треб_общие", "треб_ключевые", "треб_нишевые"]
WEIGHTS = {"треб_общие": 0.25, "треб_ключевые": 0.5, "треб_нишевые": 0.25}

FUNC_WORDS = {
    "и", "в", "на", "для", "с", "со", "из", "по", "о", "об", "от", "до",
    "а", "но", "или", "не", "при", "к", "у", "через", "без", "после",
    "перед", "иметь", "имея", "опыт", "опыта", "работа", "работы",
    "лет", "года", "год", "году", "уровень", "level", "junior", "middle",
    "senior", "jr", "sr", "ml",
}
YEAR_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:лет|года|году|опыта|опыт)")
RESUME_YEARS_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:лет|года|году|опыта)")


def read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def load_golden(path: str) -> tuple[list[dict], str | None]:
    """Эталонные вакансии: {vacancies:[...]} или [...] -> (список, ошибка)."""
    if not os.path.exists(path):
        return [], f"golden file not found: {path}"
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        return [], f"golden file unreadable: {e}"
    if isinstance(data, dict):
        vacs = data.get("vacancies", [])
    elif isinstance(data, list):
        vacs = data
    else:
        return [], "unexpected golden format (need {vacancies:[...]} or [...])"
    if not isinstance(vacs, list):
        return [], "golden 'vacancies' is not a list"
    return vacs, None


def split_years(phrase: str) -> tuple[int | None, str]:
    """Выделить «N лет/опыта» из фразы: (N, фраза без года)."""
    p = phrase.lower()
    m = YEAR_RE.search(p)
    n = None
    if m:
        n = int(m.group(1))
        p = p.replace(m.group(0), " ")
    return n, p


def tokens_of(s: str) -> list[str]:
    """Токены фразы без служебных слов (если все служебные — вернуть все)."""
    toks = re.findall(r"[a-zа-яё0-9]+", s.lower())
    core = [t for t in toks if t not in FUNC_WORDS]
    return core if core else toks


def resume_years(text: str) -> int | None:
    """Максимальный указанный в резюме опыт (в годах) или None."""
    best = None
    for m in RESUME_YEARS_RE.finditer(text.lower()):
        v = int(m.group(1))
        if best is None or v > best:
            best = v
    return best


def make_checker(resume_text: str) -> Callable[[str], bool]:
    """Чекер покрытия: фраза требования -> покрыта ли она текстом резюме."""
    rl = resume_text.lower()
    rwords = re.findall(r"[a-zа-яё0-9]+", rl)
    ry = resume_years(resume_text)

    def word_present(t: str) -> bool:
        te = re.escape(t)
        if re.search(r"(?<![a-zа-яё0-9])" + te + r"(?![a-zа-яё0-9])", rl):
            return True
        if len(t) >= 6:
            pref = t[:6]
            for w in rwords:
                if len(w) >= 6 and (w.startswith(pref) or t.startswith(w[:6])):
                    return True
        return False

    def is_covered(phrase: str) -> bool:
        p = (phrase or "").strip().lower()
        if not p:
            return True
        n, p2 = split_years(p)
        if n is not None and (ry is None or ry < n):
            return False
        toks = tokens_of(p2)
        if not toks:
            return True
        if len(toks) == 1:
            return word_present(toks[0])
        compact = p2.replace(" ", "")
        if compact and compact in rl.replace(" ", ""):
            return True
        return all(word_present(t) for t in toks)

    return is_covered


def score_vacancy(vac: dict, is_covered: Callable[[str], bool]) -> dict:
    """Оценка одной вакансии: покрытие по слоям + взвешенный итог."""
    layers = {}
    total_weighted = 0.0
    for layer in LAYERS:
        raw = (vac.get(layer) or "").strip()
        phrases = [x.strip() for x in raw.split(";") if x.strip()]
        covered = sum(1 for ph in phrases if is_covered(ph))
        cov = (covered / len(phrases)) if phrases else 0.0
        layers[layer] = {"covered": covered, "total": len(phrases), "coverage": round(cov, 4)}
        total_weighted += WEIGHTS[layer] * cov
    return {"score": round(total_weighted, 4), "layers": layers}


def aggregate(per_vacancy: list[dict]) -> dict:
    """Агрегация по вакансиям: средний score + покрытие по слоям."""
    if not per_vacancy:
        return {"overall_score": 0.0,
                "layers": {layer: {"coverage": 0.0, "covered": 0, "total": 0}
                           for layer in LAYERS}}
    overall = sum(v["score"] for v in per_vacancy) / len(per_vacancy)
    layers = {}
    for layer in LAYERS:
        tot = sum(v["layers"][layer]["total"] for v in per_vacancy)
        cov = sum(v["layers"][layer]["covered"] for v in per_vacancy)
        layers[layer] = {
            "coverage": round(cov / tot, 4) if tot else 0.0,
            "covered": cov,
            "total": tot,
        }
    return {"overall_score": round(overall, 4), "layers": layers}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Score a resume against golden vacancies")
    ap.add_argument("--resume-text", required=True, help="path to current resume text")
    ap.add_argument("--before", default="", help="path to previous resume text (for delta)")
    ap.add_argument("--golden", default=DEFAULT_GOLDEN, help="path to golden vacancies JSON")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    vacs, err = load_golden(args.golden)
    if err:
        payload = {"status": "error", "summary": {}, "errors": [err]}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print("ERROR: " + err)
        return 1

    try:
        resume_text = read_text(args.resume_text)
    except Exception as e:
        payload = {"status": "error", "summary": {}, "errors": [f"resume text unreadable: {e}"]}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"ERROR: resume text unreadable: {e}")
        return 1

    is_covered = make_checker(resume_text)
    full_results = [(vac, score_vacancy(vac, is_covered)) for vac in vacs]
    after = aggregate([res for _, res in full_results])
    per_vacancy = []
    for vac, res in full_results:
        per_vacancy.append({
            "id": vac.get("id"),
            "title": vac.get("title"),
            "company": vac.get("company"),
            "score": res["score"],
            "layers": {layer: res["layers"][layer]["coverage"] for layer in LAYERS},
        })

    summary = {
        "golden_vacancies": len(vacs),
        "resume_chars": len(resume_text),
        "overall_score": after["overall_score"],
        "layers": after["layers"],
        "per_vacancy": per_vacancy,
    }

    if args.before:
        try:
            before_text = read_text(args.before)
            bc = make_checker(before_text)
            b_per = [score_vacancy(v, bc) for v in vacs]
            before = aggregate(b_per)
            summary["before"] = {
                "overall_score": before["overall_score"],
                "layers": {layer: before["layers"][layer]["coverage"]
                           for layer in LAYERS},
            }
            delta = {"overall": round(after["overall_score"] - before["overall_score"], 4)}
            for layer in LAYERS:
                delta[layer] = round(after["layers"][layer]["coverage"]
                                     - before["layers"][layer]["coverage"], 4)
            summary["delta"] = delta
        except Exception as e:
            summary["before_error"] = str(e)

    payload = {"status": "ok", "summary": summary, "errors": []}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(f"score_resume: {len(vacs)} golden vacancies, "
              f"overall={after['overall_score']:.3f}")
        for layer in LAYERS:
            info = after["layers"][layer]
            print(f"  {layer:<14} {info['coverage']:.2f} "
                  f"({info['covered']}/{info['total']})")
        if "delta" in summary:
            d = summary["delta"]
            print(f"  delta overall={d['overall']:+.3f}")
            for layer in LAYERS:
                print(f"    {layer} {d[layer]:+.3f}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
