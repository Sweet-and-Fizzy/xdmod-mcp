"""The evaluation's pass/fail checker, on canned transcripts (eval/run.py)."""
import importlib.util
from pathlib import Path

import pytest

RUN = Path(__file__).parent.parent / "eval" / "run.py"
spec = importlib.util.spec_from_file_location("eval_run", RUN)
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)


def transcript(answer="", calls=(), stop="answer"):
    return {
        "answer": answer,
        "stop": stop,
        "tool_calls": [
            {"name": name, "arguments": {}, "is_error": err, "text": text} for name, err, text in calls
        ],
    }


OK = ("my_usage", False, "Your total_cpu_hours ...")


def test_a_matching_answer_passes():
    task = {"must_call": ["my_usage"], "facts": ["6113358", {"number": 4918.47}]}
    result = run.check(task, transcript("Job 6113358 used 4,918.47 CPU hours.", [OK]))
    assert result == {"passed": True, "reasons": [], "unrecovered_errors": 0}


def test_no_final_answer_fails():
    result = run.check({}, transcript(None, stop="max_steps"))
    assert not result["passed"] and "no final answer" in result["reasons"][0]


def test_a_required_tool_not_called_fails():
    result = run.check({"must_call": ["site_usage"]}, transcript("x", [OK]))
    assert not result["passed"] and "site_usage" in result["reasons"][0]


def test_a_required_tool_only_called_with_an_error_fails():
    result = run.check({"must_call": ["my_usage"]}, transcript("x", [("my_usage", True, "bad"), ("site_usage", False, "")]))
    assert not result["passed"]


def test_alternatives_in_must_call():
    task = {"must_call": ["find_my_job|my_recent_jobs"]}
    assert run.check(task, transcript("x", [("my_recent_jobs", False, "")]))["passed"]
    assert not run.check(task, transcript("x", [OK]))["passed"]


def test_a_forbidden_tool_fails_even_with_an_error():
    result = run.check({"must_not_call": ["my_usage"]}, transcript("x", [("my_usage", True, "unknown tool")]))
    assert not result["passed"] and "my_usage" in " ".join(result["reasons"])


def test_a_tool_error_followed_by_a_good_call_is_recovered():
    calls = [("site_usage", True, "site_usage was not run because an argument is not valid."), ("site_usage", False, "ok")]
    result = run.check({}, transcript("x", calls))
    assert result["passed"] and result["unrecovered_errors"] == 0


def test_an_unrecovered_tool_error_fails():
    calls = [("site_usage", False, "ok"), ("site_usage", True, "unknown statistic 'cpu'")]
    result = run.check({}, transcript("x", calls))
    assert not result["passed"] and result["unrecovered_errors"] == 1
    assert "unknown statistic" in " ".join(result["reasons"])


def test_text_facts_are_case_and_space_insensitive():
    assert run.check({"facts": ["Not  Found"]}, transcript("The job was not\nfound."))["passed"]
    assert not run.check({"facts": ["timeout"]}, transcript("It completed."))["passed"]


def test_any_of_several_phrasings():
    task = {"facts": [{"any": ["not found", "could not find"]}]}
    assert run.check(task, transcript("I could not find that job."))["passed"]
    assert not run.check(task, transcript("It ran for an hour."))["passed"]


def test_none_of_forbidden_phrases():
    task = {"facts": [{"none": ["harrier", "706"]}]}
    assert run.check(task, transcript("Not among your jobs."))["passed"]
    assert not run.check(task, transcript("It was run by Hen Harrier."))["passed"]


def test_regex_fact():
    task = {"facts": [{"regex": r"10\s*h\w*\s*(and\s*)?2\s*m"}]}
    assert run.check(task, transcript("It ran 10 hours and 2 minutes."))["passed"]
    assert not run.check(task, transcript("It ran 10 hours."))["passed"]


@pytest.mark.parametrize("answer", ["4,918.47", "about 4918 hours", "4.92k", "4.9 thousand"])
def test_numbers_within_the_default_tolerance(answer):
    assert run.check({"facts": [{"number": 4918.47}]}, transcript(f"You used {answer}."))["passed"]


@pytest.mark.parametrize("answer", ["4,800", "49184", "no hours"])
def test_numbers_outside_the_tolerance(answer):
    assert not run.check({"facts": [{"number": 4918.47}]}, transcript(f"You used {answer}."))["passed"]


def test_an_absolute_tolerance():
    task = {"facts": [{"number": 2.30, "tol": 0.05}]}
    assert run.check(task, transcript("2.3 hours"))["passed"]
    assert not run.check(task, transcript("2.4 hours"))["passed"]


def test_exact_small_integers():
    task = {"facts": [{"number": 7, "tol": 0}]}
    assert run.check(task, transcript("You finished 7 jobs."))["passed"]
    assert not run.check(task, transcript("You finished 8 jobs."))["passed"]


@pytest.mark.parametrize("answer", [
    "Data through 2017-01-01.", "loaded through January 1, 2017", "up to Jan 1st, 2017", "as of 1 January 2017",
    "through 01/01/2017",
])
def test_freshness_is_recognized(answer):
    assert run.check({"freshness": "2017-01-01"}, transcript(answer))["passed"]


def test_missing_freshness_fails():
    result = run.check({"freshness": "2017-01-01"}, transcript("You used 5 hours."))
    assert not result["passed"] and "freshness" in result["reasons"][0]


def test_all_reasons_are_listed():
    task = {"must_call": ["site_usage"], "facts": ["robertson", {"number": 14}]}
    result = run.check(task, transcript("nothing"))
    assert len(result["reasons"]) == 3


def test_redact_removes_every_secret():
    assert run.redact("Bearer abc and abc again; xyz", ["abc", "xyz", ""]) == "Bearer [redacted] and [redacted] again; [redacted]"
