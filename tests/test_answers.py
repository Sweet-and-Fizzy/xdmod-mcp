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


def test_cpu_values_that_sum_to_a_hundred_are_percents():
    p = _perf(**{"CPU User": "93", "CPU System": "4", "CPU Idle": "3", "Average GPU utilization": "50"})
    assert (p.cpu_user, p.cpu_system, p.cpu_idle) == (pytest.approx(0.93), pytest.approx(0.04), pytest.approx(0.03))
    assert p.gpu_utilization == pytest.approx(0.5)


def test_cpu_values_that_sum_to_one_are_fractions():
    p = _perf(**{"CPU User": "0.93", "CPU System": "0.04", "CPU Idle": "0.03", "Average GPU utilization": "0.5"})
    assert (p.cpu_user, p.cpu_system, p.cpu_idle) == (pytest.approx(0.93), pytest.approx(0.04), pytest.approx(0.03))
    assert p.gpu_utilization == pytest.approx(0.5)


def test_cpu_values_of_an_unrecognized_scale_are_not_recorded():
    p = _perf(**{"CPU User": "40", "CPU System": "4", "CPU Idle": "3", "Average GPU utilization": "2"})
    assert p.cpu_user is None and p.cpu_system is None and p.cpu_idle is None
    assert p.gpu_utilization == pytest.approx(0.02)


def test_a_gpu_value_of_one_is_one_percent_on_a_percent_row_and_all_of_it_on_a_fraction_row():
    assert _perf(**{"CPU User": "50", "CPU Idle": "50", "Average GPU utilization": "1"}).gpu_utilization == pytest.approx(0.01)
    assert _perf(**{"CPU User": "0.5", "CPU Idle": "0.5", "Average GPU utilization": "1"}).gpu_utilization == 1.0
