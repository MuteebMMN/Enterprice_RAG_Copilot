"""RAGAS scorecard over a saved run.

    python -m evals.eval_ragas                 # newest evals/outputs/run_*.jsonl
    python -m evals.eval_ragas --limit 3       # smoke test
    python -m evals.eval_ragas --run evals/outputs/run_X.jsonl

Scored rows: answerable questions (single/multi) that the app answered from the private KB. Other rows are listed
as skipped with the reason. Judge calls are throttled to the Groq token budget and cached on disk, so an
interrupted or repeated run resumes instead of paying again.

  faithfulness      claims in the answer that are supported by the retrieved chunks
  answer_relevancy  does the answer address the question (embedding similarity of regenerated questions)
  context_precision are the relevant chunks ranked first (judge compares chunks with the reference answer)
  context_recall    does the retrieved context contain what the reference answer says
  factual_correctness  claims in the answer vs claims in the reference answer (F1)
"""
import argparse
import json
from datetime import datetime
from pathlib import Path

import evals._compat  # noqa: F401
import pandas as pd

from evals.common import REPORTS, latest_run, read_jsonl
from evals.judge import ragas_judge


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()

    run = Path(args.run) if args.run else latest_run()
    rows = read_jsonl(run)
    keep, skipped = [], []
    for r in rows:
        if r["category"] not in ("single", "multi"):
            skipped.append((r["id"], f"category={r['category']}"))
        elif r["source_used"] != "private_kb" or not r["contexts"]:
            skipped.append((r["id"], f"not answered from KB (source_used={r['source_used']}, error={r['error']})"))
        else:
            keep.append(r)
    if args.limit:
        keep = keep[: args.limit]
    print(f"run: {run.name} | scoring {len(keep)} rows, skipping {len(skipped)}")
    for i, why in skipped:
        print("  skipped", i, "-", why)

    from ragas import EvaluationDataset, evaluate
    from ragas.metrics import (FactualCorrectness, Faithfulness, LLMContextPrecisionWithReference,
                               LLMContextRecall, ResponseRelevancy)
    from ragas.run_config import RunConfig

    llm, emb = ragas_judge()
    ds = EvaluationDataset.from_list([
        {"user_input": r["question"], "response": r["answer"],
         "retrieved_contexts": [c["text"] for c in r["contexts"]], "reference": r["reference_answer"]}
        for r in keep])
    result = evaluate(
        ds,
        metrics=[Faithfulness(), ResponseRelevancy(strictness=1), LLMContextPrecisionWithReference(),
                 LLMContextRecall(), FactualCorrectness()],
        llm=llm, embeddings=emb,
        run_config=RunConfig(max_workers=1, timeout=300, max_retries=3),
        raise_exceptions=False, show_progress=True,
    )
    df = result.to_pandas()
    df.insert(0, "id", [r["id"] for r in keep])
    metric_cols = [c for c in df.columns if c not in ("id", "user_input", "response", "retrieved_contexts", "reference")]
    summary = {c: round(float(df[c].mean()), 3) for c in metric_cols}
    print("\nMEAN SCORES (0-1, higher is better)")
    print(json.dumps(summary, indent=2))
    print("\nLOWEST-SCORING ROWS PER METRIC")
    for c in metric_cols:
        worst = df.nsmallest(2, c)[["id", c]]
        print(" ", c, "->", ", ".join(f"{i} ({v:.2f})" for i, v in zip(worst["id"], worst[c])))

    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    df.drop(columns=["retrieved_contexts"]).to_csv(REPORTS / f"ragas_{stamp}.csv", index=False)
    (REPORTS / f"ragas_{stamp}.json").write_text(json.dumps({"run": run.name, "n": len(keep), "mean": summary}, indent=2),
                                                encoding="utf-8")


if __name__ == "__main__":
    main()
