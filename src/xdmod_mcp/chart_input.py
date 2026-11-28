"""The jsonstore adapter: XDMoD's `get_data` answers (format=jsonstore) to a `BuilderInput` (rule 11).

An aggregate answer's records are keyed by the dimension's name, as {"queue": "cpu", "job_count": "21"}.
A timeseries answer has wide rows, {"day": "2026-11-02", "dimension_column_0": "3", ...}, and
`columns[]` names each one: the column whose `dataIndex` is `dimension_column_0` has the header
"[hpc] Number of Jobs Ended". Values come as strings, and a row leaves out a column with no value.

XDMoD is never asked for more groups than fit: the usage tools rank the groups over the range
first and fetch periods for the top `MAX_SERIES`, so the adapter has no "All N Others" entries or
gap connectors to drop, and `others_count` is always known.
"""

from __future__ import annotations

import json

from xdmod_mcp.charts import _CONTRACT, measure_kind

# The timeseries series limit is the palette size, so each series keeps its own colour.
MAX_SERIES = len(json.loads(_CONTRACT.joinpath("rules", "palette.json").read_text())["light"])


def number(raw) -> float | None:
    """A value as XDMoD writes it, such as "1,234.5"; None when it is empty or not a number."""
    if raw is None or raw == "":
        return None
    try:
        return float(str(raw).replace(",", ""))
    except ValueError:
        return None


def aggregate_values(records: list[dict], dimension: str, statistic: str) -> list[tuple[str, float | None]]:
    """Each group's name and value, in XDMoD's order. An empty answer's lone
    {"Message": "Dataset is empty"} record has no group and is left out."""
    return [(str(r[dimension]), number(r.get(statistic))) for r in records if r.get(dimension) is not None]


def _series_name(header: str) -> str:
    """"[gpu [a100]] Number of Jobs Ended" -> "gpu [a100]": the name runs to the last "] ",
    since a statistic label has no brackets but a name may."""
    return header[1 : header.rindex("] ")]


def timeseries_values(data: dict) -> dict[str, dict[str, float]]:
    """Each series' values by period start, the series in XDMoD's column order. A period with
    no value is left out. A period given twice for one series is an error (rule 2)."""
    columns = data.get("columns") or []
    names = {c["dataIndex"]: _series_name(c["header"]) for c in columns if str(c.get("header", "")).startswith("[")}
    period_key = next((c["dataIndex"] for c in columns if c.get("dataIndex") in ("day", "month")), None)
    out: dict[str, dict[str, float]] = {name: {} for name in names.values()}
    if period_key is None:
        return {}
    for record in data.get("records") or []:
        period = str(record[period_key])
        if len(period) == 7:  # a month comes as "2026-11"
            period += "-01"
        for index, name in names.items():
            value = number(record.get(index))
            if value is None:
                continue
            if period in out[name]:
                raise ValueError(f"XDMoD sent two values for {period} in {name}")
            out[name][period] = value
    return out


def period_values(values: dict[str, float], periods: list[str], statistic: str) -> list[float | None]:
    """The values at each period, as the text gives them: a total's empty period is 0,
    an average's is unknown (rule 1)."""
    empty = 0 if measure_kind(statistic) == "total" else None
    return [values.get(p, empty) for p in periods]


def to_builder_input(
    *, realm: str, statistic: str, dimension: str, unit: str | None, start: str, end: str,
    label: str, description: str, today: str, filters_notes: list[str], dimension_filtered: bool,
    others_count: int, link: str | None, instance: dict | None, time_zone: str | None,
    series: dict[str, dict[str, float]] | None = None, categories: list[tuple[str, float | None]] | None = None,
) -> dict:
    """A BuilderInput for a timeseries (`series`, with `unit`) or an aggregate (`categories`).
    The groups are already ranked and cut; `others_count` is how many were left out.
    For a week, `series` holds daily values and the builder sums them."""
    timeseries = series is not None
    request = {
        "realm": realm, "statistic": statistic, "group_by": dimension,
        "dataset_type": "timeseries" if timeseries else "aggregate",
        "start_date": start, "end_date": end, "filters_notes": filters_notes,
        "dimension_filtered": dimension_filtered, "offset": 0,
        "limit": len(series) if timeseries else len(categories or []),
    }
    out = {
        "request": request, "label": label, "description": description, "today": today,
        "others_count": others_count, "has_more": others_count > 0,
        "latest_data_day": None, "resource_days": None,
        "link": link, "time_zone": time_zone, "instance": instance,
    }
    if timeseries:
        request["unit"] = unit
        # Rule 11: a timeseries drops series with no values.
        out["series"] = [{"name": name, "values": values} for name, values in series.items() if values]
    else:
        out["categories"] = [{"name": name, "value": value} for name, value in categories or []]
    return out
