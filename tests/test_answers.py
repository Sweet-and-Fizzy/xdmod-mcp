from datetime import datetime, timezone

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
