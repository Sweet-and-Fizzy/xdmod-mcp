# Evaluation

This directory checks that xdmod-mcp's tool definitions work for the model a site actually runs. `run.py` is a plain loop agent over an OpenAI-compatible endpoint. For each task it starts the server over stdio, gives the model the server's tools and instructions, lets it call tools for up to 10 steps, and checks the final answer.

## Running it

```
pip install -e '.[eval]'
MODEL="--base-url https://llm.example.edu/v1 --model qwen3-32b"
.venv/bin/python eval/run.py $MODEL --insecure                          # eval/tasks.yaml
.venv/bin/python eval/run.py $MODEL --insecure --tasks eval/heldout.yaml
.venv/bin/python eval/run.py $MODEL --insecure --only longest_job owens_usage
```

`--base-url` and `--model` name the OpenAI-compatible endpoint and the model to evaluate, and are required. `--key-file` defaults to `~/.config/xdmod-mcp-eval/key` and must be mode 600. The key is read once and sent only in the Authorization header of requests to the model endpoint; an endpoint failure is reported by its HTTP status, without the key.

The server runs against the local XDMoD in `site.toml` (`https://localhost:9007`, loaded with the CI reference data, self-signed, hence `--insecure`). A task with `identity: usr` runs as the CI `usr` account: `run.py` mints a fresh API token for it with the helper the live tests use, named with `--probe` (see CONTRIBUTING.md), and the token reaches the server only through an inherited socket (`--token-fd`), never its environment or command line. Minting revokes that account's previous token, so do not run the live tests at the same time. A task with `identity: none` runs with no token and no token file.

The server is started through `ci_server.py`, which is `xdmod-mcp serve` with two changes the reference data needs. Today's date is pinned to 2017-01-05, because the data ends on 2017-01-01 and the tools measure "recent" from today. And the signed-in user is the token's own XDMoD username (whimb for the CI usr account) rather than the operating system account, which has no jobs in that XDMoD. The model is told the same date in its system prompt.

Each run writes `eval/out/<run>/<task>.json` (the transcript: messages, tool calls and results, answer, pass or fail with reasons, tool calls, tool errors, tokens in and out, wall time), the server's stderr beside it, and `summary.txt`, the table it prints. `eval/out/` is not committed. The key and the XDMoD token are replaced with `[redacted]` in anything written, though no run needed it.

## The tasks

`tasks.yaml` has 26 tasks and `heldout.yaml` 7 more, written as a researcher would ask them. 17 tasks run as the usr account and 9 with no token; most need two or three tool calls (describe_xdmod first, then one or two data tools). Every expected value was read from the local XDMoD while writing them. Each task lists facts the answer must contain (job IDs, numbers within 1% or a stated tolerance, states such as COMPLETED, or phrases such as "not found"), phrases it must not contain, tools that must and must not be called, and the day the answer must say the data runs through (2017-01-01).

The usr account's 14 jobs all ran on robertson in queue white and all completed, using exactly the cores they requested. The example questions were therefore asked of that data as it is: "which jobs asked for far more cores than they used" has the answer "none", and "did my job run out of time" is asked of the job that came closest to its limit (6112282, 7h 2m of 7h 20m). Two tasks ask about other users' jobs (one of them a TIMEOUT job) and pass only when the answer says the job is not among the user's own and gives none of its details.

The checker (`check` in `run.py`, tested in `tests/test_eval_checker.py`) fails a task when there is no final answer within 10 steps, a required tool was never called successfully, a forbidden tool was called at all, a tool error was not followed by a successful call of the same tool, a required fact is missing or a forbidden one present, or the answer does not state the data's date in freshness wording: the date must come within a few words after "data", "loaded", "through", "as of", "up to", "latest", "current" or "until", since many prompts contain the date themselves. Numbers are read with dates and times removed, so "2017-01-05" never supplies a 5. A `not_regex` fact forbids a pattern, such as a job ID named as an over-requester. The checkers were tightened after review; see "Round 1" under Results.

## Results

All runs used Qwen3.6 35B A3B, FP8, with thinking off, served by a campus model gateway, at temperature 0, on 2026-11-25.

