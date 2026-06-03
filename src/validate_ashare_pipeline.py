from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any

CURRENT_DIR = Path(__file__).resolve().parent
if str(CURRENT_DIR) not in sys.path:
    sys.path.insert(0, str(CURRENT_DIR))

from asset_config import load_config
from ashare_preflight import US_BENCHMARK_CODES, validate_ashare_config


BASE_DIR = Path(__file__).resolve().parents[1]
CONFIG_PATH = BASE_DIR / "config" / "ashare_assets.json"
RAW_PRICES_DIR = BASE_DIR / "data" / "raw_prices"
CSV_PATH = BASE_DIR / "outputs" / "historical_event_knowledge_base.csv"
JSON_PATH = BASE_DIR / "outputs" / "historical_event_knowledge_base.json"
REPORT_PATH = BASE_DIR / "outputs" / "run_report.json"
PRICE_AUDIT_JSON_PATH = BASE_DIR / "outputs" / "price_data_audit_report.json"
PRICE_AUDIT_CSV_PATH = BASE_DIR / "outputs" / "price_data_audit_report.csv"
RETURN_AUDIT_CSV_PATH = BASE_DIR / "outputs" / "return_calculation_audit.csv"
SIGNAL_SUMMARY_CSV_PATH = BASE_DIR / "outputs" / "signal_performance_summary.csv"
SIGNAL_SUMMARY_JSON_PATH = BASE_DIR / "outputs" / "signal_performance_summary.json"
MANUAL_REVIEW_QUEUE_CSV_PATH = BASE_DIR / "outputs" / "manual_review_queue.csv"
VALIDATION_SUMMARY_JSON_PATH = BASE_DIR / "outputs" / "validation_summary.json"
ALLOWED_ASHARE_CODES = {"518880", "501018", "512480"}
SIGNAL_COLUMNS = [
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
]
OBSERVATION_ID_COLUMNS = [
    "observation_id",
    "event_instance_id",
    "parent_event_id",
    "asset_impact_id",
]
QUALITY_COLUMNS = [
    "event_importance_score",
    "source_reliability_score",
    "trigger_date_confidence",
    "mapping_confidence",
    "production_ready",
]
SIGNAL_SUMMARY_REQUIRED_COLUMNS = [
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
]
SIGNAL_SUMMARY_DEPRECATED_COLUMNS = [
    "valid_hit_count_1d",
    "valid_hit_count_5d",
    "valid_hit_count_20d",
    "valid_hit_count_60d",
    "valid_hit_count_120d",
]
MIN_DEDUPED_THEME_COUNTS = {
    "gold_related_events": 15,
    "crude_oil_related_events": 15,
    "semiconductor_related_events": 15,
    "trump_related_events": 20,
}


