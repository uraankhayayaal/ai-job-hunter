#!/usr/bin/env python3
"""Тесты LLM-компакции и чанков core/triage_vacancies.py (compact_for_llm, pre_matched, чанки)."""
import io
import json
import os
import shutil
import sys
import tempfile
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import triage_vacancies as tv  # noqa: E402


def check(cond, msg):
    if not cond:
        print("FAIL:", msg)
        sys.exit(1)
    print("ok:", msg)


# --- compact_for_llm ---
pm = {"common": ["3-6 лет"], "key": ["go"], "niche": []}
vac = {"id": 123, "title": "Go Dev", "company": "ACME", "exp": "3-6 лет", "remote": True}
c = tv.compact_for_llm(vac, pm)
check(c["id"] == "123", "compact: id -> str")
check(c["title"] == "Go Dev", "compact: title")
check(c["company"] == "ACME", "compact: company")
check(c["salary"] == "", "compact: salary пуст")
check(c["schedule"] == "", "compact: schedule пуст")
check(c["api_skills"] == [], "compact: api_skills пуст")
check(c["pre_matched"] == pm, "compact: pre_matched passthrough")
check("Go Dev" in c["text_snippet"] and "ACME" in c["text_snippet"], "compact: snippet title+company")
check("(удалённо)" in c["text_snippet"], "compact: remote-маркер")
c2 = tv.compact_for_llm({"id": 1, "title": "X" * 2000, "company": "", "exp": "", "remote": False},
                        {"common": [], "key": [], "niche": []})
check(len(c2["text_snippet"]) == tv.SNIPPET_LIMIT, "compact: snippet обрезан до лимита")

# --- pre_matched_for / load_skill_index ---
compiled, exp_patterns = tv.load_skill_index()
check(isinstance(compiled, list), "load_skill_index: compiled — список")
res = tv.pre_matched_for({"title": "Go developer", "company": "ACME", "exp": "3-6 лет"},
                         compiled, exp_patterns)
check(set(res.keys()) == {"common", "key", "niche"}, "pre_matched: ключи слоёв")
res_empty = tv.pre_matched_for({"title": "x", "company": "y", "exp": ""}, [], [])
check(res_empty == {"common": [], "key": [], "niche": []}, "pre_matched: пустой индекс -> пусто")

# --- main(): for_llm + чанки + очистка устаревших (изолированный tmp) ---
tmp = tempfile.mkdtemp()
data_tmp = tempfile.mkdtemp(prefix="triage_llm_data_")
try:
    items = [{"id": str(i), "title": "T%d" % i, "company": "ACME-CORP",
              "exp": "", "remote": False} for i in range(1, 56)]
    with open(os.path.join(tmp, "r1_p1.json"), "w", encoding="utf-8") as f:
        json.dump({"page": "1", "resume": "h", "total": "55", "count": 55, "items": items}, f)
    # устаревший чанк за пределами текущего количества (55 -> 3 чанка) -> должен очиститься в []
    with open(os.path.join(tmp, "chunk_r1_04.json"), "w", encoding="utf-8") as f:
        json.dump([{"id": "stale"}], f)

    sys.argv = ["triage_vacancies.py", "--resume", "R1", "--search-dir", tmp,
                "--data-dir", data_tmp, "--chunk-size", "25", "--json"]
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            tv.main()
    except SystemExit:
        pass
    out = json.loads(buf.getvalue())
    check(out["status"] == "ok", "main: status ok")
    s = out["summary"]["R1"]
    check(s["candidates"] == 55, "main: 55 кандидатов")
    check(s["for_llm"] == 55, "main: for_llm 55")
    check(s["chunks"] == 3, "main: 3 чанка (25+25+5)")

    c1 = json.load(open(os.path.join(tmp, "chunk_r1_01.json"), encoding="utf-8"))
    c2 = json.load(open(os.path.join(tmp, "chunk_r1_02.json"), encoding="utf-8"))
    c3 = json.load(open(os.path.join(tmp, "chunk_r1_03.json"), encoding="utf-8"))
    check(len(c1) == 25, "чанк 01 = 25")
    check(len(c2) == 25, "чанк 02 = 25")
    check(len(c3) == 5, "чанк 03 = 5")
    check(c1[0]["id"] == "1" and c3[-1]["id"] == "55", "чанки покрывают все ID по порядку")
    stale = json.load(open(os.path.join(tmp, "chunk_r1_04.json"), encoding="utf-8"))
    check(stale == [], "устаревший чанк 04 очищен в []")
    for_llm = json.load(open(os.path.join(tmp, "for_llm_r1.json"), encoding="utf-8"))
    check(len(for_llm) == 55, "for_llm файл = 55")
    check(set(for_llm[0].keys()) == {"id", "title", "company", "salary", "schedule",
                                     "api_skills", "pre_matched", "text_snippet"},
          "for_llm: полный набор полей")
finally:
    shutil.rmtree(tmp)
    shutil.rmtree(data_tmp, ignore_errors=True)

print("OK: все проверки LLM-компакции/чанков пройдены")
