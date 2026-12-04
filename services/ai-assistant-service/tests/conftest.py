import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp()
os.environ.setdefault("AI_DB", os.path.join(_tmp, "ai.db"))
os.environ.setdefault("AI_AUDIT_LOG", os.path.join(_tmp, "audit.jsonl"))
