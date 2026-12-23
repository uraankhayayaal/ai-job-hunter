import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storage
print(json.dumps({"hashes": storage.load_resume_hashes()}, ensure_ascii=False))
