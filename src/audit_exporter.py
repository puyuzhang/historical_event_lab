from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .price_loader import normalize_bar, parse_date, safe_float
except ImportError:  # Allows direct script execution from src/.
    from price_loader import normalize_bar, parse_date, safe_float


PRICE_AUDIT_COLUMNS = [
    "asset_code",
    "asset_name",
    "file_path",
    "first_date",
    "last_date",
    "row_count",
    "duplicate_date_count",
    "missing_open_count",
    "missing_close_count",
    "missing_high_low_count",
    "missing_volume_count",
    "suspected_price_anomalies",
    "data_source",
    "audit_passed",
]

RETURN_AUDIT_COLUMNS = [
    "event_id",
    "observation_id",
    "event_instance_id",
    "parent_event_id",
    "asset_impact_id",
    "asset_code",
    "first_trigger_date",
    "entry_date",
    "entry_price",
    "close_1d",
    "close_3d",
    "close_5d",
    "close_10d",
    "close_20d",
    "close_60d",
    "close_120d",
    "return_1d",
    "return_3d",
    "return_5d",
    "return_10d",
    "return_20d",
    "return_60d",
    "return_120d",
]

RETURN_WINDOWS = [1, 3, 5, 10, 20, 60, 120]


def write_audit_outputs(
    output_dir: Path,
    events: list[dict[str, Any]],
    config: Any,
    raw_prices_dir: Path,
) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    price_rows = build_price_data_audit(config, raw_prices_dir)
    return_rows = build_return_calculation_audit(events, config, raw_prices_dir)

    price_csv_path = output_dir / "price_data_audit_report.csv"
    price_json_path = output_dir / "price_data_audit_report.json"
    return_csv_path = output_dir / "return_calculation_audit.csv"

    _write_csv(price_csv_path, PRICE_AUDIT_COLUMNS, (_flatten_price_audit_row(row) for row in price_rows))
    price_json_payload = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "market_scope": config.market_scope,
        "audit_count": len(price_rows),
        "audits": price_rows,
    }
    price_json_path.write_text(json.dumps(price_json_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_csv(return_csv_path, RETURN_AUDIT_COLUMNS, return_rows)

    return {
        "price_data_audit_report_csv": str(price_csv_path),
        "price_data_audit_report_json": str(price_json_path),
        "return_calculation_audit_csv": str(return_csv_path),
    }


def build_price_data_audit(config: Any, raw_prices_dir: Path) -> list[dict[str, Any]]:
    source_manifest = _load_source_manifest(raw_prices_dir / "ashare_price_source_manifest.json")
    rows: list[dict[str, Any]] = []
    for asset_id, asset in config.assets.items():
        local_name = asset.local_csv_name or f"{asset.asset_code}.csv"
        path = raw_prices_dir / Path(local_name).name
        raw_rows = _read_raw_csv_rows(path)
        normalized_bars = [bar for row in raw_rows if (bar := normalize_bar(row)) is not None]
        sorted_bars = sorted(normalized_bars, key=lambda item: str(item.get("date")))

        date_values = [str(bar.get("date")) for bar in sorted_bars if bar.get("date")]
        duplicate_date_count = len(date_values) - len(set(date_values))
        first_date = date_values[0] if date_values else None
        last_date = date_values[-1] if date_values else None
        missing_open_count = _missing_count(raw_rows, ["open", "开盘"])
        missing_close_count = _missing_count(raw_rows, ["close", "收盘"])
        missing_high_low_count = sum(
            1
            for row in raw_rows
            if _value_missing(row, ["high", "最高"]) or _value_missing(row, ["low", "最低"])
        )
        missing_volume_count = _missing_count(raw_rows, ["volume", "成交量"])
        anomaly_details = _find_price_anomalies(sorted_bars)
        blocking_anomaly_count = sum(1 for item in anomaly_details if item.get("blocking"))
        row_count = len(raw_rows)
        data_source = _manifest_source_for_asset(source_manifest, asset_id) or asset.data_source
        audit_passed = (
            row_count > 1000
            and first_date is not None
            and first_date >= "2020-01-01"
            and first_date <= "2020-01-10"
            and duplicate_date_count == 0
            and missing_open_count == 0
            and missing_close_count == 0
            and missing_high_low_count == 0
            and missing_volume_count == 0
            and blocking_anomaly_count == 0
        )

        rows.append({
            "asset_id": asset_id,
            "asset_code": asset.asset_code,
            "asset_name": asset.asset_name,
            "exchange": asset.exchange,
            "file_path": str(path),
            "first_date": first_date,
            "last_date": last_date,
            "row_count": row_count,
            "duplicate_date_count": duplicate_date_count,
            "missing_open_count": missing_open_count,
            "missing_close_count": missing_close_count,
            "missing_high_low_count": missing_high_low_count,
            "missing_volume_count": missing_volume_count,
            "suspected_price_anomalies": {
                "count": len(anomaly_details),
                "blocking_count": blocking_anomaly_count,
                "items": anomaly_details[:50],
            },
            "data_source": data_source,
            "audit_passed": audit_passed,
        })
    return rows


def build_return_calculation_audit(
    events: list[dict[str, Any]],
    config: Any,
    raw_prices_dir: Path,
) -> list[dict[str, Any]]:
    bars_by_asset_id: dict[str, list[dict[str, Any]]] = {}
    for asset_id, asset in config.assets.items():
        local_name = asset.local_csv_name or f"{asset.asset_code}.csv"
        path = raw_prices_dir / Path(local_name).name
        bars_by_asset_id[asset_id] = sorted(
            [bar for row in _read_raw_csv_rows(path) if (bar := normalize_bar(row)) is not None],
            key=lambda item: str(item.get("date")),
        )

    rows: list[dict[str, Any]] = []
    for event in events:
        asset = event.get("asset") or {}
        first_trigger = event.get("first_trigger") or {}
        price_data = event.get("price_data") or {}
        returns = event.get("returns") or {}
        asset_id = str(asset.get("asset_id") or "")
        bars = bars_by_asset_id.get(asset_id, [])
        entry_date = str(price_data.get("entry_date") or "")
        entry_index = _find_bar_index_by_date(bars, entry_date)
        row = {
            "event_id": event.get("event_id"),
            "observation_id": event.get("observation_id"),
            "event_instance_id": event.get("event_instance_id"),
            "parent_event_id": event.get("parent_event_id"),
            "asset_impact_id": event.get("asset_impact_id"),
            "asset_code": asset.get("asset_code"),
            "first_trigger_date": first_trigger.get("date"),
            "entry_date": price_data.get("entry_date"),
            "entry_price": price_data.get("entry_price"),
        }
        for window in RETURN_WINDOWS:
            row[f"close_{window}d"] = _close_at_window(bars, entry_index, window)
        for window in RETURN_WINDOWS:
            row[f"return_{window}d"] = returns.get(f"return_{window}d")
        rows.append(row)
    return rows


def _flatten_price_audit_row(row: dict[str, Any]) -> dict[str, Any]:
    output = {key: row.get(key) for key in PRICE_AUDIT_COLUMNS}
    output["suspected_price_anomalies"] = json.dumps(
        row.get("suspected_price_anomalies") or {},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return output


def _write_csv(path: Path, columns: list[str], rows: Any) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _read_raw_csv_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _missing_count(rows: list[dict[str, Any]], keys: list[str]) -> int:
    return sum(1 for row in rows if _value_missing(row, keys))


def _value_missing(row: dict[str, Any], keys: list[str]) -> bool:
    normalized = {str(key).strip().lower().replace(" ", "_"): value for key, value in row.items()}
    for key in keys:
        value = normalized.get(key.lower())
        if safe_float(value) is not None:
            return False
    return True


def _find_price_anomalies(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    anomalies: list[dict[str, Any]] = []
    previous_close: float | None = None
    for bar in bars:
        day = str(bar.get("date") or "")
        open_price = safe_float(bar.get("open"))
        high = safe_float(bar.get("high"))
        low = safe_float(bar.get("low"))
        close = safe_float(bar.get("close"))

        for label, value in (("open", open_price), ("high", high), ("low", low), ("close", close)):
            if value is not None and value <= 0:
                anomalies.append({"date": day, "type": f"nonpositive_{label}", "value": value, "blocking": True})

        if high is not None and low is not None and high < low:
            anomalies.append({"date": day, "type": "high_below_low", "high": high, "low": low, "blocking": True})
        if high is not None and low is not None and open_price is not None and not low <= open_price <= high:
            anomalies.append({"date": day, "type": "open_outside_high_low", "open": open_price, "high": high, "low": low, "blocking": True})
        if high is not None and low is not None and close is not None and not low <= close <= high:
            anomalies.append({"date": day, "type": "close_outside_high_low", "close": close, "high": high, "low": low, "blocking": True})

        if previous_close is not None and close is not None and previous_close > 0:
            close_move = close / previous_close - 1
            if abs(close_move) > 0.3:
                anomalies.append({"date": day, "type": "large_close_to_close_move_gt_30pct", "return": round(close_move, 6), "blocking": False})
        if close is not None:
            previous_close = close
    return anomalies


def _find_bar_index_by_date(bars: list[dict[str, Any]], entry_date: str) -> int | None:
    target_day = parse_date(entry_date)
    if target_day is None:
        return None
    for index, bar in enumerate(bars):
        if parse_date(bar.get("date")) == target_day:
            return index
    return None


def _close_at_window(bars: list[dict[str, Any]], entry_index: int | None, window: int) -> float | None:
    if entry_index is None:
        return None
    target_index = entry_index + int(window)
    if target_index >= len(bars):
        return None
    close = safe_float(bars[target_index].get("close"))
    return round(close, 6) if close is not None else None


def _load_source_manifest(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return raw if isinstance(raw, dict) else {}


def _manifest_source_for_asset(manifest: dict[str, Any], asset_id: str) -> str | None:
    assets = manifest.get("assets")
    if not isinstance(assets, dict):
        return None
    asset = assets.get(asset_id)
    if not isinstance(asset, dict):
        return None
    source = asset.get("source")
    return str(source) if source else None
