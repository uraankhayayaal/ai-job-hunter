import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_hh
h = "862b379cff112731e60039ed1f6448414f3474"
url = "https://hh.ru/search/vacancy?resume_hash=%s&page=0&order=DATE" % h
status, headers, html = probe_hh.fetch(url)
lines = probe_hh.html_to_lines(html)
print(json.dumps({
    "url": url,
    "status": status,
    "len": len(html),
    "first_30": lines[:30],
}, ensure_ascii=False, indent=1))
