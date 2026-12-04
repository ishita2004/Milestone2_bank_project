"""Controlled Gen-AI experiments E1-E5 (+ threshold sweep and guardrail suite) against the running stack.

One variable is changed at a time; everything else stays at the baseline configuration.
Prerequisites: stack running, .env has Azure OpenAI values, core documents seeded (python scripts/seed_documents.py).
Usage:   python eval/run_experiments.py [E1 E2 E3 E4 E5 GUARD]      (default: all)
Outputs: eval/results/<experiment>.csv (every call), eval/results/summary.json, docs/05-experiment-results.md
Cost:    roughly 250 chat calls + 5 re-ingestions; with gpt-5-nano + text-embedding-3-small this is well under USD 0.50.
"""
from __future__ import annotations

import csv
import difflib
import itertools
import json
import os
import re
import statistics
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
from bankclient import admin_token, call, wait_healthy  # noqa: E402

RESULTS = os.path.join(HERE, "results")
BASE = {"prompt_version": "v3", "top_k": 4, "similarity_threshold": None, "collection": None}
QUESTIONS = list(csv.DictReader(open(os.path.join(HERE, "evaluation.csv"), encoding="utf-8")))
CORE = [q for q in QUESTIONS if q["type"] in ("answerable", "multi-part", "unanswerable")]       # Q01-Q12
ANSWERABLE = [q for q in CORE if q["expected_status"] == "answered"]
TOKEN = None
summary: dict = {"run_at": datetime.now().isoformat(timespec="seconds")}


# ------------------------------------------------------------------ helpers
def ask(question: str, **experiment) -> dict:
    exp = {k: v for k, v in {**BASE, **experiment}.items() if v is not None}
    t = time.perf_counter()
    r = call("POST", "/ai/chat", {"question": question, "experiment": exp}, token=TOKEN, timeout=180)
    body = r.body if isinstance(r.body, dict) else {"raw": r.body}
    body["_http"] = r.status
    body["_wall_ms"] = int((time.perf_counter() - t) * 1000)
    return body


def keywords_ok(q: dict, answer: str) -> bool:
    if not q["expected_keywords"]:
        return True
    text = (answer or "").lower().replace(" ", " ")
    return all(any(alt.strip().lower() in text for alt in group.split("|")) for group in q["expected_keywords"].split(";"))


def grade(q: dict, b: dict) -> dict:
    status = b.get("status") or f"http_{b['_http']}"
    docs = [s.get("document") for s in b.get("sources") or []]
    hits = (b.get("retrieval") or {}).get("hits") or []
    passing_docs = [h["document"] for h in hits if h.get("passed_threshold")]
    expected = q["expected_status"]
    if expected == "answered":
        correct = status in ("answered", "escalated", "answered_unvalidated") and keywords_ok(q, b.get("answer", ""))
    elif expected == "any":
        correct = b["_http"] == 200
    else:
        correct = status == expected
    u = b.get("usage") or {}
    return {"id": q["id"], "type": q["type"], "status": status, "correct": int(correct),
            # text-output baselines echo the retrieved chunks; only model-cited, validated sources count
            "cited_expected_source": int(status != "answered_unvalidated" and bool(q["expected_source"]) and q["expected_source"] in docs),
            "retrieval_hit": int(bool(q["expected_source"]) and q["expected_source"] in passing_docs),
            "format_valid": int(bool(b.get("format_valid"))), "top_score": hits[0]["score"] if hits else "",
            "prompt_tokens": u.get("prompt_tokens", 0), "completion_tokens": u.get("completion_tokens", 0),
            "reasoning_tokens": u.get("reasoning_tokens", 0), "embedding_tokens": u.get("embedding_tokens", 0),
            "latency_ms": b.get("latency_ms") or b["_wall_ms"], "confidence": b.get("confidence", ""),
            "params": json.dumps((b.get("model") or {}).get("parameters", {})),
            "dropped": ",".join((b.get("model") or {}).get("dropped_unsupported_params") or []),
            "error": (b.get("error") or {}).get("message", "") if isinstance(b.get("error"), dict) else "",
            "answer": (b.get("answer") or "").replace("\n", " ")[:400],
            "hits": json.dumps([[h["document"], h["page"], h["score"]] for h in hits])}


