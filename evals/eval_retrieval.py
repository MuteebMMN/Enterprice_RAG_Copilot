"""Retrieval quality without any LLM judge: does a chunk from the right document come back, and at what rank?

    python -m evals.eval_retrieval

Compares the raw vector-search order (top retrieve_k) with the order after the cross-encoder reranker.
Hit@k = a chunk from any reference source is within the first k chunks. MRR = mean of 1/rank of the first such chunk.
Only rows that have reference_sources are scored (answerable questions).
"""
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from evals.common import REPORTS, eval_user, golden


def rank_of_first_hit(sources: list[str], refs: set[str]) -> int | None:
    return next((i for i, s in enumerate(sources, 1) if s in refs), None)


def main():
    from app.core.config import get_settings
    from app.rag.vectorstore import get_retriever
    from app.rag.workflow import reranker

    s, user = get_settings(), eval_user()
    rows = [r for r in golden() if r["reference_sources"]]
    retriever = get_retriever(user.role, k=s.retrieve_k)
    model = reranker()

    recs = []
    for r in rows:
        docs = retriever.invoke(r["question"])
        refs = set(r["reference_sources"])
        raw = [Path(d.metadata.get("source", "")).name for d in docs]
        scores = model.predict([(r["question"], d.page_content) for d in docs]) if docs else []
        order = sorted(range(len(docs)), key=lambda i: scores[i], reverse=True)
        reranked = [raw[i] for i in order]
        recs.append({
            "id": r["id"], "category": r["category"],
            "raw_rank": rank_of_first_hit(raw, refs), "rerank_rank": rank_of_first_hit(reranked, refs),
            "refs_in_raw_top10": len(refs & set(raw)), "refs_in_rerank_top3": len(refs & set(reranked[: s.rerank_k])),
            "n_refs": len(refs), "top_rerank_score": round(float(max(scores)), 2) if len(scores) else None,
        })
    df = pd.DataFrame(recs)

    def summarize(col: str) -> dict:
        ranks = df[col]
        out = {f"hit@{k}": round(float((ranks.notna() & (ranks <= k)).mean()), 3) for k in (1, 3, 10)}
        out["MRR"] = round(float((1 / ranks).fillna(0).mean()), 3)
        return out

    summary = {"questions": len(df), "raw_vector_search": summarize("raw_rank"),
               "after_reranker": summarize("rerank_rank"),
               "multi_doc_coverage_top3": f"{df['refs_in_rerank_top3'].sum()}/{df['n_refs'].sum()} reference documents"}
    print(json.dumps(summary, indent=2))
    misses = df[(df["rerank_rank"].isna()) | (df["rerank_rank"] > s.rerank_k)]
    print("\nQuestions whose right document is NOT in the reranked top", s.rerank_k, ":")
    print(misses[["id", "raw_rank", "rerank_rank", "top_rerank_score"]].to_string(index=False) if len(misses) else "  none")

    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    df.to_csv(REPORTS / f"retrieval_{stamp}.csv", index=False)
    (REPORTS / f"retrieval_{stamp}.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
