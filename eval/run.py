"""Evaluate xdmod-mcp's tools with a model: a plain loop agent over an OpenAI-compatible endpoint.

For each task in a tasks file, it starts the server over stdio (eval/ci_server.py, against an
XDMoD with the CI reference data), offers the model the server's tools and instructions, and
lets it call tools until it answers or reaches the step limit. Each task is then checked
(see `check`), and its transcript is written to eval/out/<run>/<task>.json.

    .venv/bin/python eval/run.py --base-url https://llm.example.edu/v1 --model qwen3-32b \
        --tasks eval/tasks.yaml --insecure

The model key is read from --key-file at start and is sent only in the Authorization header of
requests to the model endpoint. A task that runs as the CI `usr` account gets a fresh XDMoD API
token, minted the way the live tests mint theirs, which reaches the server only through a pipe
it inherits (--token-fd), never its environment or command line. Both are redacted from
everything written or printed.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import contextvars
import importlib.util
import json
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_KEY_FILE = "~/.config/xdmod-mcp-eval/key"
MAX_STEPS = 10
TODAY = "2017-01-05"  # a few days after the CI reference data ends
IDENTITIES = ("none", "usr")

SYSTEM_PROMPT = (
    "You are the assistant in a research computing portal at {site}. You help researchers with "
    "questions about their own jobs and about how the site's clusters are used, with the XDMoD tools "
    "you have. Today's date is {today}. Use the tools rather than guessing, and if they cannot answer "
    "a question, say so plainly. Finish with a short, direct answer that gives the numbers, job IDs "
    "and dates that answer the question.\n\nThe XDMoD server's instructions:\n{instructions}"
)


# -- checking a transcript --------------------------------------------------------

_NUMBER = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?:\s*(k|thousand|million)\b)?", re.IGNORECASE)
_SCALE = {"k": 1e3, "thousand": 1e3, "million": 1e6}
_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september",
           "october", "november", "december"]


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).lower()


_MON = "(?:" + "|".join(f"{m}|{m[:3]}\\.?" for m in _MONTHS) + ")"
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
# A day before a month counts as a date only with a year after it or a full month name, and "may"
# only with a year, so "the 2 may differ" keeps its 2.
_FULL_MON = "(?:" + "|".join(m for m in _MONTHS if m != "may") + ")"
# Dates and times are not quantities: removed before numbers are read, so "2017-01-05" is not a 5.
_DATE_OR_TIME = re.compile(
    rf"\b\d{{4}}-\d{{2}}-\d{{2}}(?:[T ]\d{{1,2}}:\d{{2}}(?::\d{{2}})?)?"
    rf"|\b{_MON} {_DAY}(?:,? \d{{4}})?\b|\b{_DAY} (?:of )?(?:{_MON},? \d{{4}}|{_FULL_MON})\b"
    rf"|\b\d{{1,2}}/\d{{1,2}}/\d{{4}}\b|\b\d{{1,2}}:\d{{2}}(?::\d{{2}})?\b",
    re.IGNORECASE,
)


def numbers(text: str) -> list[float]:
    """The quantities in an answer: dates and times are skipped, and k, thousand and million scale."""
    found = []
    for digits, scale in _NUMBER.findall(_DATE_OR_TIME.sub(" ", text)):
        try:
            value = float(digits.replace(",", ""))
        except ValueError:
            continue
        found.append(value * _SCALE.get(scale.lower(), 1) if scale else value)
    return found


def _date_pattern(day: str) -> str:
    d = date.fromisoformat(day)
    month = _MONTHS[d.month - 1]
    mon = f"(?:{month}|{month[:3]}\\.?)"
    nth = f"0?{d.day}(?:st|nd|rd|th)?"
    return "|".join([
        re.escape(day),
        f"{mon} {nth},? {d.year}",
        f"{nth} (?:of )?{mon},? {d.year}",
        f"0?{d.month}/0?{d.day}/{d.year}",
    ])


# Freshness is the last loaded day stated as such, near words that say so, not just any mention
# of the date (which many prompts contain).
_FRESH_WORDS = re.compile(r"\b(?:data|loaded|through|as of|up to|latest|current|until|recent|freshness)\b", re.IGNORECASE)
# "through", "until" and "up to" right after a date join a range ("December 30 through January 1").
_RANGE_WORDS = {"through", "until", "up to"}
_ENDS_WITH_DATE = re.compile(rf"(?:{_DATE_OR_TIME.pattern})\W*$", re.IGNORECASE)


def _states_freshness(answer: str, day: str) -> bool:
    target = re.compile(rf"\W+(?:\w+\W+){{0,4}}?(?:{_date_pattern(day)})", re.IGNORECASE)
    for word in _FRESH_WORDS.finditer(answer):
        if word.group(0).lower() in _RANGE_WORDS and _ENDS_WITH_DATE.search(answer[:word.start()]):
            continue
        if target.match(answer, word.end()):
            return True
    return False


def _fact(fact, answer: str) -> str | None:
    """None when the fact holds, else why not."""
    text = _norm(answer)
    if isinstance(fact, str):
        return None if _norm(fact) in text else f"answer lacks '{fact}'"
    if "any" in fact:
        return None if any(_norm(f) in text for f in fact["any"]) else f"answer has none of {fact['any']}"
    if "none" in fact:
        bad = [f for f in fact["none"] if _norm(f) in text]
        return f"answer says {bad}, which it must not" if bad else None
    if "not_regex" in fact:
        found = re.search(fact["not_regex"], answer, re.IGNORECASE)
        return f"answer says '{found.group(0)}', which it must not" if found else None
    if "regex" in fact:
        return None if re.search(fact["regex"], answer, re.IGNORECASE) else f"answer does not match /{fact['regex']}/"
    if "number" in fact:
        want = float(fact["number"])
        tol = float(fact["tol"]) if "tol" in fact else abs(want) * float(fact.get("rel", 0.01))
        return None if any(abs(n - want) <= tol for n in numbers(answer)) else f"answer lacks the number {fact['number']} (±{tol:g})"
    raise ValueError(f"unknown fact {fact!r}")


def check(task: dict, transcript: dict) -> dict:
    """Pass or fail a task's transcript, with every reason it failed.

    A task fails when there is no final answer, a required tool was never called successfully
    (`must_call`, where "a|b" accepts either), a forbidden tool was called at all
    (`must_not_call`), a tool error was not followed by a successful call of the same tool,
    a fact is missing from the answer (`facts`), or the answer does not state how recent the
    data is (`freshness`: the last loaded day, within a few words after "data", "through",
    "as of" and the like, where "through" does not join two dates)."""
    reasons = []
    answer = transcript.get("answer") or ""
    if transcript.get("stop") != "answer" or not answer.strip():
        reasons.append(f"no final answer ({transcript.get('stop')})")
    calls = transcript.get("tool_calls", [])
    succeeded = {c["name"] for c in calls if not c["is_error"]}
    for required in task.get("must_call", []):
        options = required.split("|")
        if not succeeded & set(options):
            reasons.append(f"did not call {' or '.join(options)} successfully")
    for forbidden in task.get("must_not_call", []):
        if any(c["name"] == forbidden for c in calls):
            reasons.append(f"called {forbidden}, which it must not")
    unrecovered = [
        c for i, c in enumerate(calls)
        if c["is_error"] and not any(later["name"] == c["name"] and not later["is_error"] for later in calls[i + 1:])
    ]
    for c in unrecovered:
        reasons.append(f"unrecovered tool error from {c['name']}: {c['text'][:200]}")
    for fact in task.get("facts", []):
        if (why := _fact(fact, answer)) is not None:
            reasons.append(why)
    if (day := task.get("freshness")) and not _states_freshness(answer, day):
        reasons.append(f"answer does not say the data is through {day} (freshness)")
    return {"passed": not reasons, "reasons": reasons, "unrecovered_errors": len(unrecovered)}


def redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


def redact_file(path: Path, secrets: list[str]) -> None:
    path.write_text(redact(path.read_text(errors="replace"), secrets))


# -- the model endpoint -------------------------------------------------------------

class ModelError(Exception):
    """The model endpoint failed; the message carries no key."""


class Endpoint:
    """An OpenAI-compatible chat completions endpoint. The key is used only in the header."""

    def __init__(self, base_url: str, model: str, key: str, secrets: list[str]):
        import httpx

        self.model = model
        self._secrets = secrets
        self._httpx = httpx
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=httpx.Timeout(300, connect=20),
                                       headers={"Authorization": f"Bearer {key}"})

    async def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        body = {"model": self.model, "messages": messages, "tools": tools, "tool_choice": "auto", "temperature": 0}
        for attempt in range(4):
            try:
                r = await self._http.post("/chat/completions", json=body)
            except self._httpx.HTTPError as e:
                problem = f"{type(e).__name__} calling the model endpoint: {redact(str(e), self._secrets)}"
            else:
                if r.status_code == 200:
                    return r.json()
                problem = f"the model endpoint returned HTTP {r.status_code}"
                if r.status_code not in (408, 429, 500, 502, 503, 504):
                    raise ModelError(problem)
            await asyncio.sleep(5 * (attempt + 1))
        raise ModelError(problem)

    async def close(self) -> None:
        await self._http.aclose()


def read_key(path: Path) -> str:
    st = path.stat()
    if st.st_mode & 0o077:
        raise SystemExit(f"{path} is readable by group or others; make it mode 600")
    key = path.read_text().strip()
    if not key:
        raise SystemExit(f"{path} is empty")
    return key


def mint_usr_token(probe_path: Path) -> str:
    """A fresh API token for the CI `usr` account, minted as tests/integration/conftest.py does.
    It revokes the account's previous token."""
    spec = importlib.util.spec_from_file_location("xdmod_probe_client", probe_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.api_token("usr")


# -- running a task ------------------------------------------------------------------

def _text(result) -> str:
    return "\n".join(getattr(part, "text", "") for part in result.content if getattr(part, "type", "") == "text")


def _strip_thinking(text: str | None) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()


_TASK_TOKEN_FD: contextvars.ContextVar[int | None] = contextvars.ContextVar("task_token_fd", default=None)


@contextlib.contextmanager
def _spawn_passing_token_fds():
    """For the whole run, make the SDK's stdio client pass the current task's token pipe, if
    it has one, to the server it spawns. The SDK has no option for extra descriptors, so its
    private process-creation helper is wrapped, once, and a renamed helper fails here rather
    than silently dropping the token. Tasks run concurrently; each reads its own pipe from a
    context variable, so no task's server inherits another task's pipe."""
    import anyio
    import mcp.client.stdio as stdio

    if not hasattr(stdio, "_create_platform_compatible_process"):
        raise RuntimeError("this mcp SDK version has no _create_platform_compatible_process; update _spawn_passing_token_fds")
    original = stdio._create_platform_compatible_process

    async def spawn(command, args, env=None, errlog=sys.stderr, cwd=None):
        fd = _TASK_TOKEN_FD.get()
        return await anyio.open_process([command, *args], env=env, stderr=errlog, cwd=cwd,
                                        start_new_session=True, pass_fds=() if fd is None else (fd,))

    stdio._create_platform_compatible_process = spawn
    try:
        yield
    finally:
        stdio._create_platform_compatible_process = original


@contextlib.contextmanager
def _token_fd_for(token: str | None):
    """Yield our end of a socketpair holding the token, set as this task's token pipe, or None."""
    if token is None:
        yield None
        return
    import socket

    host, server_end = socket.socketpair()  # the server accepts only a socket, as Node makes
    try:
        host.sendall((token + "\n").encode())
        host.shutdown(socket.SHUT_WR)
    finally:
        host.close()
    r = server_end.detach()
    reset = _TASK_TOKEN_FD.set(r)
    try:
        yield r
    finally:
        _TASK_TOKEN_FD.reset(reset)
        os.close(r)


async def run_task(task: dict, args, endpoint: Endpoint, token: str | None, secrets: list[str], out: Path) -> dict:
    with _token_fd_for(token if task["identity"] == "usr" else None) as token_fd:
        return await _run_task(task, args, endpoint, token_fd, secrets, out)


async def _run_task(task: dict, args, endpoint: Endpoint, token_fd: int | None, secrets: list[str], out: Path) -> dict:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    server_args = [str(HERE / "ci_server.py"), "--config", str(args.config), "--today", TODAY]
    if args.insecure:
        server_args.append("--insecure")
    if token_fd is not None:
        server_args += ["--token-fd", str(token_fd)]
    params = StdioServerParameters(command=sys.executable, args=server_args, env={"TZ": "UTC"}, cwd=str(REPO))

    record = {"task": task["id"], "identity": task["identity"], "model": endpoint.model, "prompt": task["prompt"],
              "messages": [], "tool_calls": [], "answer": None, "stop": None, "error": None,
              "steps": 0, "tokens_in": 0, "tokens_out": 0}
    began = time.monotonic()
    with open(out / f"{task['id']}.server.log", "w") as errlog:
        try:
            async with stdio_client(params, errlog=errlog) as (read, write):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    listed = (await session.list_tools()).tools
                    tools = [{"type": "function", "function": {"name": t.name, "description": t.description or "",
                                                               "parameters": t.input_schema}} for t in listed]
                    record["tools_offered"] = [t.name for t in listed]
                    messages = [
                        {"role": "system", "content": SYSTEM_PROMPT.format(
                            site="the CI XDMoD site", today=TODAY, instructions=init.instructions or "")},
                        {"role": "user", "content": task["prompt"]},
                    ]
                    for step in range(MAX_STEPS):
                        record["steps"] = step + 1
                        reply = await endpoint.chat(messages, tools)
                        usage = reply.get("usage") or {}
                        record["tokens_in"] += usage.get("prompt_tokens", 0)
                        record["tokens_out"] += usage.get("completion_tokens", 0)
                        message = reply["choices"][0]["message"]
                        calls = message.get("tool_calls") or []
                        messages.append({"role": "assistant", "content": message.get("content"),
                                         **({"tool_calls": calls} if calls else {})})
                        if not calls:
                            record["answer"] = _strip_thinking(message.get("content"))
                            record["stop"] = "answer"
                            break
                        for call in calls:
                            name = call["function"]["name"]
                            try:
                                arguments = json.loads(call["function"].get("arguments") or "{}")
                                result = await session.call_tool(name, arguments, read_timeout_seconds=600)
                                text, is_error = redact(_text(result), secrets), bool(result.is_error)
                            except json.JSONDecodeError:
                                arguments, text, is_error = call["function"].get("arguments"), "the arguments were not valid JSON", True
                            except Exception as e:  # an MCP error, such as an unknown tool
                                text, is_error = redact(f"{type(e).__name__}: {e}", secrets), True
                            record["tool_calls"].append({"name": name, "arguments": arguments, "is_error": is_error, "text": text})
                            messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": text})
                    else:
                        record["stop"] = "max_steps"
                    record["messages"] = messages
        except ModelError as e:
            record["stop"], record["error"] = "error", str(e)
        except Exception as e:
            record["stop"], record["error"] = "error", redact(f"{type(e).__name__}: {e}", secrets)
    # The server's stderr is written as it runs; redact it once the server has exited.
    redact_file(out / f"{task['id']}.server.log", secrets)
    record["wall_seconds"] = round(time.monotonic() - began, 1)
    record["check"] = check(task, record)
    (out / f"{task['id']}.json").write_text(redact(json.dumps(record, indent=1, default=str), secrets))
    return record


def load_tasks(path: Path, only: list[str] | None) -> list[dict]:
    import yaml

    tasks = yaml.safe_load(path.read_text())["tasks"]
    ids = [t["id"] for t in tasks]
    if len(ids) != len(set(ids)):
        raise SystemExit(f"{path} has duplicate task ids")
    for t in tasks:
        if t.get("identity") not in IDENTITIES:
            raise SystemExit(f"task {t['id']}: identity must be one of {IDENTITIES}")
    return [t for t in tasks if not only or t["id"] in only]


def summarize(records: list[dict], secrets: list[str]) -> str:
    lines = [f"{'task':<26} {'as':<5} {'result':<6} {'calls':>5} {'errs':>4} {'tok in':>8} {'tok out':>7} {'secs':>6}  reason"]
    for r in records:
        c = r["check"]
        errors = sum(1 for call in r["tool_calls"] if call["is_error"])
        reason = "" if c["passed"] else "; ".join(c["reasons"])[:110]
        lines.append(f"{r['task']:<26} {r['identity']:<5} {'pass' if c['passed'] else 'FAIL':<6} {len(r['tool_calls']):>5} "
                     f"{errors:>4} {r['tokens_in']:>8} {r['tokens_out']:>7} {r['wall_seconds']:>6}  {reason}")
    passed = sum(r["check"]["passed"] for r in records)
    unrecovered = sum(r["check"]["unrecovered_errors"] for r in records)
    lines.append(f"\n{passed}/{len(records)} passed ({100 * passed / max(len(records), 1):.0f}%); "
                 f"{unrecovered} unrecovered tool errors; "
                 f"{sum(r['tokens_in'] for r in records)} tokens in, {sum(r['tokens_out'] for r in records)} out")
    return redact("\n".join(lines), secrets)


async def main_async(args) -> int:
    tasks = load_tasks(args.tasks, args.only)
    key = read_key(Path(args.key_file).expanduser())
    secrets = [key]
    token = None
    if any(t["identity"] == "usr" for t in tasks):
        if not args.probe:
            raise SystemExit("tasks run as usr need --probe, the helper that mints the CI usr account's token")
        token = mint_usr_token(Path(args.probe).expanduser())
        secrets.append(token)
    run = args.run or datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + args.tasks.stem
    out = HERE / "out" / run
    out.mkdir(parents=True, exist_ok=True)
    endpoint = Endpoint(args.base_url, args.model, key, secrets)
    gate = asyncio.Semaphore(args.jobs)

    async def one(task):
        async with gate:
            record = await run_task(task, args, endpoint, token, secrets, out)
            mark = "pass" if record["check"]["passed"] else "FAIL"
            print(f"{mark} {task['id']} ({record['wall_seconds']} s)", file=sys.stderr, flush=True)
            return record

    try:
        with _spawn_passing_token_fds():
            records = await asyncio.gather(*(one(t) for t in tasks))
    finally:
        await endpoint.close()
    table = summarize(records, secrets)
    (out / "summary.txt").write_text(table + "\n")
    print(table)
    print(f"\ntranscripts: {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eval/run.py")
    parser.add_argument("--tasks", type=Path, default=HERE / "tasks.yaml")
    parser.add_argument("--only", nargs="*", help="run only these task ids")
    parser.add_argument("--base-url", required=True, help="the OpenAI-compatible endpoint, such as https://llm.example.edu/v1")
    parser.add_argument("--model", required=True, help="the model name the endpoint serves")
    parser.add_argument("--key-file", default=DEFAULT_KEY_FILE)
    parser.add_argument("--config", type=Path, default=HERE / "site.toml", help="the site file for the server")
    parser.add_argument("--insecure", action="store_true", help="the XDMoD has a self-signed certificate")
    parser.add_argument("--probe", help="the helper that mints CI account tokens, needed by tasks run as usr")
    parser.add_argument("--run", help="name of the output directory under eval/out")
    parser.add_argument("--jobs", type=int, default=4, help="tasks run at once")
    args = parser.parse_args(argv)
    try:
        return asyncio.run(main_async(args))
    except ModelError as e:
        print(f"run.py: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
