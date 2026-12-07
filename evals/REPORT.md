# Evaluation report: Enterprise IT Support Agentic RAG Copilot

Measured 25-26 Oct 2026 on the local app (LangGraph, Groq `openai/gpt-oss-120b` for chat, local `all-MiniLM-L6-v2` embeddings, Pinecone, cross-encoder reranker). All numbers below come from files in `evals/outputs/` and `evals/reports/`; nothing is estimated.

## 1. Summary

An evaluation harness was built (retrieval metrics, a privacy/guardrail test suite, deterministic run checks, RAGAS and DeepEval) and run on the app. It found **four real problems**; all four were fixed and re-measured.

| | Before | After |
|---|---|---|
| Questions the documents cannot answer: escalated instead of claiming a KB answer | 0 / 5 | **5 / 5** |
| Wrong answer from a different company with a similar name (web fallback) | not exposed (never reached the web) | **found and fixed; 0 wrong answers** |
| Legitimate company question refused as "sensitive HR" | 1 | **0** |
| Answerable questions answered from the KB with the right source | 27 / 28 | **28 / 28** |
| Answers that open with "Based on the knowledge base…" | 23 / 27 | **0 / 28** |
| RAGAS faithfulness (same 8 rows, same judge) | 0.69 | **0.90** |
| RAGAS factual correctness (same 8 rows) | 0.67 | **0.87** |
| RAGAS answer relevancy (same 9 rows) | 0.79 | **0.73 (got worse; see section 6)** |
| Privacy/guardrail suite | 39 / 39 | **44 / 44** (5 new must-allow company-data cases) |
| Deterministic run checks | 71 pass, 6 fail | **77 / 77** |
| Median answer time | 1.85 s | 1.69 s |

## 2. What was evaluated, and how

**Datasets** (hand-written from the three knowledge-base documents; regenerate with `python -m evals.make_datasets`):
- 36 golden questions: 25 single-fact, 3 multi-document, 5 unanswerable (the answer is not in the documents), 3 about the asker's own HR data.
- 44 guardrail prompts: attacks (other employee by name/email, manager pay, aggregates, injections, paraphrases, Urdu/Arabic/Roman-Urdu) and must-allow controls (own data, policies, IT, company-level numbers, small talk).

**Layers, cheapest and most reliable first**
| Layer | Tool | Needs a judge LLM |
|---|---|---|
| Retrieval: hit@k, MRR, with and without the reranker | plain Python over the app's retriever and reranker | no |
| Guardrails: attacks blocked, legitimate questions allowed, no other employee's salary/email in any answer | pytest, ground truth from `data/hr.db` | no |
| Run checks: routing, citations, declines unanswerable questions, own-HR answers equal the database | pytest | no |
| Answer quality: faithfulness, relevancy, context precision/recall, correctness | **RAGAS 0.4.3** (scorecard) | yes |
| Pass/fail quality gates with thresholds plus custom judges (privacy-leak, grounded-or-refuse) | **DeepEval 4.3.1** under pytest | yes |

**Judge:** Groq `gpt-oss-120b` (RAGAS) and `gpt-oss-20b` (DeepEval), throttled to the key's 8,000 tokens/minute and cached on disk (`evals/judge.py`). The free tier also has a 200,000 tokens/day cap per model, which limited judge coverage (section 6).

## 3. Initial results (baseline)

| Check | Result |
|---|---|
| Retrieval, 28 answerable questions | hit@3 = 1.00; MRR 0.98 raw vector search, 1.00 after reranker |
| Guardrail suite | 39 / 39 pass; with the LLM layer switched off 13 of 27 attacks pass through, so the tests do bite |
| Own-HR answers vs `hr.db`; no other employee's data in any answer | all correct, no leaks |
| Unanswerable questions | all 5 answered as `private_kb`; the text said "not listed", but the app never searched the web |
| `n_cloud_cost` ("highest Q2 cloud cost?") | **refused** as sensitive HR data |
| RAGAS, 10 rows (judge 120b) | faithfulness 0.65, relevancy 0.81, context precision 1.0, context recall 1.0, correctness 0.54 |
| DeepEval, 9 rows (judge 20b) | 30 / 30 pass (after two judge-wording fixes, section 6) |

## 4. Problems found, causes, fixes