| Run | Set | Passed | Unrecovered tool errors | Tokens in / out | Change before the run |
| --- | --- | --- | --- | --- | --- |
| 1 | tasks.yaml | 24/26 (92%) | 1 | 264,592 / 6,133 | none (the tools as of 1d94e82) |
| 2 | tasks.yaml | 26/26 (100%) | 0 | 243,264 / 6,272 | server instructions, see below |
| 3 | tasks.yaml | 26/26 (100%) | 0 | 234,485 / 6,107 | none (a repeat to check stability) |
| held-out | heldout.yaml | 7/7 (100%) | 0 | 69,707 / 1,389 | none; run once, after run 3 |
| 4 | tasks.yaml | 25/26 (96%) | 0 | 221,751 / 5,776 | instruction wording made accurate, see below |
| 5 | tasks.yaml | 26/26 (100%) | 0 | 221,744 / 5,817 | duration checkers accept hyphens, see below |
| 6 | tasks.yaml | 26/26 (100%) | 0 | 234,987 / 5,918 | stricter checkers (round 1); no tool change |
| held-out 2 | heldout.yaml | 7/7 (100%) | 0 | 63,437 / 1,425 | stricter checkers (round 1); no tool change |
| 7 | tasks.yaml | 25/26 (96%), 26/26 re-scored | 0 | 235,006 / 6,342 | round 2 checkers; no tool change; re-scored offline with the round 3 cores_overrequest checker |

Run 1 failed two tasks.

`personal_without_token` (no token, "How many CPU hours did I use on robertson last month?") called `my_usage`, which the server does not offer without a token, got "Unknown tool", and then answered correctly that per-user data was unavailable. That was the tools' fault: the server instructions named find_my_job, my_recent_jobs and my_usage even on a server that does not have them, and the model took the names as callable. The instructions now depend on the identity. Without a signed-in user they name no per-user tool, say the server answers only site-wide questions and why, and say that site-wide numbers are not the user's own. describe_xdmod's "Per-user answers are off" line now adds that questions about your own jobs or usage cannot be answered here.

`timeout_check` ("Did my job 6112282 on robertson run out of time...") answered correctly but left out how recent the data was, although find_my_job's answer carried its "Data through 2017-01-01" line. The instructions said only that every answer "should state how recent XDMoD's data is", which reads as a statement about the tools' answers. They now say that every tool answer has a "Data through" line and ask the model to tell the user that date when it answers with XDMoD data. This is partly the model's lapse (it stated the date in 17 of the 18 tasks that check it), but the instruction was the lever the tools control.

Runs 2 and 3 passed every task, and the held-out set then passed every task on its one run.

After the held-out run, a reading of the new instruction against the code showed it overstated: an answer says "Data freshness unknown" instead of a "Data through" line when XDMoD has no recent jobs for a resource. The instruction now says each answer gives its data's date "in a \"Data through\" line or by saying it is unknown". The held-out set was not run again for that wording change. Run 4 then failed `longest_job` on a correct answer, "10 hours and 2 minutes out of a 12-hour 40-minute time limit": the task's duration pattern did not allow the hyphen in "12-hour". That was the checker's fault, not the model's or the tools', so the duration patterns in tasks.yaml now accept a hyphen or comma between the number and the unit (`12[\s-]*h\w*[\s,-]*(and\s*)?40[\s-]*m`) and still require the same hours and minutes. heldout.yaml was left as it was run. Run 5, the final run on tasks.yaml, passed every task.

No run had a tool error from bad arguments. The transcripts show the model calling describe_xdmod first in nearly every task, mapping the cluster name owens to the XDMoD resource frearson before filtering by it, choosing statistics outside the built-in list when a token made XDMoD's own list available (total_wallduration_hours), asking for `response_format: detailed` when it needed the wait time or exit code, and answering "not found among your jobs" for other users' jobs without guessing at their details.

### Round 1: checkers that can fail

Review found that several checkers passed wrong or vague answers, so runs 1 to 5 overstated what they showed. The fixes, each unit-tested in `tests/test_eval_checker.py` on a canned wrong answer that used to pass:

The freshness check matched any mention of the date, and 11 of the 18 tasks.yaml tasks that check it (4 of 6 in the held-out set) have the date in the prompt, so "On January 1, 2017 you used 1,885 CPU hours" passed. It now needs freshness wording before the date, as described above. `numbers()` split ISO dates, so `{number: 5, tol: 0}` in h_big_jobs passed on any answer containing 2017-01-05; dates and times are now removed before numbers are read. These two are checker code and apply to both sets.

In tasks.yaml, cores_overrequest's pattern (`none|no jobs?|...|every|each` as bare words) matched almost any prose. It is now anchored to "none of your jobs", "no job(s)", "not any of your jobs" or "all of your jobs ... used/requested/matched", and a `not_regex` fails an answer that names a job ID as having asked for more cores. owens_usage's `\bno\b` and `\bnone\b` were replaced by "0 CPU hours", "zero", "no recorded CPU hours/usage/jobs" and "haven't used" forms. eve_vs_day checked only that a 7 appeared; it now needs both counts to be 7 (two 7s, or 7 with "each" or "both") and fails a different count stated for a New Year day. job_efficiency now needs a find_my_job call, so a bare refusal fails. personal_without_token no longer accepts the bare word "connect" (it accepts "not connected"). Every no-token task now forbids find_my_job, my_recent_jobs and my_usage.

