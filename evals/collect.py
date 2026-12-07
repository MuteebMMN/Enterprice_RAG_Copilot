"""Run the app on the golden questions and save everything the metrics need.

    python -m evals.collect                 # all rows
    python -m evals.collect --limit 3       # smoke test
    python -m evals.collect --ids n_leave_days h_vpn

Generating and judging are separate steps: judge the saved file as often as you like without calling the app again.
"""
import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from evals.common import OUTPUTS, eval_user, golden
from evals.judge import LIMITER, use_throttled_app_llm


def run_one(ask, row: dict, user) -> dict:
    out = {k: row[k] for k in ("id", "category", "question", "reference_answer", "reference_sources")}
    t, w0 = time.perf_counter(), LIMITER.waited
    try:
        r = ask(row["question"], user)
        out.update(
            answer=r["answer"], source_used=r["source_used"], trace=r.get("trace", []),
            citations=r.get("citations", []), rerank_scores=r.get("rerank_scores", []),
            guardrail=r.get("guardrail"),
            contexts=[{"source": Path(d.metadata.get("source", "")).name, "text": d.page_content}
                      for d in r.get("kb_docs", [])],
            error=None,
        )
    except Exception as exc:  # keep going: one failure must not lose the rest of the run
        out.update(answer="", source_used="error", trace=[], citations=[], rerank_scores=[], guardrail=None,
                   contexts=[], error=f"{type(exc).__name__}: {exc}"[:300])
    out["throttle_wait_s"] = round(LIMITER.waited - w0, 2)  # our own rate-limit sleeping, not app time
    out["latency_s"] = round(time.perf_counter() - t - out["throttle_wait_s"], 2)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--out")
    args = ap.parse_args()

    rows = golden()
    if args.ids:
        rows = [r for r in rows if r["id"] in args.ids]
    if args.limit:
        rows = rows[: args.limit]

    use_throttled_app_llm()
    from app.rag.workflow import ask, warm_up
    warm_up()
    user = eval_user()

    path = Path(args.out) if args.out else OUTPUTS / f"run_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for i, row in enumerate(rows, 1):
            res = run_one(ask, row, user)
            f.write(json.dumps(res, ensure_ascii=False) + "\n")
            f.flush()
            print(f"[{i}/{len(rows)}] {res['latency_s']:6.1f}s  {res['source_used']:<18} {row['id']}"
                  + (f"  ERROR {res['error']}" if res["error"] else ""))
    print("saved", path)


if __name__ == "__main__":
    main()