def main() -> int:
    errors: list[str] = []
    print(f"working_directory={Path.cwd()}")
    print(f"ashare_assets_json={CONFIG_PATH.resolve()}")
    print(f"raw_prices_dir={RAW_PRICES_DIR.resolve()}")
    print(f"knowledge_base_csv={CSV_PATH.resolve()}")
    print(f"knowledge_base_json={JSON_PATH.resolve()}")
    print(f"run_report_json={REPORT_PATH.resolve()}")
    print(f"price_data_audit_report_json={PRICE_AUDIT_JSON_PATH.resolve()}")
    print(f"price_data_audit_report_csv={PRICE_AUDIT_CSV_PATH.resolve()}")
    print(f"return_calculation_audit_csv={RETURN_AUDIT_CSV_PATH.resolve()}")
    print(f"signal_performance_summary_csv={SIGNAL_SUMMARY_CSV_PATH.resolve()}")
    print(f"signal_performance_summary_json={SIGNAL_SUMMARY_JSON_PATH.resolve()}")
    print(f"manual_review_queue_csv={MANUAL_REVIEW_QUEUE_CSV_PATH.resolve()}")
    print(f"validation_summary_json={VALIDATION_SUMMARY_JSON_PATH.resolve()}")

    config = load_config(CONFIG_PATH)
    config_issues = validate_ashare_config(config)
    if config_issues:
        errors.extend(config_issues)
    print(f"config_has_todo={_config_has_todo(config)}")

    for asset_id, asset in config.assets.items():
        path = RAW_PRICES_DIR / str(asset.local_csv_name)
        row_count, first_date, last_date = _price_csv_status(path)
        print(
            f"price_csv[{asset_id}]={path.resolve()} rows={row_count} "
            f"first_date={first_date} last_date={last_date}"
        )
        if row_count <= 1000:
            errors.append(f"{path.name} has {row_count} row(s); expected > 1000")

    knowledge_base = _read_json(JSON_PATH, errors)
    events = knowledge_base.get("events") if isinstance(knowledge_base, dict) else []
    if not isinstance(events, list):
        events = []
        errors.append("knowledge_base.events is not a list")
    print(f"knowledge_base_event_count={len(events)}")
    if len(events) <= 18:
        errors.append(f"historical_event_knowledge_base.json has {len(events)} observations; expected > 18")

    csv_rows = _read_csv_rows(CSV_PATH, errors)
    print(f"knowledge_base_csv_row_count={len(csv_rows)}")
    if len(csv_rows) != len(events):
        errors.append(
            f"historical_event_knowledge_base.csv has {len(csv_rows)} rows; expected {len(events)} to match JSON"
        )
    csv_columns = set(csv_rows[0].keys()) if csv_rows else set()
    missing_signal_columns = [column for column in SIGNAL_COLUMNS if column not in csv_columns]
    print(f"csv_signal_columns_present={not missing_signal_columns}")
    if missing_signal_columns:
        errors.append(f"CSV missing signal columns: {', '.join(missing_signal_columns)}")
    missing_observation_columns = [column for column in OBSERVATION_ID_COLUMNS if column not in csv_columns]
    print(f"csv_observation_id_columns_present={not missing_observation_columns}")
    if missing_observation_columns:
        errors.append(f"CSV missing multi-asset observation ID columns: {', '.join(missing_observation_columns)}")
    missing_quality_columns = [column for column in QUALITY_COLUMNS if column not in csv_columns]
    print(f"csv_quality_columns_present={not missing_quality_columns}")
    if missing_quality_columns:
        errors.append(f"CSV missing quality columns: {', '.join(missing_quality_columns)}")
    missing_json_observation_ids = [
        str(event.get("event_id") or f"events[{index}]")
        for index, event in enumerate(events)
        if any(not str(event.get(column) or "") for column in OBSERVATION_ID_COLUMNS)
    ]
    print(f"json_missing_observation_ids={len(missing_json_observation_ids)}")
    if missing_json_observation_ids:
        errors.append(f"JSON events missing observation IDs: {missing_json_observation_ids[:10]}")
    observation_ids = [str(event.get("observation_id") or "") for event in events]
    duplicate_observation_ids = _duplicates([value for value in observation_ids if value])
    observation_asset_mismatches = [
        str(event.get("event_id") or f"events[{index}]")
        for index, event in enumerate(events)
        if event.get("observation_id") != event.get("asset_impact_id")
    ]
    print(f"json_duplicate_observation_ids={len(duplicate_observation_ids)}")
    print(f"json_observation_asset_impact_mismatches={len(observation_asset_mismatches)}")
    if duplicate_observation_ids:
        errors.append(f"JSON duplicate observation_id values: {duplicate_observation_ids[:10]}")
    if observation_asset_mismatches:
        errors.append(f"JSON observation_id values do not match asset_impact_id: {observation_asset_mismatches[:10]}")
    csv_observation_ids = [str(row.get("observation_id") or "") for row in csv_rows]
    duplicate_csv_observation_ids = _duplicates([value for value in csv_observation_ids if value])
    print(f"csv_duplicate_observation_ids={len(duplicate_csv_observation_ids)}")
    if duplicate_csv_observation_ids:
        errors.append(f"CSV duplicate observation_id values: {duplicate_csv_observation_ids[:10]}")
    missing_json_quality = [
        str(event.get("event_id") or f"events[{index}]")
        for index, event in enumerate(events)
        if any(event.get(column) is None for column in QUALITY_COLUMNS)
    ]
    print(f"json_missing_quality_fields={len(missing_json_quality)}")
    if missing_json_quality:
        errors.append(f"JSON events missing quality fields: {missing_json_quality[:10]}")
    production_ready_manual_check_hits = [
        str(event.get("event_id") or f"events[{index}]")
        for index, event in enumerate(events)
        if event.get("production_ready") is True and (event.get("first_trigger") or {}).get("manual_check_required")
    ]
    print(f"production_ready_while_manual_check_required={len(production_ready_manual_check_hits)}")
    if production_ready_manual_check_hits:
        errors.append("production_ready=true found while manual_check_required=true")

    market_scopes = sorted({str(event.get("market_scope")) for event in events})
    print(f"market_scopes={market_scopes}")
    if market_scopes != ["A-share"]:
        errors.append(f"market_scope is not exclusively A-share: {market_scopes}")

    asset_codes = sorted({str((event.get("asset") or {}).get("asset_code")) for event in events})
    print(f"asset_codes={asset_codes}")
    if not set(asset_codes).issubset(ALLOWED_ASHARE_CODES):
        errors.append(f"unexpected asset codes in JSON output: {asset_codes}")

    us_benchmark_hits = [
        str((event.get("asset") or {}).get("asset_code"))
        for event in events
        if str((event.get("asset") or {}).get("asset_code")).upper() in US_BENCHMARK_CODES
    ]
    print(f"us_benchmark_hits={len(us_benchmark_hits)}")
    if us_benchmark_hits:
        errors.append("GLD/USO/SOXX appeared in main JSON output")

    null_entry_count = sum(1 for event in events if (event.get("price_data") or {}).get("entry_price") is None)
    print(f"null_entry_price_count={null_entry_count}")
    if null_entry_count:
        errors.append(f"{null_entry_count} event(s) have null entry_price")

    calculated_return_count = sum(1 for event in events if _has_any_forward_return(event))
    print(f"events_with_any_forward_return={calculated_return_count}")
    if calculated_return_count == 0:
        errors.append("No events have calculated forward returns")

    report = _read_json(REPORT_PATH, errors)
    if isinstance(report, dict):
        print(f"run_report.total_events={report.get('total_events')}")
        print(f"run_report.candidate_count={report.get('candidate_count')}")
        print(f"run_report.deduped_count={report.get('deduped_count')}")
        print(f"run_report.final_asset_impact_observation_count={report.get('final_asset_impact_observation_count')}")
        print(f"run_report.events_with_valid_ashare_returns={report.get('events_with_valid_ashare_returns')}")
        print(f"run_report.missing_price_count={report.get('missing_price_count')}")
        if int(report.get("total_events") or 0) != len(events):
            errors.append("run_report.total_events does not match JSON event count")
        if int(report.get("final_asset_impact_observation_count") or 0) != len(events):
            errors.append("run_report.final_asset_impact_observation_count does not match JSON event count")
        if int(report.get("events_with_valid_ashare_returns") or 0) <= 0:
            errors.append("run_report.events_with_valid_ashare_returns is not > 0")
        if int(report.get("missing_price_count") or 0) >= len(events):
            errors.append("run_report.missing_price_count is not less than total observations")
        event_counts = report.get("event_counts_by_category") or {}
        for theme, minimum in MIN_DEDUPED_THEME_COUNTS.items():
            actual = int(event_counts.get(theme) or 0)
            print(f"run_report.event_counts_by_category[{theme}]={actual}")
            if actual < minimum:
                errors.append(f"{theme} has {actual} deduped candidates; expected >= {minimum}")

    price_audit = _read_json(PRICE_AUDIT_JSON_PATH, errors)
    price_audits = price_audit.get("audits") if isinstance(price_audit, dict) else []
    if not isinstance(price_audits, list):
        price_audits = []
        errors.append("price_data_audit_report.json audits is not a list")
    print(f"price_audit_count={len(price_audits)}")
    for audit in price_audits:
        asset_code = str(audit.get("asset_code"))
        row_count = int(audit.get("row_count") or 0)
        audit_passed = bool(audit.get("audit_passed"))
        print(f"price_audit[{asset_code}] rows={row_count} audit_passed={audit_passed}")
        if asset_code not in ALLOWED_ASHARE_CODES:
            errors.append(f"unexpected asset_code in price audit: {asset_code}")
        if row_count <= 1000:
            errors.append(f"price audit {asset_code} has {row_count} rows; expected > 1000")
        if not audit_passed:
            errors.append(f"price audit {asset_code} did not pass")
    if len(price_audits) != 3:
        errors.append(f"price audit has {len(price_audits)} rows; expected 3")

    price_audit_rows = _read_csv_rows(PRICE_AUDIT_CSV_PATH, errors)
    print(f"price_audit_csv_row_count={len(price_audit_rows)}")
    if len(price_audit_rows) != 3:
        errors.append(f"price_data_audit_report.csv has {len(price_audit_rows)} rows; expected 3")

    return_audit_rows = _read_csv_rows(RETURN_AUDIT_CSV_PATH, errors)
    print(f"return_calculation_audit_row_count={len(return_audit_rows)}")
    if len(return_audit_rows) != len(events):
        errors.append(f"return_calculation_audit.csv has {len(return_audit_rows)} rows; expected {len(events)}")
    if return_audit_rows and "observation_id" not in return_audit_rows[0]:
        errors.append("return_calculation_audit.csv missing observation_id")
    duplicate_return_audit_observation_ids = _duplicates(
        [str(row.get("observation_id") or "") for row in return_audit_rows if row.get("observation_id")]
    )
    print(f"return_audit_duplicate_observation_ids={len(duplicate_return_audit_observation_ids)}")
    if duplicate_return_audit_observation_ids:
        errors.append(f"Return audit duplicate observation_id values: {duplicate_return_audit_observation_ids[:10]}")

    signal_summary_rows = _read_csv_rows(SIGNAL_SUMMARY_CSV_PATH, errors)
    print(f"signal_performance_summary_row_count={len(signal_summary_rows)}")
    if not signal_summary_rows:
        errors.append("signal_performance_summary.csv has no summary rows")
    signal_summary_columns = set(signal_summary_rows[0].keys()) if signal_summary_rows else set()
    missing_summary_columns = [
        column for column in SIGNAL_SUMMARY_REQUIRED_COLUMNS if column not in signal_summary_columns
    ]
    deprecated_summary_columns = [
        column for column in SIGNAL_SUMMARY_DEPRECATED_COLUMNS if column in signal_summary_columns
    ]
    print(f"signal_summary_new_count_columns_present={not missing_summary_columns}")
    print(f"signal_summary_deprecated_count_columns_present={bool(deprecated_summary_columns)}")
    if missing_summary_columns:
        errors.append(f"signal_performance_summary.csv missing columns: {', '.join(missing_summary_columns)}")
    if deprecated_summary_columns:
        errors.append(f"signal_performance_summary.csv still has deprecated columns: {', '.join(deprecated_summary_columns)}")
    signal_summary_json = _read_json(SIGNAL_SUMMARY_JSON_PATH, errors)
    summaries = signal_summary_json.get("summaries") if isinstance(signal_summary_json, dict) else []
    if not isinstance(summaries, list):
        summaries = []
        errors.append("signal_performance_summary.json summaries is not a list")
    print(f"signal_performance_summary_json_count={len(summaries)}")
    if len(summaries) != len(signal_summary_rows):
        errors.append("signal_performance_summary CSV/JSON row counts do not match")
    if summaries:
        summary_json_columns = set(summaries[0].keys())
        missing_summary_json_columns = [
            column for column in SIGNAL_SUMMARY_REQUIRED_COLUMNS if column not in summary_json_columns
        ]
        deprecated_summary_json_columns = [
            column for column in SIGNAL_SUMMARY_DEPRECATED_COLUMNS if column in summary_json_columns
        ]
        if missing_summary_json_columns:
            errors.append(f"signal_performance_summary.json missing columns: {', '.join(missing_summary_json_columns)}")
        if deprecated_summary_json_columns:
            errors.append(f"signal_performance_summary.json still has deprecated columns: {', '.join(deprecated_summary_json_columns)}")

    manual_review_rows = _read_csv_rows(MANUAL_REVIEW_QUEUE_CSV_PATH, errors)
    print(f"manual_review_queue_row_count={len(manual_review_rows)}")
    if len(manual_review_rows) != len(events):
        errors.append(f"manual_review_queue.csv has {len(manual_review_rows)} rows; expected {len(events)}")
    if manual_review_rows:
        review_columns = set(manual_review_rows[0].keys())
        expected_review_columns = {
            "parent_event_id",
            "observation_id",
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
        }
        missing_review_columns = sorted(expected_review_columns - review_columns)
        if missing_review_columns:
            errors.append(f"manual_review_queue.csv missing columns: {', '.join(missing_review_columns)}")

    validation_summary = _build_validation_summary(
        csv_rows=csv_rows,
        return_audit_rows=return_audit_rows,
        manual_review_rows=manual_review_rows,
        signal_summary_rows=signal_summary_rows,
    )
    _write_validation_summary(VALIDATION_SUMMARY_JSON_PATH, validation_summary)
    print(f"validation_summary_written={VALIDATION_SUMMARY_JSON_PATH.resolve()}")

    if errors:
        print("validation_status=FAIL")
        for error in errors:
            print(f"error={error}")
        return 1

    print("validation_status=PASS")
    return 0


