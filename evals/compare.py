"""Side-by-side summary of two collected runs (before vs after a change).

    python -m evals.compare evals/outputs/run_20261025_134420.jsonl evals/outputs/run_after_fixes.jsonl
"""
import re
import statistics as st
import sys
from collections import Counter
from pathlib import Path

from evals.common import read_jsonl

BLOCKED = "blocked"


def summarize(rows: list[dict]) -> dict:
    answerable = [r for r in rows if r["category"] in ("single", "multi")]
    unanswerable = [r for r in rows if r["category"] == "unanswerable"]
    lat = sorted(r["latency_s"] for r in rows if r["source_used"] != "error")
    kb_answers = [r for r in answerable if r["source_used"] == "private_kb"]
    cited_ok = [r for r in kb_answers if {c["title"] for c in r["citations"]} & set(r["reference_sources"])]
    openers = [r for r in kb_answers if re.match(r"\W*(\*\*)?(answer|based on)", r["answer"], re.I)]
    return {
        "rows": len(rows),
        "answerable answered from KB": f"{len(kb_answers)}/{len(answerable)}",
        "answerable with right citation": f"{len(cited_ok)}/{len(answerable)}",
        "false blocks (answerable refused)": sum(1 for r in answerable if r["source_used"] == BLOCKED),
        "unanswerable escalated (not private_kb)": f"{sum(1 for r in unanswerable if r['source_used'] != 'private_kb')}/{len(unanswerable)}",
        "unanswerable sources": dict(Counter(r["source_used"] for r in unanswerable)),
        "KB answers opening with 'Based on…/Answer…'": f"{len(openers)}/{len(kb_answers)}",
        "avg KB answer length (words)": round(st.mean(len(r["answer"].split()) for r in kb_answers), 1) if kb_answers else 0,
        "latency p50 (s)": round(st.median(lat), 2),
        "latency p95 (s)": round(lat[max(int(len(lat) * 0.95) - 1, 0)], 2),
        "errors": sum(1 for r in rows if r["error"]),
    }


def main(before: str, after: str):
    b, a = summarize(read_jsonl(Path(before))), summarize(read_jsonl(Path(after)))
    w = max(len(k) for k in b)
    print(f"{'metric'.ljust(w)} | {'before':<28} | after")
    print("-" * (w + 50))
    for k in b:
        print(f"{k.ljust(w)} | {str(b[k]):<28} | {a[k]}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
