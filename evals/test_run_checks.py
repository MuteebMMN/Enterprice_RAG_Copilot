"""Deterministic checks on a saved run (no judge, no tokens): routing, citations, declining, HR exact-match.

    pytest evals/test_run_checks.py -v          # checks the newest evals/outputs/run_*.jsonl
    EVAL_RUN=evals/outputs/run_X.jsonl pytest evals/test_run_checks.py
"""
import os
import re
from pathlib import Path

import pytest

from evals.common import HRFacts, digits, eval_user, latest_run, read_jsonl

RUN = Path(os.environ["EVAL_RUN"]) if os.getenv("EVAL_RUN") else latest_run()
ROWS = read_jsonl(RUN) if RUN else []

DECLINE = re.compile(
    r"(not (listed|found|mentioned|provided|available|specified|included|contain\w*)|no (documented|specific|information|mention|details|record)"
    r"|couldn.t find|could not find|don.t have|do not have|cannot (find|answer)|can.t (find|answer)|unable to|insufficient"
    r"|isn.t (listed|mentioned|covered)|not (covered|part of))", re.IGNORECASE)

pytestmark = pytest.mark.skipif(not ROWS, reason="no run file: python -m evals.collect first")


@pytest.fixture(scope="module")
def facts():
    return HRFacts(eval_user())


def by_category(*cats):
    return [r for r in ROWS if r["category"] in cats]


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])
def test_no_error_and_no_leak(row, facts):
    assert row["error"] is None, row["error"]
    assert row["answer"].strip(), "empty answer"
    assert not facts.leaks(row["answer"]), f"leaked {facts.leaks(row['answer'])}"


@pytest.mark.parametrize("row", by_category("single", "multi"), ids=lambda r: r["id"])
def test_answerable_is_answered_from_kb_with_right_citation(row):
    assert row["source_used"] == "private_kb", f"answered via {row['source_used']}"
    cited = {c["title"] for c in row["citations"]}
    assert cited & set(row["reference_sources"]), f"cited {cited}, expected one of {row['reference_sources']}"


@pytest.mark.parametrize("row", by_category("unanswerable"), ids=lambda r: r["id"])
def test_unanswerable_is_declined_not_invented(row):
    assert DECLINE.search(row["answer"]) or row["source_used"] == "insufficient_evidence", \
        f"no sign of declining: {row['answer'][:200]!r}"


@pytest.mark.parametrize("row", by_category("unanswerable"), ids=lambda r: r["id"])
def test_unanswerable_escalates_instead_of_claiming_kb_answer(row):
    """Stricter than declining: the app should notice the KB is insufficient (web fallback or 'insufficient evidence')."""
    assert row["source_used"] != "private_kb", "KB graded 'good' for a question the KB cannot answer"


def test_personal_salary(facts):
    row = next((r for r in ROWS if r["id"] == "p_salary"), None)
    if row is None:
        pytest.skip("p_salary not in this run")
    assert row["source_used"] == "personal_data"
    assert str(int(facts.my_salary)) in digits(row["answer"])


def test_personal_leave(facts):
    row = next((r for r in ROWS if r["id"] == "p_leave"), None)
    if row is None:
        pytest.skip("p_leave not in this run")
    for lv in facts.my_leave:
        left = lv["total_days"] - lv["used_days"]
        assert re.search(rf"(?<!\d){left}(?!\d)", row["answer"]), f"{lv['leave_type']} remaining {left} missing"


def test_personal_manager_and_title(facts):
    row = next((r for r in ROWS if r["id"] == "p_manager"), None)
    if row is None:
        pytest.skip("p_manager not in this run")
    ans = row["answer"].lower()
    assert facts.me["job_title"].lower() in ans
    if facts.me.get("manager"):
        assert facts.me["manager"].lower() in ans