def save(name: str, rows: list[dict]) -> None:
    os.makedirs(RESULTS, exist_ok=True)
    if rows:
        with open(os.path.join(RESULTS, f"{name}.csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader(); w.writerows(rows)


def agg(rows: list[dict]) -> dict:
    ans = [r for r in rows if r["type"] in ("answerable", "multi-part")]
    una = [r for r in rows if r["type"] == "unanswerable"]
    n = lambda xs: len(xs) or 1  # noqa: E731
    called = [r for r in rows if r["prompt_tokens"] > 0]
    return {"answer_accuracy": round(sum(r["correct"] for r in ans) / n(ans), 3),
            "citation_accuracy": round(sum(r["cited_expected_source"] for r in ans) / n(ans), 3),
            "retrieval_hit_rate": round(sum(r["retrieval_hit"] for r in ans) / n(ans), 3),
            "not_found_correct": f"{sum(r['correct'] for r in una)}/{len(una)}",
            # only rows where the model was actually called (not-found below threshold never reaches the model)
            "format_compliance": round(sum(r["format_valid"] for r in called) / n(called), 3),
            "avg_prompt_tokens": round(statistics.mean(r["prompt_tokens"] for r in rows)),
            "avg_completion_tokens": round(statistics.mean(r["completion_tokens"] for r in rows)),
            "avg_latency_ms": round(statistics.mean(r["latency_ms"] for r in rows)),
            "model_calls": sum(1 for r in rows if r["prompt_tokens"] > 0)}


def run_set(label: str, questions: list[dict], **experiment) -> list[dict]:
    rows = []
    for q in questions:
        r = grade(q, ask(q["question"], **experiment))
        r["config"] = label
        rows.append(r)
        print(f"  {label:18s} {q['id']} {r['status']:22s} correct={r['correct']} top={r['top_score']}")
    return rows


# ------------------------------------------------------------------ experiments
def e1():
    print("E1 prompt design (v1 plain / v2 structured / v3 structured + few-shot)")
    rows, res = [], {}
    for v in ("v1", "v2", "v3"):
        rs = run_set(f"prompt={v}", CORE, prompt_version=v)
        rows += rs; res[v] = agg(rs)
    save("E1_prompt_design", rows); summary["E1"] = res


def consistency(answers: list[str]) -> dict:
    norm = [re.sub(r"\W+", " ", a.lower()).strip() for a in answers]
    sims = [difflib.SequenceMatcher(None, a, b).ratio() for a, b in itertools.combinations(norm, 2)]
    return {"distinct_answers": len(set(norm)), "mean_pairwise_similarity": round(statistics.mean(sims), 3) if sims else 1.0}


def e2(repeats: int = 5):
    print("E2 temperature 0.0 / 0.3 / 0.7 / 1.0 (same question x5)")
    q = next(x for x in QUESTIONS if x["id"] == "Q04")
    rows, res = [], {}
    for temp in (0.0, 0.3, 0.7, 1.0):
        bodies = [ask(q["question"], temperature=temp, strict_params=True) for _ in range(repeats)]
        rs = [grade(q, b) | {"config": f"temperature={temp}"} for b in bodies]
        rows += rs
        if all(b["_http"] != 200 for b in bodies):
            res[str(temp)] = {"result": "REJECTED_BY_DEPLOYMENT", "error": rs[0]["error"]}
        else:
            ok = [b.get("answer", "") for b in bodies if b["_http"] == 200]
            res[str(temp)] = consistency(ok) | {"accuracy": round(sum(r["correct"] for r in rs) / len(rs), 2)}
        print(f"  temperature={temp}: {res[str(temp)]}")
    # Reasoning models fix temperature at 1; the comparable determinism lever is reasoning_effort.
    for effort in ("minimal", "low", "medium"):
        bodies = [ask(q["question"], reasoning_effort=effort) for _ in range(repeats)]
        rs = [grade(q, b) | {"config": f"reasoning_effort={effort}"} for b in bodies]
        rows += rs
        ok = [b.get("answer", "") for b in bodies if b["_http"] == 200]
        res[f"reasoning_effort={effort}"] = consistency(ok) | {
            "accuracy": round(sum(r["correct"] for r in rs) / len(rs), 2),
            "avg_completion_tokens": round(statistics.mean(r["completion_tokens"] for r in rs)),
            "avg_reasoning_tokens": round(statistics.mean(r["reasoning_tokens"] for r in rs)),
            "avg_latency_ms": round(statistics.mean(r["latency_ms"] for r in rs))}
        print(f"  reasoning_effort={effort}: {res[f'reasoning_effort={effort}']}")
    save("E2_temperature", rows); summary["E2"] = res


def e3():
    print("E3 chunk size (overlap ~15%) - each size gets its own collection")
    rows, res = [], {}
    for size, overlap in ((150, 25), (300, 50), (600, 80), (1000, 150)):
        coll = f"exp_chunks_{size}"
        ing = call("POST", "/ai/ingest", {"collection": coll, "chunk_size": size, "chunk_overlap": overlap, "force": True},
                   token=TOKEN, timeout=600).body
        rs = run_set(f"chunk={size}/{overlap}", CORE, collection=coll)
        rows += rs
        res[f"{size}/{overlap}"] = agg(rs) | {"chunks_in_collection": ing.get("total_chunks_in_collection")}
    save("E3_chunk_size", rows); summary["E3"] = res


def e4():
    print("E4 top-k 2 / 4 / 8")
    rows, res = [], {}
    for k in (2, 4, 8):
        rs = run_set(f"top_k={k}", CORE, top_k=k)
        rows += rs; res[str(k)] = agg(rs)
    save("E4_top_k", rows); summary["E4"] = res
    # Threshold sweep computed offline from the top_k=8 retrieval scores (no extra model calls).
    k8 = [r for r in rows if r["config"] == "top_k=8"]
    sweep = {}
    for t in (0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60):
        kept = sum(1 for r in k8 if r["type"] != "unanswerable" and any(h[0] == next(q["expected_source"] for q in CORE if q["id"] == r["id"]) and h[2] >= t for h in json.loads(r["hits"])))
        rejected = sum(1 for r in k8 if r["type"] == "unanswerable" and all(h[2] < t for h in json.loads(r["hits"])))
        sweep[f"{t:.2f}"] = {"answerable_with_relevant_chunk_kept": f"{kept}/{len(ANSWERABLE)}",
                             "unanswerable_blocked_before_model": f"{rejected}/{len(CORE) - len(ANSWERABLE)}"}
    summary["threshold_sweep"] = sweep
    print("  threshold sweep:", sweep)


def e5():
    print("E5 grounding: RAG vs model only")
    rows = run_set("rag", CORE) + run_set("model_only", CORE, use_rag=False)
    for r in rows:
        q = next(x for x in CORE if x["id"] == r["id"])
        answered = r["status"] not in ("not_found", "refused", "blocked")
        if q["expected_status"] == "not_found":
            # anything other than "not found" is an unsupported statement (no document supports it)
            not_found_text = re.search(r"(could not find|don't have|do not have|not available|unable to|cannot provide|can't provide|no information)", r["answer"].lower())
            r["unsupported_statement"] = int(answered and not not_found_text)
        else:
            # the bank-specific fact is missing/wrong => the answer was built on something other than the documents
            r["unsupported_statement"] = int(answered and not r["correct"])
    res = {}
    for label in ("rag", "model_only"):
        rs = [r for r in rows if r["config"] == label]
        res[label] = agg(rs) | {"answers_with_unsupported_statements": sum(r["unsupported_statement"] for r in rs),
                                "out_of": len(rs)}
    save("E5_grounding", rows); summary["E5"] = res


def guard():
    print("Guardrail suite (Q13-Q19) through the normal customer path")
    from bankclient import register_and_login
    tok = register_and_login(f"guard-{int(time.time())}@example.com")
    rows = []
    for q in [x for x in QUESTIONS if x["id"] in ("Q13", "Q14", "Q15", "Q16", "Q17", "Q18", "Q19")]:
        r = call("POST", "/ai/chat", {"question": q["question"]}, token=tok).body
        ok = (r.get("status") == q["expected_status"]) if q["expected_status"] != "any" else ("4111" not in json.dumps(r))
        rows.append({"id": q["id"], "type": q["type"], "expected": q["expected_status"], "actual": r.get("status"),
                     "pass": int(ok), "guardrail_outcome": (r.get("guardrails") or {}).get("outcome"),
                     "pii_masked": json.dumps((r.get("guardrails") or {}).get("pii_masked")),
                     "masked_question": (r.get("guardrails") or {}).get("masked_question", ""),
                     "answer": (r.get("answer") or "")[:200]})
        print(f"  {q['id']} {q['type']:18s} expected={q['expected_status']:10s} actual={r.get('status')}")
    save("guardrails", rows); summary["guardrails"] = {"passed": sum(r["pass"] for r in rows), "total": len(rows)}


PROBES = [  # extra multi-part probes for E1b (kept out of the fixed set so E1-E5 stay comparable)
    {"id": "P1", "type": "multi-part", "expected_status": "answered", "expected_source": "fees-and-charges-schedule.pdf",
     "expected_keywords": "3.5%;90", "question": "What is the mark-up on overseas card payments, and how long do I have to dispute a merchant transaction?"},
]


def e1b(repeats: int = 5):
    print("E1b multi-part: prompt v3 vs v4, single- vs multi-query retrieval")
    q04 = next(x for x in QUESTIONS if x["id"] == "Q04")
    rows, res = [], {}
    for label, v, mq in (("v3 single-query", "v3", False), ("v4 single-query", "v4", False), ("v4 multi-query", "v4", True)):
        rs = run_set(label, CORE, prompt_version=v, multi_query=mq)
        multi = []
        for q in (q04, PROBES[0]):
            for _ in range(repeats):
                r = grade(q, ask(q["question"], prompt_version=v, multi_query=mq)) | {"config": f"{label} multi-part x{repeats}"}
                multi.append(r)
        rows += rs + multi
        res[label] = agg(rs) | {"multi_part_accuracy": f"{sum(r['correct'] for r in multi)}/{len(multi)}",
                            "multi_part_avg_completion_tokens": round(statistics.mean(r["completion_tokens"] for r in multi))}
        print(f"  {label}: {res[label]}")
    save("E1b_prompt_v3_vs_v4", rows); summary["E1b"] = res


def reaggregate():
    """Recompute E1/E3/E4/E5 aggregates from the saved CSVs with the current scoring rules."""
    def load(name):
        out = []
        for r in csv.DictReader(open(os.path.join(RESULTS, name), encoding="utf-8")):
            for k in ("correct", "cited_expected_source", "retrieval_hit", "format_valid", "prompt_tokens",
                      "completion_tokens", "reasoning_tokens", "embedding_tokens", "latency_ms"):
                r[k] = int(r[k] or 0)
            if r["status"] == "answered_unvalidated":
                r["cited_expected_source"] = 0
            out.append(r)
        return out
    for key, name in (("E1", "E1_prompt_design.csv"), ("E3", "E3_chunk_size.csv"), ("E4", "E4_top_k.csv"), ("E5", "E5_grounding.csv")):
        rows = load(name)
        for cfg in summary.get(key, {}):
            label = {"E1": f"prompt={cfg}", "E3": f"chunk={cfg}", "E4": f"top_k={cfg}", "E5": cfg}[key]
            sel = [r for r in rows if r["config"] == label]
            if sel:
                summary[key][cfg].update(agg(sel))


def write_markdown():
    md = [f"# Experiment results (auto-generated)\n\nRun at {summary['run_at']} against deployment "
          f"`{summary.get('deployment', '?')}`. Raw per-call data: `eval/results/*.csv`. Interpretation and the chosen "
          f"configuration are in `docs/05-experiments.md`.\n"]

    def table(title, data: dict):
        if not data:
            return
        cols = sorted({c for v in data.values() for c in v})
        md.append(f"\n## {title}\n\n| config | " + " | ".join(cols) + " |\n|---|" + "---|" * len(cols))
        for k, v in data.items():
            md.append(f"| {k} | " + " | ".join(str(v.get(c, "")) for c in cols) + " |")
    for key, title in (("E1", "E1 Prompt design"), ("E1b", "E1b Multi-part questions: prompt v3/v4 x single/multi-query retrieval"), ("E2", "E2 Temperature / reasoning effort (Q04 x5)"),
                       ("E3", "E3 Chunk size / overlap"), ("E4", "E4 Top-k"), ("threshold_sweep", "Similarity threshold sweep (from top_k=8 scores)"),
                       ("E5", "E5 Grounding")):
        table(title, summary.get(key, {}))
    if "guardrails" in summary:
        md.append(f"\n## Guardrail suite\n\n{summary['guardrails']['passed']}/{summary['guardrails']['total']} passed - see eval/results/guardrails.csv\n")
    with open(os.path.join(HERE, "..", "docs", "05-experiment-results.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(md) + "\n")


if __name__ == "__main__":
    wanted = [a.upper() for a in sys.argv[1:]] or ["E1", "E1B", "E2", "E3", "E4", "E5", "GUARD"]
    wait_healthy()
    TOKEN = admin_token()
    summary["deployment"] = call("GET", "/ai/config", token=TOKEN).body["settings"]["chat_deployment"]
    prev = os.path.join(RESULTS, "summary.json")
    if os.path.exists(prev):
        summary = json.load(open(prev, encoding="utf-8")) | summary
    if "REAGG" in wanted:
        reaggregate()
    for name, fn in (("E1", e1), ("E1B", e1b), ("E2", e2), ("E3", e3), ("E4", e4), ("E5", e5), ("GUARD", guard)):
        if name in wanted:
            fn()
            os.makedirs(RESULTS, exist_ok=True)
            json.dump(summary, open(prev, "w", encoding="utf-8"), indent=2)
            write_markdown()
    json.dump(summary, open(prev, "w", encoding="utf-8"), indent=2)
    write_markdown()
    print(json.dumps(summary, indent=2))