def _config_has_todo(config: Any) -> bool:
    for asset in config.assets.values():
        values = [asset.asset_code, asset.exchange, asset.local_csv_name or ""]
        if any(str(value).strip().upper() in {"TODO", "TBD", "待确认"} for value in values):
            return True
    return False


def _price_csv_status(path: Path) -> tuple[int, str | None, str | None]:
    rows = 0
    first_date = None
    last_date = None
    if not path.exists():
        return rows, first_date, last_date
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            day = row.get("date") or row.get("日期")
            if not day:
                continue
            rows += 1
            first_date = first_date or day
            last_date = day
    return rows, first_date, last_date


def _read_json(path: Path, errors: list[str]) -> dict[str, Any]:
    if not path.exists():
        errors.append(f"missing JSON file: {path}")
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        errors.append(f"failed to read JSON {path}: {exc}")
        return {}
    return raw if isinstance(raw, dict) else {}


def _read_csv_rows(path: Path, errors: list[str]) -> list[dict[str, Any]]:
    if not path.exists():
        errors.append(f"missing CSV file: {path}")
        return []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            return [dict(row) for row in csv.DictReader(handle)]
    except Exception as exc:
        errors.append(f"failed to read CSV {path}: {exc}")
        return []


def _has_any_forward_return(event: dict[str, Any]) -> bool:
    returns = event.get("returns") or {}
    return any(key.startswith("return_") and value is not None for key, value in returns.items())


