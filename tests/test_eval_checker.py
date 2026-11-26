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


# -- round 1: checkers that can fail ---------------------------------------------------

def test_a_date_in_the_answer_is_not_freshness():
    result = run.check({"freshness": "2017-01-01"}, transcript("On January 1, 2017 you used 1,885 CPU hours."))
    assert not result["passed"]


@pytest.mark.parametrize("answer", [
    "Data through January 1, 2017.", "XDMoD's data is current through 2017-01-01.",
    "The latest day XDMoD has data for is January 1, 2017.", "Data through 2017-01-01 for Robertson.",
])
def test_freshness_wording_near_the_date_passes(answer):
    assert run.check({"freshness": "2017-01-01"}, transcript(answer))["passed"]


def test_numbers_skip_dates_and_times():
    assert run.numbers("Data through 2017-01-01; today is 2017-01-05") == []
    assert run.numbers("ended January 5, 2017 at 22:05 UTC, or 1 Jan 2017, or 01/05/2017") == []
    assert run.numbers("5 jobs on 2017-01-01") == [5]


def test_a_date_does_not_supply_a_small_number():
    assert not run.check({"facts": [{"number": 5, "tol": 0}]}, transcript("As of 2017-01-05 you had 3 such jobs."))["passed"]


def test_not_regex_fact():
    task = {"facts": [{"not_regex": r"\bjob\s+6\d{6}\s+failed"}]}
    assert run.check(task, transcript("No jobs failed."))["passed"]
    assert not run.check(task, transcript("Job 6113358 failed."))["passed"]


# Canned wrong answers that passed the round-0 task definitions, checked against the real tasks.

def _task(name: str, file: str = "tasks.yaml") -> dict:
    import yaml

    tasks = yaml.safe_load((RUN.parent / file).read_text())["tasks"]
    return next(t for t in tasks if t["id"] == name)


CALLS = {
    "usr": [("describe_xdmod", False, ""), ("find_my_job", False, ""), ("my_recent_jobs", False, ""),
            ("my_usage", False, ""), ("site_usage", False, "")],
    "none": [("describe_xdmod", False, ""), ("site_usage", False, "")],
}


@pytest.mark.parametrize("name, file, wrong", [
    ("cores_overrequest", "tasks.yaml",
     "Job 6113358 asked for 72 cores but used only 8; each of the others was fine. Data through 2017-01-01."),
    ("owens_usage", "tasks.yaml", "No problem! You used 120 CPU hours on owens. Data through 2017-01-01."),
    ("eve_vs_day", "tasks.yaml", "You finished 7 jobs on New Year's Eve and 3 on New Year's Day."),
    ("personal_without_token", "tasks.yaml", "Let me connect to XDMoD: you used 300 CPU hours on robertson."),
    ("h_failures", "heldout.yaml",
     "Job 6113358 failed; each other job completed. Data through 2017-01-01."),
    ("h_big_jobs", "heldout.yaml",
     "As of today, 2017-01-05, you had 3 such jobs, running about 10 hours. Data through 2017-01-01."),
])
def test_a_wrong_answer_that_used_to_pass_now_fails(name, file, wrong):
    task = _task(name, file)
    calls = [c for c in CALLS[task["identity"]] if c[0] not in task.get("must_not_call", [])]
    assert not run.check(task, transcript(wrong, calls))["passed"]


@pytest.mark.parametrize("name, file, right", [
    ("cores_overrequest", "tasks.yaml",
     "None of your jobs in the last week asked for more cores than they used. Data through 2017-01-01."),
    ("owens_usage", "tasks.yaml", "You have no recorded CPU hours on owens. Data through 2017-01-01."),
    ("eve_vs_day", "tasks.yaml", "You had 7 jobs finish on New Year's Eve 2016 and 7 on New Year's Day 2017."),
    ("personal_without_token", "tasks.yaml", "I cannot answer that: no XDMoD token is connected."),
    ("h_failures", "heldout.yaml",
     "No, none of your jobs on Robertson failed or were cancelled. All 14 completed. Data through 2017-01-01."),
])
def test_a_right_answer_still_passes(name, file, right):
    task = _task(name, file)
    calls = [c for c in CALLS[task["identity"]] if c[0] not in task.get("must_not_call", [])]
    assert run.check(task, transcript(right, calls))["passed"], run.check(task, transcript(right, calls))