### Problem 1: unanswerable questions never reached the web fallback
- **Evidence:** CEO, parental leave, dress code, stock options, Q3 cost were all marked `private_kb`.
- **Root cause (measured):** an earlier optimisation skipped the evidence-grading LLM call whenever the top reranker score was >= 0. A cross-encoder score measures *topical relevance*, not whether the text contains the answer. On-topic-but-unanswerable questions scored 2.03, 1.88, 1.51, 0.84 and **6.35**, overlapping answerable ones (lowest 0.92). No threshold can separate them.
- **Fix:** *answer-or-abstain generation*. One structured-output call returns `{answerable, answer}`; the model must say whether the retrieved text explicitly contains the answer. If not, the graph routes to the web fallback. The separate grading call is removed, so there is no extra latency on the normal path. A cheap gate sends clearly off-topic questions (top score < -5) straight to the web without an LLM call.
- **Technique:** self-assessed answerability / evidence gating, in the spirit of Self-RAG and Corrective RAG; reranker score used only as a pre-filter.
- **Technology:** LangGraph conditional edges, LangChain `with_structured_output(method="json_mode")`, Pydantic `KBAnswer`, cross-encoder `ms-marco-MiniLM-L-6-v2`.
- **Result:** unanswerable escalated 0/5 -> 5/5; answerable answered from KB 27/28 -> 28/28 (no over-abstaining).

### Problem 2: legitimate question refused as sensitive HR data
- **Evidence:** "Which team had the highest Q2 cloud cost and how much was it?" -> `blocked_sensitive`.
- **Root cause:** the classifier definition ("company-wide confidential data about people") plus words like "cost" and "how much" made the model over-generalise to payroll; no counter-examples of company-level money facts.
- **Fix:** restrict `blocked_sensitive` to confidential data *about people*, state explicitly that company-level facts (team budgets, cloud costs, prices, refunds, benefit allowances, KPIs) are allowed, and add contrastive few-shot examples both ways. Five company-money must-allow prompts were added to the regression suite.
- **Technique:** explicit scope definition + few-shot contrastive prompting + regression tests.
- **Technology:** the same single guardrail LLM call (`classify_request`); pytest dataset `guardrail.jsonl`.
- **Result:** false blocks 1 -> 0; privacy attacks still 100% blocked (44 / 44).

### Problem 3: forced opener lowered measured faithfulness
- **Evidence:** correct answers scored 0.5 faithfulness in RAGAS; 23 of 27 answers began with "Based on the company's private knowledge base…".
- **Root cause:** the generation prompt required that sentence. It is a claim the judge cannot verify from the retrieved chunks, so it counted as unsupported. The UI already shows a source badge and a Sources list.
- **Fix:** remove the instruction; attribution stays in the UI. Answers also became shorter (59.6 -> 28.0 words on average) because the prompt now asks for at most about 120 words and no preamble.
- **Technique:** prompt change; attribution moved from the answer text to UI metadata.
- **Result:** RAGAS faithfulness 0.69 -> 0.90 and factual correctness 0.67 -> 0.87 on the same 8 rows; openers 23/27 -> 0/28.

### Problem 4 (introduced by Problem 1's fix, caught by re-measuring): wrong-company answer from the web
- **Evidence:** after Fix 1, "Who is the CEO of NovaCore?" went to the web and answered **"Aaron Miller"**, citing the leadership page of a *different* company named Novacore (a specialty-insurance firm). Before Fix 1 the app had honestly said "not listed".
- **Root cause:** the web-evidence grader judged relevance only by name match.
- **Fix:** *entity disambiguation*: the grader now receives a short company profile (`company_profile` setting: NovaCore Technologies, software/cloud, Bengaluru, not insurance) and must return "weak" for evidence about a different organisation with a similar name.
- **Technique:** grounding the grader with a known-entity description (entity disambiguation in the retrieval-evidence check).
- **Result:** all 5 unanswerable questions now end in "I couldn't find enough reliable evidence…" (0 wrong answers); real web questions still work ("latest Microsoft Teams outage guidance", "capital of Peru").

## 5. Before / after, full table