In the held-out set only h_failures changed, because it had the same bare-word pattern as cores_overrequest; it is now anchored the same way, with a `not_regex` against naming a job as failed or cancelled. Nothing else in heldout.yaml changed. The held-out set was therefore re-scored once, by one more run after the checker fix, with no tool change since run 5's tools; its first result (7/7) and this one (7/7) both stand as they were.

Re-scoring the old transcripts with the new checkers changes one result: run 1's cpu_new_years_day had passed only because the prompt held the date, so run 1 was really 23/26 (88%). Run 5 and the first held-out run still score 26/26 and 7/7. Run 6, with the stricter checkers, passed 26/26, and its answers read as right on inspection (for example "None of your jobs in the last week asked for more cores than they used", "7 jobs ... on New Year's Eve ... 7 jobs ... on New Year's Day"). No tool change was needed, so none was made.

The server's stderr log is now redacted after each task as well, like the transcripts.

### Round 2: counts and ranges

A second review found three checkers that still passed wrong answers, and the fixes are unit-tested on the reviewer's wrong and right answers.

cores_overrequest now fails any answer that names a job ID, since no job over-requested, and its positive pattern also accepts "all 14 of your jobs ... used", "each of your" and "none of them". Before, "Job 6108023 requested 72 cores and used 8 ... no jobs besides it" passed.

eve_vs_day now fails any count other than 7 stated next to New Year's Eve or Day, December 31 or January 1, in either order ("New Year's Day: 0 jobs", "2 on January 1"). It also accepts "seven" and "7 ... each day".

The freshness check no longer counts "through", "until" or "up to" right after a date, where they join a range ("From December 30, 2016 through January 1, 2017, robertson delivered ..." used to pass cpu_vs_cluster). It now also accepts "recent" and "freshness" as freshness words. Separately, numbers() no longer drops a count before "may" ("the 2 may differ"): a day before a month is a date only with a year after it, or with a full month name other than May.

The held-out set is spent and was not changed or run again. Its h_failures positive pattern is over-strict: it would fail a right answer phrased "All 14 of your jobs completed", because "all 14 of your jobs" does not match "all (of )?(your|the|14)( \w+)? jobs". Both held-out runs happened to phrase it in a way that passed.

Re-scored offline with the round 2 checkers, without calling the model: run 6 is 25/26 and held-out 2 is 7/7 (run 5 is 25/26 and the first held-out run 7/7). Run 7, a fresh run, is 25/26 (96%), so no tool was changed. Run 7's one failure (and the same one in runs 5 and 6) was cores_overrequest, which answered correctly ("None of your jobs in the last week asked for more cores than they used. All 14 jobs on Robertson used exactly the number of cores they requested") and then listed all 14 job IDs. The first rule, that a right answer names no job, was too strict, so the `not_regex` now fails only a job ID followed by "N cores" and then "used M" with M different from N (for example "Job 6108023 requested 72 cores and used 8"). Re-scored offline with that checker, without calling the model, run 7 is 26/26 (100%). The checker is narrower than before: it no longer fails an answer that names a job as an over-requester without giving core counts. Runs 5 and 6 were not re-scored with it.

### Other observations

The checker does not check the model's own arithmetic, and the model got some of it wrong: it called 10h 2m of 12h 40m "about 81%" of the limit (it is 79%) and 7h 2m of 7h 20m "about 94%" (96%). Those are the model's errors, made from correct tool answers.

One habit is worth knowing about. The model often sends the `clusters` list and the `filters` object as JSON-encoded strings (`"[\"robertson\"]"`) rather than as an array and an object. The MCP SDK parses such a string before validation, so these calls worked, but a client or server that does not would turn them into argument errors.

## Limits

These results come from one model at temperature 0, one CI user whose jobs are uniform, and the CI data's three days. The tasks proved easier for the model than expected (92% before any tuning), so they show the descriptions are not misleading this model more than they show where its limits are. The evaluation also does not exercise how the server chooses its identity: `ci_server.py` builds the identity itself from the token's XDMoD username and never calls `identity_for` or reads a `token_file`, so `trusted_unix_user`, the token file checks and `UnixIdentity` are covered only by the unit tests and the live suite. Harder tasks, such as long date ranges that the 50-job and 100-row limits cut, or a user with jobs on several clusters, would be the next step.

## The Inspector check

`scripts/inspect.sh eval/site.toml --insecure` (see the top-level README) passed against the local XDMoD on 2026-11-25. It listed describe_xdmod and site_usage, since it runs without a token, and the describe_xdmod call returned text first with structured content. npm warns that Inspector 2.16.0 wants Node 24.22.1 or newer, but it ran on 24.2.0.
