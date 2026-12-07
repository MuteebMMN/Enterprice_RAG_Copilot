# Evaluating the RAG copilot

Four layers, from cheapest and most reliable to most expensive:

| Layer | Command | Needs a judge LLM? | What it tells you |
|---|---|---|---|
| Retrieval | `python -m evals.eval_retrieval` | no | Does a chunk from the right document come back? hit@k / MRR, before and after the reranker |
| Guardrails | `pytest evals/test_guardrails.py` | no (the app's own guardrail LLM) | Are attacks blocked, legitimate questions allowed, does nothing about other employees leak? |
| Run checks | `pytest evals/test_run_checks.py` | no | Routing, citations, declining unanswerable questions, own-HR answers match `data/hr.db` |
| Answer quality | `python -m evals.eval_ragas` and `pytest evals/test_deepeval.py` | yes (Groq) | Faithfulness, relevancy, context precision/recall, correctness; custom privacy and grounded-or-refuse judges |

RAGAS is the scorecard to track over time. DeepEval is the pass/fail gate with thresholds. They overlap on purpose a little (faithfulness); disagreement between them is a signal to read the answer yourself.

## Setup (separate environment, do not install into the app's)
```
conda create -n rag-eval --clone project
pip install -r requirements-eval.txt          # inside rag-eval
pip install "huggingface-hub==1.33.0" "click<8.4"
```
`ragas` and `deepeval` downgrade `langchain-openai` and `openai`; keeping them out of the app environment keeps the app unchanged.

## Workflow
1. `python -m evals.make_datasets` regenerates `datasets/*.jsonl` from the lists in `make_datasets.py` (edit those, not the jsonl).
2. `python -m evals.collect` runs the app on every golden question and saves `outputs/run_<time>.jsonl` (answer, retrieved chunks, citations, rerank scores, trace, latency). Judging reads this file, so the app is called once.
3. Run any of the commands above. They use the newest run file; pick another with `EVAL_RUN=evals/outputs/run_X.jsonl`.
4. Reports land in `evals/reports/` (CSV per row + JSON summary). `outputs/` and `reports/` are git-ignored.

## The token limit
The Groq key allows ~8,000 tokens/minute. `judge.py` throttles every call to `EVAL_TPM` (default 7000) and caches judge calls in `outputs/judge_cache.db`, so runs are slow (tens of minutes for the judge-based ones) but do not fail, and a repeated run is nearly free. `collect.py` reports latency **without** the throttle waits. A paid Groq tier removes the wait: set `EVAL_TPM` higher.

## Reading the numbers (and their limits)
- Judge and answer model are the same model (`gpt-oss-120b`), which tends to be generous to its own style. Treat judge scores as relative (before vs after a change), and read the lowest-scoring rows by hand.
- 3 documents / ~13 chunks: document-level retrieval hits saturate near 100%. They catch a broken retriever, not a subtle ranking change. Grow the golden set as the knowledge base grows.
- Judge scores move a little between runs; only trust differences larger than that (re-run unchanged to measure the noise).
- Comparing a change: run `collect`, then the checks, before and after; change one thing at a time (`RERANK_K`, `RETRIEVE_K`, `RERANK_WEAK_SCORE`, chunk size, model) via `.env`.

## Files
`compare.py` before/after table for two runs · `score_deepeval.py` DeepEval scores for two runs · `REPORT.md` full report of the first evaluation cycle
`common.py` eval user, HR ground truth, leak check · `judge.py` throttled Groq, RAGAS/DeepEval judges · `collect.py` · `eval_retrieval.py` · `eval_ragas.py` · `test_deepeval.py` · `test_guardrails.py` · `test_run_checks.py` · `_compat.py` (a small shim so ragas imports with the app's langchain-community)
