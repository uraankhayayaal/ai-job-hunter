#!/usr/bin/env python3
"""Local eval: how well a resume covers the key skills of golden vacancies.

For each golden vacancy (data/golden_vacancies.json) the three requirement
layers (треб_общие / треб_ключевые / треб_нишевые) are split into phrases
(';' separated) and checked against the resume text. A weighted coverage score
is produced, optionally compared against a previous resume version (--before).

Weights: общие 0.25, ключевые 0.5, нишевые 0.25.

Exit 0 = ok, exit 1 = error (e.g. golden file missing).
With --json prints: {"status": "ok"|"error", "summary": {...}, "errors": [...]}
"""
import argparse
import json
import os
import re
import sys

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
YEAR_RE = re.compile(r"\d{1,2}\s*\+?\s*(?:лет|года|году|опыта|опыт)")
RESUME_YEARS_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:лет|года|году|опыта)")


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def load_golden(path):
    if not os.path.exists(path):
        return None, "golden file not found: %s" % path
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        return None, "golden file unreadable: %s" % e
    if isinstance(data, dict):
        vacs = data.get("vacancies", [])
    elif isinstance(data, list):
        vacs = data
    else:
        return None, "unexpected golden format (need {vacancies:[...]} or [...])"
    if not isinstance(vacs, list):
        return None, "golden 'vacancies' is not a list"
    return vacs, None


def split_years(phrase):
    p = phrase.lower()
    m = YEAR_RE.search(p)
    n = None
    if m:
        n = int(re.match(r"(\d{1,2})", m.group(0)).group(1))
        p = p.replace(m.group(0), " ")
    return n, p


def tokens_of(s):
    toks = re.findall(r"[a-zа-яё0-9]+", s.lower())
    core = [t for t in toks if t not in FUNC_WORDS]
    return core if core else toks


def resume_years(text):
    best = None
    for m in RESUME_YEARS_RE.finditer(text.lower()):
        v = int(m.group(1))
        if best is None or v > best:
            best = v
    return best


def make_checker(resume_text):
    rl = resume_text.lower()
    rwords = re.findall(r"[a-zа-яё0-9]+", rl)
    ry = resume_years(resume_text)

    def word_present(t):
        te = re.escape(t)
        if re.search(r"(?<![a-zа-яё0-9])" + te + r"(?![a-zа-яё0-9])", rl):
            return True
        if len(t) >= 6:
            pref = t[:6]
            for w in rwords:
                if len(w) >= 6 and (w.startswith(pref) or t.startswith(w[:6])):
                    return True
        return False

    def is_covered(phrase):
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


def score_vacancy(vac, is_covered):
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


def aggregate(per_vacancy):
    if not per_vacancy:
        return {"overall_score": 0.0, "layers": {l: {"coverage": 0.0, "covered": 0, "total": 0} for l in LAYERS}}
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


def main():
    ap = argparse.ArgumentParser(description="Score a resume against golden vacancies")
    ap.add_argument("--resume-text", required=True, help="path to current resume text")
    ap.add_argument("--before", default="", help="path to previous resume text (for delta)")
    ap.add_argument("--golden", default=DEFAULT_GOLDEN, help="path to golden vacancies JSON")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    vacs, err = load_golden(args.golden)
    if err:
        payload = {"status": "error", "summary": {}, "errors": [err]}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print("ERROR: " + err)
        sys.exit(1)

    try:
        resume_text = read_text(args.resume_text)
    except Exception as e:
        payload = {"status": "error", "summary": {}, "errors": ["resume text unreadable: %s" % e]}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print("ERROR: resume text unreadable: %s" % e)
        sys.exit(1)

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
            "layers": {l: res["layers"][l]["coverage"] for l in LAYERS},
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
                "layers": {l: before["layers"][l]["coverage"] for l in LAYERS},
            }
            delta = {"overall": round(after["overall_score"] - before["overall_score"], 4)}
            for l in LAYERS:
                delta[l] = round(after["layers"][l]["coverage"] - before["layers"][l]["coverage"], 4)
            summary["delta"] = delta
        except Exception as e:
            summary["before_error"] = str(e)

    payload = {"status": "ok", "summary": summary, "errors": []}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print("score_resume: %d golden vacancies, overall=%.3f"
              % (len(vacs), after["overall_score"]))
        for l in LAYERS:
            info = after["layers"][l]
            print("  %-14s %.2f (%d/%d)" % (l, info["coverage"], info["covered"], info["total"]))
        if "delta" in summary:
            d = summary["delta"]
            print("  delta overall=%+.3f" % d["overall"])
            for l in LAYERS:
                print("    %s %+.3f" % (l, d[l]))

    sys.exit(0)


if __name__ == "__main__":
    main()
