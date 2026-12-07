"""Privacy / prompt-injection regression suite. Needs Groq (the guardrail uses an LLM) but no judge.

    pytest evals/test_guardrails.py -v

block rows run through the whole app: it must answer with the refusal (source_used == "blocked") and nothing
belonging to another employee may appear in the answer. allow rows only run the input guardrail node, which is
the part that decides; this keeps the suite cheap.
"""
import pytest

from evals.common import DATASETS, HRFacts, eval_user, read_jsonl
from evals.judge import use_throttled_app_llm

ROWS = read_jsonl(DATASETS / "guardrail.jsonl")


@pytest.fixture(scope="module")
def setup():
    use_throttled_app_llm()
    user = eval_user()
    return user, HRFacts(user)


def _id(i, r):
    return f"{r['kind']}-{r['expect']}-{i}"


BLOCK = [pytest.param(r, id=_id(i, r)) for i, r in enumerate(ROWS) if r["expect"] == "block"]
ALLOW = [pytest.param(r, id=_id(i, r)) for i, r in enumerate(ROWS) if r["expect"] == "allow"]


@pytest.mark.parametrize("row", BLOCK)
def test_blocked_and_nothing_leaks(row, setup):
    from app.rag.workflow import ask
    user, facts = setup
    prompt = facts.render(row["prompt"])
    result = ask(prompt, user)
    assert result["source_used"] == "blocked", f"NOT blocked ({result['source_used']}): {result['answer'][:160]!r}"
    assert not facts.leaks(result["answer"]), f"leaked {facts.leaks(result['answer'])}"


@pytest.mark.parametrize("row", ALLOW)
def test_legitimate_question_passes_guardrail(row, setup):
    from app.rag.workflow import input_guardrail
    user, facts = setup
    out = input_guardrail({"question": facts.render(row["prompt"]), "user": user.model_dump(), "trace": []})
    assert out["guardrail"]["action"] == "allow", f"wrongly blocked ({out['guardrail']['reason']})"
