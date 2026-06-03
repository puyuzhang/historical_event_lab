from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any


SIGNAL_WINDOWS = [1, 3, 5, 10, 20, 60, 120]
SUMMARY_WINDOWS = [1, 5, 20, 60, 120]

SUMMARY_COLUMNS = [
    "asset_code",
    "asset_name",
    "event_theme",
    "signal_direction",
    "event_count",
    "valid_signal_count_1d",
    "valid_signal_count_5d",
    "valid_signal_count_20d",
    "valid_signal_count_60d",
    "valid_signal_count_120d",
    "hit_count_1d",
    "hit_count_5d",
    "hit_count_20d",
    "hit_count_60d",
    "hit_count_120d",
    "hit_rate_1d",
    "hit_rate_5d",
    "hit_rate_20d",
    "hit_rate_60d",
    "hit_rate_120d",
    "avg_return_1d",
    "avg_return_5d",
    "avg_return_20d",
    "avg_return_60d",
    "avg_return_120d",
    "median_return_1d",
    "median_return_5d",
    "median_return_20d",
    "median_return_60d",
    "median_return_120d",
    "avg_max_drawdown_120d",
]


def return_direction(value: Any) -> str | None:
    number = _to_float(value)
    if number is None:
        return None
    if number > 0:
        return "positive"
    if number < 0:
        return "negative"
    return "zero"


def signal_hit(signal_direction: Any, return_value: Any) -> bool | None:
    direction = str(signal_direction or "").strip().lower()
    number = _to_float(return_value)
    if number is None or direction == "uncertain":
        return None
    if direction == "bullish":
        return number > 0
    if direction == "bearish":
        return number < 0
    return None


def add_signal_fields(flat_row: dict[str, Any]) -> dict[str, Any]:
    output = dict(flat_row)
    signal_direction_value = output.get("signal_direction")
    for window in SIGNAL_WINDOWS:
        value = output.get(f"return_{window}d")
        output[f"return_direction_{window}d"] = return_direction(value)
    for window in SIGNAL_WINDOWS:
        value = output.get(f"return_{window}d")
        hit = signal_hit(signal_direction_value, value)
        output[f"signal_hit_{window}d"] = _hit_to_csv_value(hit)
    return output


def build_signal_performance_summary(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    for event in events:
        asset = event.get("asset") or {}
        signal = event.get("signal") or {}
        key = (
            str(asset.get("asset_code") or ""),
            str(asset.get("asset_name") or ""),
            str(event.get("event_theme") or ""),
            str(signal.get("direction") or ""),
        )
        groups.setdefault(key, []).append(event)

    rows: list[dict[str, Any]] = []
    for key in sorted(groups.keys()):
        asset_code, asset_name, event_theme, signal_direction_value = key
        group_events = groups[key]
        row: dict[str, Any] = {
            "asset_code": asset_code,
            "asset_name": asset_name,
            "event_theme": event_theme,
            "signal_direction": signal_direction_value,
            "event_count": len(group_events),
        }
        for window in SUMMARY_WINDOWS:
            hits = [
                signal_hit(signal_direction_value, (event.get("returns") or {}).get(f"return_{window}d"))
                for event in group_events
            ]
            valid_hits = [hit for hit in hits if hit is not None]
            hit_count = sum(1 for hit in valid_hits if hit)
            row[f"valid_signal_count_{window}d"] = len(valid_hits)
            row[f"hit_count_{window}d"] = hit_count
            row[f"hit_rate_{window}d"] = _round_number(
                hit_count / len(valid_hits)
                if valid_hits
                else None
            )
        for window in SUMMARY_WINDOWS:
            values = _return_values(group_events, window)
            row[f"avg_return_{window}d"] = _round_number(_average(values))
        for window in SUMMARY_WINDOWS:
            values = _return_values(group_events, window)
            row[f"median_return_{window}d"] = _round_number(median(values) if values else None)
        drawdowns = [
            value
            for event in group_events
            if (value := _to_float((event.get("returns") or {}).get("max_drawdown_120d"))) is not None
        ]
        row["avg_max_drawdown_120d"] = _round_number(_average(drawdowns))
        rows.append(row)
    return rows


def write_signal_performance_outputs(output_dir: Path, events: list[dict[str, Any]]) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    rows = build_signal_performance_summary(events)
    csv_path = output_dir / "signal_performance_summary.csv"
    json_path = output_dir / "signal_performance_summary.json"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    payload = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "group_by": ["asset_code", "asset_name", "event_theme", "signal_direction"],
        "summary_count": len(rows),
        "summaries": rows,
        "notes": [
            "uncertain signals are excluded from hit-rate calculation",
            "null returns are excluded from hit-rate and return statistics for that horizon",
            "hit_rate_Nd = hit_count_Nd / valid_signal_count_Nd",
        ],
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "signal_performance_summary_csv": str(csv_path),
        "signal_performance_summary_json": str(json_path),
    }


def _return_values(events: list[dict[str, Any]], window: int) -> list[float]:
    values: list[float] = []
    key = f"return_{window}d"
    for event in events:
        value = _to_float((event.get("returns") or {}).get(key))
        if value is not None:
            values.append(value)
    return values


def _average(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _round_number(value: float | None) -> float | None:
    if value is None:
        return None
    return round(value, 6)


def _hit_to_csv_value(value: bool | None) -> str | None:
    if value is None:
        return None
    return "true" if value else "false"
