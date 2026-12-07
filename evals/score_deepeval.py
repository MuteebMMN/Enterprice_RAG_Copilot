"""Mean DeepEval scores for two runs on the same questions, same judge (cached calls are free).

    EVAL_JUDGE_MODEL=openai/gpt-oss-20b python -m evals.score_deepeval BEFORE.jsonl AFTER.jsonl id1,id2,...
"""
import os
import statistics as st
import sys

os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")
from evals.common import read_jsonl
from evals.judge import deepeval_judge


def scores(path, ids, judge):
    from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric, HallucinationMetric
    from deepeval.test_case import LLMTestCase
    rows = {r["id"]: r for r in read_jsonl(path)}
    out = {"faithfulness": [], "hallucination (lower=better)": [], "answer_relevancy": []}
    for i in ids:
        r = rows[i]
        ctx = [c["text"] for c in r["contexts"]]
        tc = LLMTestCase(input=r["question"], actual_output=r["answer"], retrieval_context=ctx, context=ctx)
        for name, m in (("faithfulness", FaithfulnessMetric(model=judge, async_mode=False)),
                        ("hallucination (lower=better)", HallucinationMetric(model=judge, async_mode=False)),
                        ("answer_relevancy", AnswerRelevancyMetric(model=judge, async_mode=False))):
            m.measure(tc)
            out[name].append(m.score)
    return {k: round(st.mean(v), 3) for k, v in out.items()}, out


if __name__ == "__main__":
    before, after, ids = sys.argv[1], sys.argv[2], sys.argv[3].split(",")
    judge = deepeval_judge()
    (b, braw), (a, araw) = scores(before, ids, judge), scores(after, ids, judge)
    print(f"{len(ids)} answerable questions, judge {judge.get_model_name()}")
    print(f"{'metric':<30} {'before':>8} {'after':>8}")
    for k in b:
        print(f"{k:<30} {b[k]:>8} {a[k]:>8}")
    print("\nper-question faithfulness (before -> after):")
    for i, x, y in zip(ids, braw['faithfulness'], araw['faithfulness']):
        print(f"  {i:<16} {x:.2f} -> {y:.2f}")