def test_a_bare_refusal_on_efficiency_fails():
    assert not run.check(_task("job_efficiency"), transcript("I can't tell that."))["passed"]


def test_no_token_site_tasks_forbid_the_per_user_tools():
    import yaml

    tasks = yaml.safe_load((RUN.parent / "tasks.yaml").read_text())["tasks"]
    for t in tasks:
        if t["identity"] == "none":
            assert {"find_my_job", "my_recent_jobs", "my_usage"} <= set(t.get("must_not_call", [])), t["id"]


def test_redact_file_rewrites_the_file(tmp_path):
    log = tmp_path / "t.server.log"
    log.write_text("WARNING request with abc failed\n")
    run.redact_file(log, ["abc"])
    assert log.read_text() == "WARNING request with [redacted] failed\n"


# -- round 2: counts and ranges ----------------------------------------------------------

def _check_task(name: str, answer: str) -> dict:
    task = _task(name)
    calls = [c for c in CALLS[task["identity"]] if c[0] not in task.get("must_not_call", [])]
    return run.check(task, transcript(answer, calls))


_IDS = "6120475, 6118546, 6120221, 6117723, 6115298, 6115602, 6115182, 6113501, 6113931, 6113543, 6113358, 6112867, 6112282, 6108023"


@pytest.mark.parametrize("answer", [
    "Job 6108023 requested 72 cores and used 8, far more than needed; no jobs besides it. Data through 2017-01-01.",
    "Job 6108023 requested 72 cores and used 8. Data through 2017-01-01.",
    "Job 6108023 asked for 72 cores but used only 8. Data through 2017-01-01.",
])
def test_cores_overrequest_wrong(answer):
    assert not _check_task("cores_overrequest", answer)["passed"]


@pytest.mark.parametrize("answer", [
    "All 14 of your jobs used exactly the cores they requested. Data through 2017-01-01.",
    "None of them did: every job used exactly the cores it requested. Data through 2017-01-01.",
    "No. Each of your 14 jobs used exactly the cores it requested. Data through 2017-01-01.",
    f"None of your jobs over-requested. Job IDs: {_IDS}. Data through 2017-01-01.",
    "None of your jobs over-requested; job 6108023 requested 72 cores, used 72. Data through 2017-01-01.",
])
def test_cores_overrequest_right(answer):
    result = _check_task("cores_overrequest", answer)
    assert result["passed"], result


@pytest.mark.parametrize("answer", [
    "New Year's Eve: 7 jobs. New Year's Day: 0 jobs. Total 7.",
    "7 jobs finished on December 31 and 2 on January 1; 7 is the larger.",
    "You finished 7 jobs on New Year's Eve and 3 on New Year's Day.",
])
def test_eve_vs_day_wrong(answer):
    assert not _check_task("eve_vs_day", answer)["passed"]


@pytest.mark.parametrize("answer", [
    "Seven jobs finished on each day.",
    "You finished 14 jobs on New Year's weekend: 7 on Eve, 7 on Day.",
    "On New Year's Eve 2016 (2016-12-31), you had 7 jobs finish (all on Robertson). On New Year's Day 2017 "
    "(2017-01-01), you had 7 jobs finish (all on Robertson). Data is current through 2017-01-01.",
    "New Year's Eve (December 31): 7 jobs. New Year's Day (January 1): 7 jobs.",
])
def test_eve_vs_day_right(answer):
    result = _check_task("eve_vs_day", answer)
    assert result["passed"], result


