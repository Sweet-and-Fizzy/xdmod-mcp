"""Chart payloads, built by the shared rules in xdmod-charts.

`build_chart` turns a `BuilderInput` (XDMoD's answers, already fetched and trimmed by the
adapter) into a `ChartPayload`. The rules are `xdmod_charts/rules/README.md`, vendored with
the schema and fixtures by `scripts/sync-xdmod-charts.sh`; the fixtures hold this module and
access-mcp's TypeScript builder to the same output.

Weeks are this producer's own: XDMoD has no week unit, so a weekly request carries XDMoD's
daily values and they are summed here into weeks starting Monday (rule 8).
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from importlib import resources

_CONTRACT = resources.files("xdmod_mcp").joinpath("xdmod_charts")

STATISTICS: dict[str, dict] = json.loads(_CONTRACT.joinpath("rules", "statistics.json").read_text())

ORDERED_DIMENSIONS = frozenset({"jobsize", "jobwalltime", "jobwaittime", "nodecount", "gpu_count"})
UNITS = ("Day", "Week", "Month", "Quarter", "Year")

WARNINGS = {
    "waiting-not-counted": (
        "XDMoD counts a job when it ends, so jobs still waiting or running aren't counted, "
        "and the last period may be incomplete."
    ),
    "not-comparable-across-resources": (
        "CPU hours don't allow for differences in per-core speed, so they aren't comparable across resources."
    ),
    "mean-of-jobs": "This is an average per job, so a few long jobs can pull it up.",
}


def measure_kind(statistic: str) -> str:
    """Rule 1: the table, then the prefix fallback for an id it doesn't list."""
    if statistic in STATISTICS:
        return STATISTICS[statistic]["kind"]
    return "total" if statistic.startswith("total_") or statistic.endswith("_count") else "average"


def is_additive(statistic: str) -> bool:
    """Whether days of this statistic may be summed into weeks (rule 8)."""
    return bool(STATISTICS.get(statistic, {}).get("additive"))


# Periods. Dates are ISO strings throughout, as in the payload, so they compare as text.


def _d(s: str) -> date:
    return date.fromisoformat(s[:10])


