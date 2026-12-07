"""Groq models for the evaluation: a throttled client and the judge wrappers for RAGAS and DeepEval.

Groq's free tier allows ~8,000 tokens per minute on this key, and a judge metric makes many calls. ThrottledGroq
waits before a call that would exceed the budget, so runs are slow but never fail with 429. Judge calls are cached
on disk (SQLite), so re-running an evaluation, or resuming one that was interrupted, costs nothing.
"""
import evals._compat  # noqa: F401  (must come before ragas)
from evals.common import OUTPUTS  # also disables LangSmith tracing for evals

import os
import threading
import time
from collections import deque

from langchain_core.globals import set_llm_cache
from langchain_groq import ChatGroq

from app.core.config import get_settings

TPM_BUDGET = int(os.getenv("EVAL_TPM", "7000"))  # key limit is 8000; keep a margin


class _Limiter:
    def __init__(self, budget: int):
        self.budget, self.events, self.lock = budget, deque(), threading.Lock()
        self.waited = 0.0  # total seconds spent sleeping, so latency can exclude it

    def acquire(self, tokens: int) -> list:
        """Block until `tokens` fit into the last 60 seconds, then reserve them. Returns the reservation."""
        tokens = min(tokens, self.budget)
        while True:
            with self.lock:
                now = time.monotonic()
                while self.events and now - self.events[0][0] > 60:
                    self.events.popleft()
                if sum(t for _, t in self.events) + tokens <= self.budget:
                    entry = [now, tokens]
                    self.events.append(entry)
                    return entry
                wait = 60 - (now - self.events[0][0]) + 0.1
            time.sleep(max(wait, 0.5))
            self.waited += max(wait, 0.5)


LIMITER = _Limiter(TPM_BUDGET)


def _estimate(messages) -> int:
    chars = sum(len(str(getattr(m, "content", m))) for m in messages)
    return int(chars / 3.5) + 500  # prompt + room for reasoning/output tokens


class ThrottledGroq(ChatGroq):
    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        entry = LIMITER.acquire(_estimate(messages))
        result = super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
        used = (result.llm_output or {}).get("token_usage", {}).get("total_tokens")
        if used:
            entry[1] = used
        return result

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        # shortcut: blocking wait inside async code; fine because evals run with max_workers=1
        entry = LIMITER.acquire(_estimate(messages))
        result = await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
        used = (result.llm_output or {}).get("token_usage", {}).get("total_tokens")
        if used:
            entry[1] = used
        return result


def make_groq(*, cache: bool, effort: str = "low", model: str | None = None) -> ThrottledGroq:
    s = get_settings()
    return ThrottledGroq(
        model=model or s.groq_model, temperature=0, api_key=s.groq_api_key,
        reasoning_effort=effort, timeout=90, max_retries=3, cache=cache,
    )


def use_throttled_app_llm():
    """Make the app itself obey the token budget while it is being evaluated (same model and settings)."""
    from app.rag import workflow
    workflow._llm = make_groq(cache=False)


def _enable_cache():
    from langchain_community.cache import SQLiteCache
    set_llm_cache(SQLiteCache(database_path=str(OUTPUTS / "judge_cache.db")))


# ---------------------------------------------------------------- RAGAS
def ragas_judge():
    from langchain_huggingface import HuggingFaceEmbeddings
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    _enable_cache()
    llm = LangchainLLMWrapper(make_groq(cache=True, effort=os.getenv("EVAL_JUDGE_EFFORT", "low")))
    emb = LangchainEmbeddingsWrapper(HuggingFaceEmbeddings(model_name=get_settings().embedding_model))
    return llm, emb


# ---------------------------------------------------------------- DeepEval
def deepeval_judge():
    from deepeval.models import DeepEvalBaseLLM

    _enable_cache()
    chat = make_groq(cache=True, effort=os.getenv("EVAL_JUDGE_EFFORT", "low"), model=os.getenv("EVAL_JUDGE_MODEL"))

    class GroqJudge(DeepEvalBaseLLM):
        def __init__(self):
            self.model = chat

        def load_model(self):
            return self.model

        def generate(self, prompt: str, schema=None):
            if schema is None:
                return self.model.invoke(prompt).content
            return self.model.with_structured_output(schema, method="json_mode").invoke(prompt)

        async def a_generate(self, prompt: str, schema=None):
            if schema is None:
                return (await self.model.ainvoke(prompt)).content
            return await self.model.with_structured_output(schema, method="json_mode").ainvoke(prompt)

        def get_model_name(self):
            return f"groq/{self.model.model_name}"

    return GroqJudge()
