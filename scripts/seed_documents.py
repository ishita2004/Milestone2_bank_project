"""Upload the five core policy documents through document-service (-> Azure Blob `bank-policies`) and run ingestion.

Usage: python scripts/seed_documents.py            (the demo document in sample-docs/demo is NOT uploaded here)
Saves the ingestion report to docs/evidence/ingestion-report.json.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bankclient import admin_token, call, wait_healthy  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
wait_healthy()
token = admin_token()
docs_dir = os.path.join(ROOT, "sample-docs")
for name in sorted(os.listdir(docs_dir)):
    path = os.path.join(docs_dir, name)
    if os.path.isfile(path):
        r = call("POST", "/documents", token=token, file_path=path)
        print(f"upload {name:45s} -> {r.status} {r.get('blob_path', r.body)}")
print("\ningesting (embedding with Azure OpenAI)...")
r = call("POST", "/ai/ingest", {}, token=token, timeout=600)
print(json.dumps(r.body, indent=2))
os.makedirs(os.path.join(ROOT, "docs", "evidence"), exist_ok=True)
with open(os.path.join(ROOT, "docs", "evidence", "ingestion-report.json"), "w", encoding="utf-8") as fh:
    json.dump(r.body, fh, indent=2)
stats = call("GET", "/ai/vector-stats", token=token).body
with open(os.path.join(ROOT, "docs", "evidence", "vector-db-stats.json"), "w", encoding="utf-8") as fh:
    json.dump(stats, fh, indent=2)
print("\nvector DB:", stats.get("points_count"), "points", stats.get("chunks_per_document"))
sys.exit(0 if r.status == 200 else 1)