def period_start(unit: str, s: str) -> str:
    d = _d(s)
    if unit == "Day":
        return d.isoformat()
    if unit == "Week":
        return (d - timedelta(days=d.weekday())).isoformat()
    if unit == "Month":
        return d.replace(day=1).isoformat()
    if unit == "Quarter":
        return d.replace(month=(d.month - 1) // 3 * 3 + 1, day=1).isoformat()
    return d.replace(month=1, day=1).isoformat()


def _next_start(unit: str, start: str) -> str:
    d = _d(start)
    if unit in ("Day", "Week"):
        return (d + timedelta(days=1 if unit == "Day" else 7)).isoformat()
    months = d.year * 12 + d.month - 1 + {"Month": 1, "Quarter": 3, "Year": 12}[unit]
    return date(months // 12, months % 12 + 1, 1).isoformat()


def period_end(unit: str, start: str) -> str:
    return (_d(_next_start(unit, start)) - timedelta(days=1)).isoformat()


def period_starts(unit: str, start: str, end: str) -> list[str]:
    out, cur = [], period_start(unit, start)
    while cur <= end[:10]:
        out.append(cur)
        cur = _next_start(unit, cur)
    return out


def effective_unit(requested: str | None, start: str, end: str) -> str:
    """Rule 2: the requested unit, else one chosen from the range."""
    if requested in UNITS:
        return requested
    s, e = _d(start), _d(end)
    months = (e.year - s.year) * 12 + (e.month - s.month) - (0 if e.day >= s.day else 1)
    return "Day" if months < 6 else "Month" if months < 120 else "Quarter"


def _day_before(s: str) -> str:
    return (_d(s) - timedelta(days=1)).isoformat()


# Text.

_BR_SENTENCE = re.compile(r"(?<![.!?:;,])\s*<br\s*/?>\s*", re.IGNORECASE)
_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]*>")
_ENTITIES = (("&nbsp;", " "), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'"), ("&amp;", "&"))
_RANK = re.compile(r"^[0-9]+\.\s+")


def plain_description(html: str) -> str:
    """Rule 10 (a) to (e), in that order."""
    text = _TAG.sub("", _BR.sub(" ", _BR_SENTENCE.sub(". ", html)))
    for entity, char in _ENTITIES:
        text = text.replace(entity, char)
    return " ".join(text.split())


def _strip_label(text: str, label: str) -> str:
    prefix = f"{label}:"
    if label and text.lower().startswith(prefix.lower()):
        return text[len(prefix) :].strip()
    return text


def _strip_rank(name: str) -> str:
    """XDMoD numbers ranked names ("1. cluster-a")."""
    return _RANK.sub("", name)


# The builder.


def build_chart(input: dict) -> dict:
    """A `BuilderInput` in, a `ChartPayload` out, by rules/README.md."""
    request, label, today = input["request"], input["label"], input["today"]
    statistic, group_by = request["statistic"], request["group_by"]
    kind = measure_kind(statistic)
    requested = {"start": request["start_date"], "end": request["end_date"]}
    measure = {
        "label": label,
        "description": _strip_label(plain_description(input["description"]), label),
        "kind": kind,
        "missing": "zero" if kind == "total" else "gap",
    }
    if statistic in STATISTICS:
        measure["unit"] = STATISTICS[statistic]["unit"]
    payload = {
        "version": 1,
        "realm": request["realm"],
        "statistic": statistic,
        "group_by": group_by,
        "dataset_type": request["dataset_type"],
        "requested": requested,
        "counted": dict(requested),
        "last_period_incomplete": False,
        "measure": measure,
        "dimension": {"name": group_by, "ordered": group_by in ORDERED_DIMENSIONS},
        "filters": {"notes": request["filters_notes"]},
        "data_through": None,
        "data_through_precision": None,
        "last_data_period_partial": False,
        "has_more": input["has_more"],
        # Rule 7: the adapter derived it (rule 11); a null passes through as given.
        "others_count": input["others_count"],
        "ranked_by": "value",
        "offset": request["offset"],
        "link": input["link"],
        "source": "XDMoD",
        "retrieved": today,
    }
    if input.get("time_zone"):
        payload["time_basis"] = {"zone": input["time_zone"]}
    # Rule 12: an instance is emitted only with an https url.
    instance = input.get("instance")
    if instance and instance["url"].startswith("https:"):
        payload["instance"] = instance
    resource_days = input.get("resource_days") if group_by == "resource" else None

    if request["dataset_type"] == "timeseries":
        _timeseries(payload, input, kind, resource_days)
    else:
        _aggregate(payload, input, kind, resource_days)
    payload["warnings"] = _warnings(payload)
    return payload


def _timeseries(payload: dict, input: dict, kind: str, resource_days: dict | None) -> None:
    request = input["request"]
    unit = effective_unit(request.get("unit"), request["start_date"], request["end_date"])
    end = request["end_date"]
    if unit == "Week":
        # Rule 8: only additive statistics are summed into weeks, and the fetch stops at today.
        if not is_additive(request["statistic"]):
            raise ValueError(
                f"weeks are only for statistics that add up across days; {request['statistic']} does not"
            )
        end = min(end[:10], input["today"])
    starts = period_starts(unit, request["start_date"], end)
    if not starts:
        raise ValueError(f"No periods between {request['start_date']} and {request['end_date']}")
    grid = set(starts)
    series = []
    for s in input.get("series") or []:
        values = _weeks_from_days(s["values"]) if unit == "Week" else s["values"]
        if not set(values) <= grid:
            raise ValueError(f"XDMoD periods don't match the {unit} grid")
        series.append({"name": _strip_rank(s["name"]), "points": [{"start": t, "value": values.get(t)} for t in starts]})
    payload["unit"] = unit
    payload["series"] = series
    payload["counted"] = {"start": starts[0], "end": period_end(unit, starts[-1])}

    with_data = [t for i, t in enumerate(starts) if any(s["points"][i]["value"] is not None for s in series)]
    if with_data:
        own = with_data[-1]
        probe = input.get("latest_data_day")
        # The series' own last period wins; the realm's latest day only sharpens it inside that period.
        from_probe = bool(probe) and own <= probe <= period_end(unit, own)
        payload["data_through"] = probe if from_probe else own
        payload["data_through_precision"] = "day" if unit == "Day" or from_probe else "period"
        payload["last_data_period_partial"] = starts[-1] > own or (from_probe and probe < period_end(unit, own))
    # Rule 5, and for weeks rule 8: a last week cut by today ends on or after today.
    payload["last_period_incomplete"] = payload["counted"]["end"] >= input["today"]
    _mark_early_series(payload, unit, kind, resource_days)


def _weeks_from_days(days: dict[str, float]) -> dict[str, float]:
    """XDMoD's daily values summed into weeks starting Monday. A week with no day stays missing."""
    weeks: dict[str, float] = {}
    for day in sorted(days):
        week = period_start("Week", day)
        weeks[week] = weeks.get(week, 0) + days[day]
    return weeks


def _mark_early_series(payload: dict, unit: str, kind: str, probed: dict | None) -> None:
    """Rule 4: what each series' trailing empty periods mean.

    `probed` is the per-resource last days, None when the series aren't resources or the probe failed.
    """
    if payload["data_through"] is None:
        return
    chart_period = period_start(unit, payload["data_through"])
    chart_end = payload["data_through"] if payload["data_through_precision"] == "day" else period_end(unit, chart_period)
    own_precision = "day" if unit == "Day" else "period"
    for s in payload["series"]:
        points = s["points"]
        last = max((i for i, p in enumerate(points) if p["value"] is not None), default=-1)
        if last == -1:
            continue
        own = points[last]["start"]
        day = probed["days"].get(s["name"]) if probed else None
        if probed and day and day >= own:
            # The resource has data through `day`: of a total, empty periods up to it are 0.
            if kind == "total":
                fill_to = period_start(unit, min(day, chart_end))
                for p in points[last + 1 :]:
                    if p["start"] <= fill_to:
                        p["value"] = 0
            if day < chart_end:
                s.update(data_through=day, data_through_precision="day", data_through_source="resource")
            continue
        if own >= chart_period:
            continue
        # Absent from a probe that covers the end of its last period, the resource has had
        # no data since; otherwise why it stops is unknown.
        resource = probed and not day and period_end(unit, own) >= _day_before(probed["since"])
        s.update(data_through=own, data_through_precision=own_precision, data_through_source="resource" if resource else "series")


def _aggregate(payload: dict, input: dict, kind: str, resource_days: dict | None) -> None:
    request = input["request"]
    categories = [{"name": _strip_rank(c["name"]), "value": c["value"]} for c in input.get("categories") or []]
    order = input.get("dimension_order") or []
    if order and payload["dimension"]["ordered"]:
        fill = (
            input.get("dimension_complete")
            and kind == "total"
            and categories
            and not input["has_more"]
            and request["offset"] == 0
            and not request["dimension_filtered"]
        )
        if fill:
            have = {c["name"] for c in categories}
            categories += [{"name": n, "value": 0} for n in order if n not in have]
        rank = {n: i for i, n in reversed(list(enumerate(order)))}
        categories.sort(key=lambda c: rank.get(c["name"], len(order)))  # stable: ties keep XDMoD's order
    payload["categories"] = categories

    end = request["end_date"][:10]
    payload["last_period_incomplete"] = end >= input["today"]
    probe = input.get("latest_data_day")
    if probe and probe < end:
        payload["data_through"] = probe
        payload["data_through_precision"] = "day"
    if resource_days:
        chart_end = payload["data_through"] or end
        for c in categories:
            day = resource_days["days"].get(c["name"])
            if day and request["start_date"][:10] <= day < chart_end:
                c.update(data_through=day, data_through_source="resource")


def _warnings(payload: dict) -> list[dict]:
    """Rule 9, in its order, in this server's words."""
    codes = []
    if payload["realm"] == "Jobs" and payload["last_period_incomplete"]:
        codes.append("waiting-not-counted")
    if payload["group_by"] == "resource" and payload["statistic"] in ("total_cpu_hours", "avg_cpu_hours"):
        codes.append("not-comparable-across-resources")
    if payload["statistic"].startswith("avg_"):
        codes.append("mean-of-jobs")
    return [{"code": c, "text": WARNINGS[c]} for c in codes]
