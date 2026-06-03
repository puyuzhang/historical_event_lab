from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

try:
    from .signal_performance import add_signal_fields
except ImportError:  # Allows direct script execution from src/.
    from signal_performance import add_signal_fields


CSV_COLUMNS = [
    "event_id",
    "observation_id",
    "event_instance_id",
    "parent_event_id",
    "asset_impact_id",
    "market_scope",
    "event_theme",
    "event_name",
    "first_trigger_date",
    "first_trigger_title",
    "first_trigger_source",
    "first_trigger_url",
    "asset_name",
    "asset_region",
    "asset_market",
    "asset_code",
    "exchange",
    "entry_rule",
    "signal_direction",
    "signal_confidence",
    "event_importance_score",
    "source_reliability_score",
    "trigger_date_confidence",
    "mapping_confidence",
    "production_ready",
    "entry_date",
    "entry_price",
    "return_1d",
    "return_3d",
    "return_5d",
    "return_10d",
    "return_20d",
    "return_60d",
    "return_120d",
    "return_direction_1d",
    "return_direction_3d",
    "return_direction_5d",
    "return_direction_10d",
    "return_direction_20d",
    "return_direction_60d",
    "return_direction_120d",
    "signal_hit_1d",
    "signal_hit_3d",
    "signal_hit_5d",
    "signal_hit_10d",
    "signal_hit_20d",
    "signal_hit_60d",
    "signal_hit_120d",
    "max_return_120d",
    "max_drawdown_120d",
    "news_verified",
    "price_verified",
    "manual_check_required",
    "data_source",
    "notes",
]


def write_csv_export(output_dir: Path, events: list[dict[str, Any]]) -> str:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "historical_event_knowledge_base.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for event in events:
            writer.writerow(flatten_event(event))
    return str(path)


def flatten_event(event: dict[str, Any]) -> dict[str, Any]:
    first_trigger = event.get("first_trigger") or {}
    asset = event.get("asset") or {}
    signal = event.get("signal") or {}
    price_data = event.get("price_data") or {}
    returns = event.get("returns") or {}
    audit = event.get("audit") or {}
    row = {
        "event_id": event.get("event_id"),
        "observation_id": event.get("observation_id"),
        "event_instance_id": event.get("event_instance_id"),
        "parent_event_id": event.get("parent_event_id"),
        "asset_impact_id": event.get("asset_impact_id"),
        "market_scope": event.get("market_scope"),
        "event_theme": event.get("event_theme"),
        "event_name": event.get("event_name"),
        "first_trigger_date": first_trigger.get("date"),
        "first_trigger_title": first_trigger.get("title"),
        "first_trigger_source": first_trigger.get("source"),
        "first_trigger_url": first_trigger.get("url"),
        "asset_name": asset.get("asset_name"),
        "asset_region": asset.get("asset_region"),
        "asset_market": asset.get("asset_market"),
        "asset_code": asset.get("asset_code"),
        "exchange": asset.get("exchange"),
        "entry_rule": price_data.get("entry_rule"),
        "signal_direction": signal.get("direction"),
        "signal_confidence": signal.get("confidence"),
        "event_importance_score": event.get("event_importance_score"),
        "source_reliability_score": event.get("source_reliability_score"),
        "trigger_date_confidence": event.get("trigger_date_confidence"),
        "mapping_confidence": event.get("mapping_confidence"),
        "production_ready": event.get("production_ready"),
        "entry_date": price_data.get("entry_date"),
        "entry_price": price_data.get("entry_price"),
        "return_1d": returns.get("return_1d"),
        "return_3d": returns.get("return_3d"),
        "return_5d": returns.get("return_5d"),
        "return_10d": returns.get("return_10d"),
        "return_20d": returns.get("return_20d"),
        "return_60d": returns.get("return_60d"),
        "return_120d": returns.get("return_120d"),
        "max_return_120d": returns.get("max_return_120d"),
        "max_drawdown_120d": returns.get("max_drawdown_120d"),
        "news_verified": audit.get("news_verified"),
        "price_verified": audit.get("price_verified"),
        "manual_check_required": first_trigger.get("manual_check_required"),
        "data_source": price_data.get("source"),
        "notes": audit.get("notes"),
    }
    return add_signal_fields(row)


def validate_csv_columns(csv_path: Path) -> tuple[bool, list[str]]:
    if not csv_path.exists():
        return False, [f"CSV export missing: {csv_path}"]
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, [])
    if header != CSV_COLUMNS:
        return False, [f"CSV header mismatch. Expected {CSV_COLUMNS}; got {header}"]
    return True, []