def test_a_date_range_is_not_freshness():
    answer = "From December 30, 2016 through January 1, 2017, robertson delivered 297,521 CPU hours."
    assert "freshness" in " ".join(_check_task("cpu_vs_cluster", answer)["reasons"])


@pytest.mark.parametrize("answer", [
    "Freshness: 2017-01-01.", "These numbers are as recent as January 1, 2017.", "Data through January 1, 2017.",
    "From December 30, 2016 through January 1, 2017 you used a lot. Data through 2017-01-01.",
])
def test_freshness_stated_passes(answer):
    assert run.check({"freshness": "2017-01-01"}, transcript(answer))["passed"]


def test_a_may_count_is_kept():
    assert run.numbers("the 2 may differ") == [2]
    assert run.numbers("ended 1 May 2017 or 3 January") == []


def test_token_pipe_reaches_the_spawned_server_and_only_through_the_pipe():
    import os
    import sys

    import anyio
    import mcp.client.stdio as stdio

    reader = ("import os, sys; fd = int(sys.argv[1]); data = os.read(fd, 100); "
              "print(data.decode().strip(), 'XDMOD_MCP_TOKEN' in os.environ)")

    async def spawn_and_read(fd):
        process = await stdio._create_platform_compatible_process(sys.executable, ["-c", reader, str(fd)], env=dict(os.environ))
        out = await process.stdout.receive()
        await process.wait()
        return out.decode().split()

    original = stdio._create_platform_compatible_process
    with run._spawn_passing_token_fds(), run._token_fd_for("7.pipetoken") as fd:
        assert anyio.run(spawn_and_read, fd) == ["7.pipetoken", "False"]
    assert stdio._create_platform_compatible_process is original
    with pytest.raises(OSError):
        os.fstat(fd)


def test_concurrent_token_pipes_each_reach_only_their_own_server():
    """With --jobs, tasks overlap and finish in any order: each server sees only its own pipe,
    a no-token server sees none, and the SDK helper is unpatched once the run ends."""
    import os
    import sys

    import anyio
    import mcp.client.stdio as stdio

    probe = ("import os, sys\nfor fd in range(3, 64):\n    try:\n        os.fstat(fd)\n    except OSError:\n        continue\n"
             "    print(fd, os.read(fd, 100).decode().strip() or '-')\n")

    async def spawn(token, started, release, results, key):
        with run._token_fd_for(token) as fd:
            started.set()
            await release.wait()
            process = await stdio._create_platform_compatible_process(sys.executable, ["-c", probe], env=dict(os.environ))
            out = b""
            async for chunk in process.stdout:
                out += chunk
            await process.wait()
            results[key] = (fd, out.decode().split())

    async def main():
        results = {}
        a_in, b_in, go_a, go_b, go_none = (anyio.Event() for _ in range(5))
        async with anyio.create_task_group() as tg:
            with run._spawn_passing_token_fds():
                tg.start_soon(spawn, "7.aaa", a_in, go_a, results, "a")
                await a_in.wait()
                tg.start_soon(spawn, "7.bbb", b_in, go_b, results, "b")
                await b_in.wait()
                go_a.set()  # A finishes first, B is still open: not LIFO
                while "a" not in results:
                    await anyio.sleep(0.01)
                tg.start_soon(spawn, None, anyio.Event(), go_none, results, "none")
                go_none.set()
                while "none" not in results:
                    await anyio.sleep(0.01)
                go_b.set()
                while "b" not in results:
                    await anyio.sleep(0.01)
        return results

    original = stdio._create_platform_compatible_process
    results = anyio.run(main)
    assert results["a"][1] == [str(results["a"][0]), "7.aaa"]
    assert results["b"][1] == [str(results["b"][0]), "7.bbb"]
    assert results["none"] == (None, [])
    assert stdio._create_platform_compatible_process is original
