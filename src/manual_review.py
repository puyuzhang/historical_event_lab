from __future__ import annotations

import csv
from pathlib import Path
from typing import Any


MANUAL_REVIEW_COLUMNS = [
    "observation_id",
    "parent_event_id",
    "event_instance_id",
    "event_name",
    "event_theme",
    "first_trigger_date",
    "source",
    "url",
    "asset_code",
    "asset_name",
    "signal_direction",
    "signal_confidence",
    "mapping_confidence",
    "source_reliability_score",
    "event_importance_score",
    "review_reason",
    "priority_score",
]


def write_manual_review_queue(output_dir: Path, events: list[dict[str, Any]]) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    rows = build_manual_review_queue(events)
    path = output_dir / "manual_review_queue.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=MANUAL_REVIEW_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return {
        "manual_review_queue_csv": str(path),
        "manual_review_queue_count": str(len(rows)),
    }


def build_manual_review_queue(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parent_counts = _parent_event_counts(events)
    rows = [_manual_review_row(event, parent_counts) for event in events]
    rows.sort(
        key=lambda row: (
            -float(row.get("priority_score") or 0),
            str(row.get("first_trigger_date") or ""),
            str(row.get("asset_code") or ""),
        )
    )
    return rows


def _manual_review_row(event: dict[str, Any], parent_counts: dict[str, int]) -> dict[str, Any]:
    first_trigger = event.get("first_trigger") or {}
    asset = event.get("asset") or {}
    signal = event.get("signal") or {}
    audit = event.get("audit") or {}
    returns = event.get("returns") or {}
    parent_event_id = str(event.get("parent_event_id") or "")
    source_count = int(audit.get("source_count") or 0)
    return_20d = _to_float(returns.get("return_20d"))
    return_120d = _to_float(returns.get("return_120d"))
    signal_direction = str(signal.get("direction") or "")

    reasons: list[str] = []
    if source_count <= 1:
        reasons.append("source_count_is_1")
    if parent_counts.get(parent_event_id, 0) > 1:
        reasons.append("multi_asset_mapping")
    if return_20d is not None and abs(return_20d) >= 0.1:
        reasons.append("large_abs_return_20d")
    if return_120d is not None and abs(return_120d) >= 0.2:
        reasons.append("large_abs_return_120d")
    if signal_direction == "uncertain" and (
        (return_20d is not None and abs(return_20d) >= 0.08)
        or (return_120d is not None and abs(return_120d) >= 0.15)
    ):
        reasons.append("uncertain_signal_with_large_forward_return")
    if not str(first_trigger.get("url") or "").startswith("http"):
        reasons.append("source_url_needs_manual_verification")
    if _to_float(event.get("trigger_date_confidence")) is None or float(event.get("trigger_date_confidence") or 0) < 0.7:
        reasons.append("trigger_date_needs_manual_verification")
    if first_trigger.get("manual_check_required"):
        reasons.append("manual_check_required")

    priority_score = _priority_score(
        event=event,
        source_count=source_count,
        is_multi_asset=parent_counts.get(parent_event_id, 0) > 1,
        return_20d=return_20d,
        return_120d=return_120d,
        reasons=reasons,
    )

    return {
        "observation_id": event.get("observation_id"),
        "parent_event_id": parent_event_id,
        "event_instance_id": event.get("event_instance_id"),
        "event_name": event.get("event_name"),
        "event_theme": event.get("event_theme"),
        "first_trigger_date": first_trigger.get("date"),
        "source": first_trigger.get("source"),
        "url": first_trigger.get("url"),
        "asset_code": asset.get("asset_code"),
        "asset_name": asset.get("asset_name"),
        "signal_direction": signal_direction,
        "signal_confidence": signal.get("confidence"),
        "mapping_confidence": event.get("mapping_confidence"),
        "source_reliability_score": event.get("source_reliability_score"),
        "event_importance_score": event.get("event_importance_score"),
        "review_reason": ";".join(reasons),
        "priority_score": priority_score,
    }


def _priority_score(
    event: dict[str, Any],
    source_count: int,
    is_multi_asset: bool,
    return_20d: float | None,
    return_120d: float | None,
    reasons: list[str],
) -> float:
    score = 10.0
    if source_count <= 1:
        score += 20.0
    if is_multi_asset:
        score += 15.0
    if return_20d is not None:
        score += min(abs(return_20d) * 100.0, 25.0)
    if return_120d is not None:
        score += min(abs(return_120d) * 100.0, 25.0)
    if "uncertain_signal_with_large_forward_return" in reasons:
        score += 15.0
    if "trigger_date_needs_manual_verification" in reasons or "source_url_needs_manual_verification" in reasons:
        score += 10.0
    score += float(event.get("event_importance_score") or 0) * 20.0
    score += (1.0 - float(event.get("source_reliability_score") or 0)) * 10.0
    return round(min(score, 100.0), 3)


def _parent_event_counts(events: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for event in events:
        parent_event_id = str(event.get("parent_event_id") or "")
        counts[parent_event_id] = counts.get(parent_event_id, 0) + 1
    return counts


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