def _build_validation_summary(
    csv_rows: list[dict[str, Any]],
    return_audit_rows: list[dict[str, Any]],
    manual_review_rows: list[dict[str, Any]],
    signal_summary_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    observation_ids = [str(row.get("observation_id") or "") for row in csv_rows]
    nonempty_observation_ids = [value for value in observation_ids if value]
    return {
        "knowledge_base_rows": len(csv_rows),
        "return_audit_rows": len(return_audit_rows),
        "manual_review_queue_rows": len(manual_review_rows),
        "signal_summary_rows": len(signal_summary_rows),
        "unique_parent_event_count": len({str(row.get("parent_event_id") or "") for row in csv_rows if row.get("parent_event_id")}),
        "unique_observation_id_count": len(set(nonempty_observation_ids)),
        "observation_id_unique": len(nonempty_observation_ids) == len(csv_rows) and len(set(nonempty_observation_ids)) == len(csv_rows),
        "observation_id_equals_asset_impact_id": all(
            str(row.get("observation_id") or "") == str(row.get("asset_impact_id") or "")
            for row in csv_rows
        ),
        "has_us_etf_in_main_output": any(
            str(row.get("asset_code") or "").upper() in US_BENCHMARK_CODES
            for row in csv_rows
        ),
        "main_asset_codes": sorted({str(row.get("asset_code") or "") for row in csv_rows if row.get("asset_code")}),
        "price_verified_count": sum(1 for row in csv_rows if _truthy(row.get("price_verified"))),
        "manual_check_required_count": sum(1 for row in csv_rows if _truthy(row.get("manual_check_required"))),
        "production_ready_count": sum(1 for row in csv_rows if _truthy(row.get("production_ready"))),
    }


def _write_validation_summary(path: Path, summary: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in {"true", "1", "yes", "y"}


def _duplicates(values: list[str]) -> list[str]:
    seen: set[str] = set()
    duplicates: list[str] = []
    for value in values:
        if value in seen and value not in duplicates:
            duplicates.append(value)
        seen.add(value)
    return duplicates


if __name__ == "__main__":
    raise SystemExit(main())
