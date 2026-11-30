from datetime import datetime, timezone
import pytest

from xdmod_mcp.answers import Job


def test_job_from_row_converts_xdmod_strings():
    job = Job.from_row({"Local Job Id": "2309582", "Resource": "Frearson", "Exit State": "TIMEOUT",
                        "End Time (Timestamp)": "1483228800", "Cores": "16", "Wall Time": "3600"})
    assert job.job_id == "2309582" and job.cores == 16 and job.wall_seconds == 3600
    assert job.ended == datetime(2017, 1, 1, tzinfo=timezone.utc)


def test_job_from_row_leaves_missing_values_empty_and_gives_memory_in_bytes():
    job = Job.from_row({"Local Job Id": "1", "Cores": "", "Memory Used": "2", "Requested memory": "4096", "Wait Time": "-1"})
    assert job.cores is None and job.wait_seconds is None and job.started is None and job.queue is None
    assert job.memory_used == 2048 and job.requested_memory == 4096


def _perf(**row):
    from xdmod_mcp.answers import JobPerformance

    return JobPerformance.from_row(row)


def test_cpu_values_above_one_and_a_half_are_percents():
    p = _perf(**{"CPU User": "93", "CPU System": "4", "CPU Idle": "3"})
    assert (p.cpu_user, p.cpu_system, p.cpu_idle) == (pytest.approx(0.93), pytest.approx(0.04), pytest.approx(0.03))


def test_cpu_values_of_at_most_one_and_a_half_are_fractions_even_when_they_do_not_add_up():
    p = _perf(**{"CPU User": "0.55", "CPU System": "0.05", "CPU Idle": "0.2"})
    assert (p.cpu_user, p.cpu_system, p.cpu_idle) == (pytest.approx(0.55), pytest.approx(0.05), pytest.approx(0.2))


def test_a_single_percent_cpu_field_reads_as_a_percent():
    p = _perf(**{"CPU User": "40"})
    assert p.cpu_user == pytest.approx(0.4) and p.cpu_system is None and p.cpu_idle is None


def test_one_percent_value_makes_every_cpu_value_of_the_row_a_percent():
    p = _perf(**{"CPU User": "40", "CPU System": "1", "CPU Idle": "59"})
    assert (p.cpu_user, p.cpu_system, p.cpu_idle) == (pytest.approx(0.4), pytest.approx(0.01), pytest.approx(0.59))


def test_gpu_use_is_always_a_percent():
    assert _perf(**{"Average GPU utilization": "0.8"}).gpu_utilization == pytest.approx(0.008)
    assert _perf(**{"Average GPU utilization": "0"}).gpu_utilization == 0
    assert _perf(**{"Average GPU utilization": "75"}).gpu_utilization == pytest.approx(0.75)
    assert _perf(**{"Average GPU utilization": ""}).gpu_utilization is None
