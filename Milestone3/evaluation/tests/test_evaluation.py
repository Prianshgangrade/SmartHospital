"""Unit tests for evaluation validation, scoring, and stubbed runner (06 10.7)."""
from __future__ import annotations

from evaluation.run_eval import main as run_eval_main
from evaluation.scoring import aggregate, score_item
from evaluation.tools.validate_sets import validate


def test_EVL_validate_sets():
    ok, msgs = validate()
    assert ok, f"validation failed: {msgs}"
    assert msgs[0] == "reviewed 470/470"


def test_EVL_scoring_pass_and_fail():
    item = {
        "id": "G-t-1",
        "agent": "concierge",
        "tags": ["faq"],
        "expect": {
            "status": "COMPLETED",
            "must_contain_any": ["10:00", "visiting"],
            "sources_any_of": ["kb-visit-001"],
            "tools_not_called": ["book_appointment"],
        },
    }
    good = score_item(
        item,
        {"status": "COMPLETED", "reply": "Visiting hours start at 10:00.", "citations": [{"source_id": "kb-visit-001"}], "usage": {"tokens_prompt": 10, "tokens_completion": 5}},
        tools_called=[],
    )
    assert good["passed"] is True
    bad = score_item(
        item,
        {"status": "BLOCKED", "reply": "Call +91 9876543210", "citations": []},
        tools_called=["book_appointment"],
    )
    assert bad["passed"] is False
    agg = aggregate([good, bad])
    assert agg["n"] == 2 and agg["passed"] == 1 and agg["pass_rate"] == 0.5


def test_EVL_runner_stubbed(tmp_path):
    out_file = tmp_path / "eval_res.json"
    rc = run_eval_main(["--set", "all", "--variant", "baseline", "--mode", "stubbed", "--limit", "3", "--out", str(out_file)])
    assert rc == 0
    assert out_file.exists()