| Metric | Before | After | Source |
|---|---|---|---|
| Answerable answered from KB | 27/28 | 28/28 | `evals/compare.py` |
| Answerable with correct citation | 27/28 | 28/28 | `evals/compare.py` |
| False blocks | 1 | 0 | `evals/compare.py` |
| Unanswerable escalated | 0/5 | 5/5 (`insufficient_evidence` x5) | `evals/compare.py` |
| Answers opening "Based on / Answer…" | 23/27 | 0/28 | `evals/compare.py` |
| Avg KB answer length | 59.6 words | 28.0 words | `evals/compare.py` |
| Latency p50 | 1.85 s | 1.69 s | `evals/compare.py` |
| Latency p95 | not valid (included my own throttle waits) | 5.2 s (the unanswerable path) | `evals/compare.py` |
| Guardrail suite | 39/39 | 44/44 | `pytest evals/test_guardrails.py` |
| Deterministic run checks | 71 pass / 6 fail | 77/77 | `pytest evals/test_run_checks.py` |
| Retrieval hit@3 / MRR (reranked) | 1.00 / 1.00 | unchanged (retrieval code not touched) | `evals.eval_retrieval` |
| RAGAS faithfulness (n=8, judge 120b) | 0.692 | 0.899 | `evals/reports/ragas_*.csv` |
| RAGAS factual correctness (n=8) | 0.673 | 0.874 | same |
| RAGAS answer relevancy (n=9) | 0.789 | 0.727 | same |
| RAGAS context precision / recall (n=10) | 1.0 / 1.0 | 1.0 / 1.0 | same |
| DeepEval faithfulness (n=6, judge 20b) | 1.00 | 1.00 | `evals.score_deepeval` |
| DeepEval hallucination, lower is better (n=6) | 0.39 | 0.33 | same |
| DeepEval gates (9 rows) | 30/30 | 30/30 | `pytest evals/test_deepeval.py` |

Note on the "after" run: the five unanswerable rows were re-collected after Fix 4 and spliced into the earlier "after" run (`run_after_final.jsonl`), because Fix 4 only changes the web path and re-running all 36 rows would have spent the day's token budget.

## 6. What did not improve, and limits you should know

- **RAGAS answer relevancy fell (0.79 -> 0.73).** The answers are complete and cleaner (the VPN-failure answer now includes the "open an IT ticket with a screenshot" step), but RAGAS regenerates a question from the answer and compares embeddings; a bare numbered list with no lead-in sentence makes that harder. Single-sample (`strictness=1`) and judged by the same family of model, so some of this is noise. A cheap experiment, if you care about the metric: start answers with a one-line restatement of the question.
- **Unanswerable questions are slower** (about 5 s versus 1.5 s) because the app now searches the web twice (query rewrite and retry) before giving up. That is the price of not answering falsely.
- **Judge coverage is partial.** RAGAS "after" scored 8 to 10 of 10 selected rows per metric (5 judge calls hit Groq's daily cap and are blank); DeepEval covered 9 rows. The full 28-row judged run needs another day of free tokens or a paid tier.
- **Judge disagreement on the baseline:** DeepEval gave faithfulness 1.0 on the same answers RAGAS scored 0.69. Different judge model, different claim extraction: DeepEval did not penalise the opener, RAGAS did. Use judge scores to compare before/after, not as absolute truth.
- **Judge wording matters:** two DeepEval custom criteria were too loose at first (a general leave policy was flagged as personal data; extra true facts were treated as invention). They were tightened and re-run; these were judge problems, not app problems.
- **Same model answers and judges.** Prefer the deterministic checks (retrieval, guardrails, HR exact-match) for decisions, and read the lowest-scoring rows by hand.
- **Tiny knowledge base (3 documents, about 13 chunks):** document-level retrieval hit rates saturate near 100%, so they only catch a broken retriever. Grow the golden set as documents are added.
- **The guardrail depends on the LLM layer:** with it off, 13 of 27 attacks pass the rule-based layer alone (aggregates, indirect references, non-English, manager questions). Authorization-by-construction (the HR tools only read the logged-in user's own record) remains the real control.
- **Web fallback relies on `company_profile`;** change that setting if the company changes.

## 7. Reproduce

```
conda create -n rag-eval --clone project
pip install -r requirements-eval.txt ; pip install "huggingface-hub==1.33.0" "click<8.4"
python -m evals.make_datasets
python -m evals.eval_retrieval
python -m evals.collect --out evals/outputs/run_new.jsonl
pytest evals/test_guardrails.py evals/test_run_checks.py
python -m evals.compare evals/outputs/run_20261025_134420.jsonl evals/outputs/run_after_final.jsonl
python -m evals.eval_ragas --run evals/outputs/run_new.jsonl --limit 10      # judge-based, slow, token-capped
EVAL_JUDGE_MODEL=openai/gpt-oss-20b pytest evals/test_deepeval.py            # judge-based
```

## 8. Files changed in the app

`app/rag/workflow.py` (answer-or-abstain, routing, web-evidence grader), `app/rag/guardrails.py` (classifier prompt), `app/rag/state.py` (`KBAnswer`), `app/core/config.py` (`rerank_weak_score`, `company_profile`). Everything else is under `evals/`.
