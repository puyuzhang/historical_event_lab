from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

CURRENT_DIR = Path(__file__).resolve().parent
if str(CURRENT_DIR) not in sys.path:
    sys.path.insert(0, str(CURRENT_DIR))

from asset_config import load_config
from ashare_preflight import ensure_ashare_price_files, is_ashare_scope
from audit_exporter import write_audit_outputs
from csv_exporter import validate_csv_columns, write_csv_export
from event_detector import build_events_from_candidates, deduplicate_candidates, load_candidate_events
from json_exporter import (
    build_knowledge_base,
    validate_knowledge_base,
    write_candidate_outputs,
    write_json_outputs,
    write_run_report,
)
from manual_review import write_manual_review_queue
from news_loader import load_local_news
from price_loader import PriceLoader, parse_date
from return_calculator import calculate_forward_returns
from signal_performance import write_signal_performance_outputs


BASE_DIR = Path(__file__).resolve().parents[1]
CONFIG_DIR = BASE_DIR / "config"
DATA_DIR = BASE_DIR / "data"
OUTPUT_DIR = BASE_DIR / "outputs"
US_BENCHMARK_CODES = {"GLD", "USO", "SOXX"}


def ensure_directories() -> None:
    for path in (
        CONFIG_DIR,
        DATA_DIR / "raw_news",
        DATA_DIR / "raw_prices",
        DATA_DIR / "processed",
        OUTPUT_DIR,
        OUTPUT_DIR / "event_cases",
    ):
        path.mkdir(parents=True, exist_ok=True)


def initial_run_report(run_time: str) -> dict[str, Any]:
    return {
        "run_time": run_time,
        "market_scope": None,
        "candidate_count": 0,
        "deduped_count": 0,
        "final_asset_impact_observation_count": 0,
        "total_events": 0,
        "total_events_detected": 0,
        "total_candidates_raw": 0,
        "total_candidates_deduped": 0,
        "total_events_exported": 0,
        "coverage_note": "Curated MVP coverage only; this run does not claim complete historical coverage.",
        "candidate_files_loaded": [],
        "event_counts_by_category": {},
        "asset_impact_observation_counts_by_category": {},
        "verified_source_count": 0,
        "successful_price_data_count": 0,
        "calculated_returns_count": 0,
        "events_with_valid_price": 0,
        "events_with_valid_returns": 0,
        "events_with_valid_ashare_returns": 0,
        "events_with_us_benchmark_data": 0,
        "number_events_that_still_only_have_us_benchmark_data": 0,
        "events_missing_price": 0,
        "missing_news_count": 0,
        "missing_price_count": 0,
        "fallback_price_count": 0,
        "selected_ashare_proxies": {},
        "ashare_proxy_price_file_status": [],
        "ashare_proxy_price_status": {},
        "us_benchmark_misuse_warnings": [],
        "failed_events": [],
        "events_with_incomplete_return_windows": [],
        "duplicate_candidates": [],
        "warnings": [],
        "known_limitations": [],
        "fix_suggestions": [],
        "data_sources_used": [],
        "audit_outputs": {},
        "manual_review_queue_count": 0,
        "production_ready_count": 0,
    }


def main() -> int:
    ensure_directories()
    run_time = datetime.now(timezone.utc).isoformat()
    report = initial_run_report(run_time)
    data_sources_used: set[str] = set()

    try:
        config = load_config(CONFIG_DIR / "ashare_assets.json")
        report["market_scope"] = config.market_scope
        report["selected_ashare_proxies"] = _build_selected_ashare_proxies(config)
        report["ashare_proxy_price_status"] = _initial_proxy_price_status(config)
        _warn_if_us_benchmark_assets(config, report)
        methodology, raw_candidates, candidate_warnings, candidate_files_loaded = _load_candidate_sources()
        local_news, news_warnings = load_local_news(DATA_DIR / "raw_news")
        report["warnings"].extend(candidate_warnings)
        report["warnings"].extend(news_warnings)
        report["candidate_files_loaded"] = candidate_files_loaded
        if raw_candidates:
            data_sources_used.add("curated_event_candidates")
        if local_news:
            data_sources_used.add("local_raw_news")

        deduped_candidates, duplicate_records, dedupe_warnings = deduplicate_candidates(raw_candidates)
        candidate_paths = write_candidate_outputs(
            OUTPUT_DIR,
            raw_candidates=raw_candidates,
            deduped_candidates=deduped_candidates,
            methodology=methodology,
            duplicate_records=duplicate_records,
            created_at=run_time,
        )
        report["warnings"].extend(dedupe_warnings)
        report["duplicate_candidates"] = duplicate_records
        report["total_events_detected"] = len(raw_candidates)
        report["total_candidates_raw"] = len(raw_candidates)
        report["total_candidates_deduped"] = len(deduped_candidates)
        report["candidate_count"] = len(raw_candidates)
        report["deduped_count"] = len(deduped_candidates)
        report["event_counts_by_category"] = _count_by_category(deduped_candidates)
        report["verified_source_count"] = sum(1 for candidate in deduped_candidates if _has_verified_sources(candidate))

        events, detector_warnings, failed_candidate_events = build_events_from_candidates(deduped_candidates, config)
        report["warnings"].extend(detector_warnings)
        report["failed_events"].extend(failed_candidate_events)

        price_loader = PriceLoader(
            DATA_DIR / "raw_prices",
            cache_raw_prices=bool(config.price_loader.get("cache_raw_prices", True)),
        )
        if is_ashare_scope(config.market_scope):
            price_statuses = ensure_ashare_price_files(
                config,
                DATA_DIR / "raw_prices",
                price_loader,
                start=date(2020, 1, 1),
                end=datetime.now(timezone.utc).date(),
                min_rows=1000,
            )
            report["ashare_proxy_price_file_status"] = [
                {
                    "asset_id": status.asset_id,
                    "asset_code": status.asset_code,
                    "exchange": status.exchange,
                    "path": status.path,
                    "rows": status.rows,
                    "first_date": status.first_date,
                    "last_date": status.last_date,
                    "source": status.source or "local_csv_existing",
                    "warnings": status.warnings,
                    "errors": status.errors,
                }
                for status in price_statuses
            ]

        for event in events:
            _attach_price_and_returns(event, config, price_loader, report, data_sources_used)

        knowledge_base = build_knowledge_base(events, config, created_at=run_time, methodology=methodology)
        valid_json, json_issues = validate_knowledge_base(knowledge_base, config.return_windows_trading_days)
        if not valid_json:
            report["warnings"].extend([f"JSON validation: {issue}" for issue in json_issues])

        json_paths = write_json_outputs(OUTPUT_DIR, knowledge_base)
        csv_path = write_csv_export(OUTPUT_DIR, events)
        valid_csv, csv_issues = validate_csv_columns(Path(csv_path))
        if not valid_csv:
            report["warnings"].extend([f"CSV validation: {issue}" for issue in csv_issues])
        audit_paths = write_audit_outputs(OUTPUT_DIR, events, config, DATA_DIR / "raw_prices")
        signal_performance_paths = write_signal_performance_outputs(OUTPUT_DIR, events)
        manual_review_paths = write_manual_review_queue(OUTPUT_DIR, events)

        report["final_asset_impact_observation_count"] = len(events)
        report["asset_impact_observation_counts_by_category"] = _count_events_by_category(events)
        report["total_events_exported"] = len(events)
        report["total_events"] = len(events)
        report["missing_news_count"] = sum(1 for event in events if not event.get("audit", {}).get("news_verified"))
        report["missing_price_count"] = sum(1 for event in events if event.get("price_data", {}).get("entry_price") is None)
        report["successful_price_data_count"] = sum(1 for event in events if event.get("price_data", {}).get("entry_price") is not None)
        report["calculated_returns_count"] = sum(1 for event in events if _has_any_forward_return(event))
        report["events_with_valid_price"] = report["successful_price_data_count"]
        report["events_with_valid_returns"] = report["calculated_returns_count"]
        report["events_with_valid_ashare_returns"] = sum(1 for event in events if _has_valid_ashare_return(event))
        report["events_with_us_benchmark_data"] = sum(1 for event in events if _uses_us_benchmark_data(event))
        report["production_ready_count"] = sum(1 for event in events if event.get("production_ready") is True)
        report["manual_review_queue_count"] = int(manual_review_paths.get("manual_review_queue_count") or 0)
        report["number_events_that_still_only_have_us_benchmark_data"] = report["events_with_us_benchmark_data"]
        if report["events_with_us_benchmark_data"]:
            report["us_benchmark_misuse_warnings"].append(
                "A-share mode detected event output using GLD/USO/SOXX or Yahoo/Stooq/yfinance source."
            )
        report["events_missing_price"] = report["missing_price_count"]
        report["known_limitations"] = _build_known_limitations(report, events)
        report["fix_suggestions"] = _build_fix_suggestions(report)
        report["data_sources_used"] = sorted(data_sources_used)
        report["audit_outputs"] = {
            **audit_paths,
            **signal_performance_paths,
            **manual_review_paths,
        }
        report_path = write_run_report(OUTPUT_DIR, report)
        if not Path(report_path).exists():
            raise RuntimeError("run_report.json was not generated")

        print(json.dumps({
            "ok": True,
            "events_exported": len(events),
            "outputs": {
                **candidate_paths,
                **json_paths,
                "knowledge_base_csv": csv_path,
                **audit_paths,
                **signal_performance_paths,
                **manual_review_paths,
                "run_report": report_path,
            },
            "warnings": report["warnings"],
        }, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        report["warnings"].append(f"run_failed: {exc}")
        report["failed_events"].append({"issue": str(exc)})
        report["data_sources_used"] = sorted(data_sources_used)
        write_run_report(OUTPUT_DIR, report)
        print(json.dumps({
            "ok": False,
            "error": str(exc),
            "run_report": str(OUTPUT_DIR / "run_report.json"),
        }, ensure_ascii=False, indent=2))
        return 1


def _attach_price_and_returns(
    event: dict[str, Any],
    config: Any,
    price_loader: PriceLoader,
    report: dict[str, Any],
    data_sources_used: set[str],
) -> None:
    trigger_date = parse_date((event.get("first_trigger") or {}).get("date"))
    event_id = event.get("event_id")
    asset_code = (event.get("asset") or {}).get("asset_code")
    if trigger_date is None:
        _append_audit_note(event, "Invalid first trigger date; price returns not calculated.")
        report["failed_events"].append({"event_id": event_id, "issue": "invalid_first_trigger_date"})
        return
    if not asset_code:
        _append_audit_note(event, "Missing asset_code; price returns not calculated.")
        report["failed_events"].append({"event_id": event_id, "issue": "missing_asset_code"})
        return

    start = trigger_date - timedelta(days=10)
    end = trigger_date + timedelta(days=260)
    asset_id = (event.get("asset") or {}).get("asset_id")
    asset_config = config.get_asset(str(asset_id)) if asset_id else None
    if _is_ashare_scope(config.market_scope):
        if str(asset_code).strip().upper() in US_BENCHMARK_CODES:
            warning = f"{event_id}: A-share mode blocked US benchmark asset_code={asset_code}."
            report["warnings"].append(warning)
            report["us_benchmark_misuse_warnings"].append(warning)
            price_result = price_loader.load_ashare_prices("TODO", start, end)
        else:
            local_filenames = []
            if asset_config and asset_config.local_csv_name:
                local_filenames.append(asset_config.local_csv_name)
            price_result = price_loader.load_ashare_prices(
                str(asset_code),
                start,
                end,
                local_filenames=local_filenames,
                asset_market=str((event.get("asset") or {}).get("asset_market") or ""),
                exchange=str((event.get("asset") or {}).get("exchange") or ""),
            )
    else:
        price_symbol = asset_config.price_symbol if asset_config else str(asset_code)
        price_result = price_loader.load_prices(str(price_symbol), start, end)
    report["warnings"].extend([f"{event_id}: {warning}" for warning in price_result.warnings])
    if price_result.source:
        data_sources_used.add(price_result.source.split(":", 1)[0])

    calculation = calculate_forward_returns(
        first_trigger_date=(event.get("first_trigger") or {}).get("date"),
        bars=price_result.bars,
        windows=config.return_windows_trading_days,
    )

    event["price_data"].update({
        "source": price_result.source,
        "entry_date": calculation.entry_date,
        "entry_price": calculation.entry_price,
        "price_check_required": calculation.price_check_required,
    })
    event["returns"] = calculation.returns
    event["audit"]["price_verified"] = bool(price_result.source and calculation.price_verified)
    if _is_ashare_scope(config.market_scope):
        _update_ashare_proxy_price_status(report, event, price_result, calculation)

    notes = []
    if price_result.errors:
        notes.extend(price_result.errors)
    notes.extend(calculation.issues)
    if notes:
        _append_audit_note(event, " | ".join(notes))
    if price_result.errors or calculation.entry_price is None or not calculation.price_verified:
        report["failed_events"].append({
            "event_id": event_id,
            "issue": "price_data_incomplete",
            "details": notes,
        })
    elif calculation.issues:
        report["events_with_incomplete_return_windows"].append({
            "event_id": event_id,
            "issue": "insufficient_future_price_bars_for_some_return_windows",
            "details": calculation.issues,
        })
    if calculation.fallback_price_used:
        report["fallback_price_count"] += 1


def _load_candidate_sources() -> tuple[dict[str, Any], list[dict[str, Any]], list[str], list[str]]:
    candidate_paths = [
        CONFIG_DIR / "event_candidates.json",
        CONFIG_DIR / "event_candidates_expansion.json",
    ]
    combined_candidates: list[dict[str, Any]] = []
    warnings: list[str] = []
    loaded_files: list[str] = []
    methodologies: dict[str, Any] = {}

    for path in candidate_paths:
        if not path.exists():
            if path.name == "event_candidates.json":
                warnings.append(f"Candidate file not found: {path}")
            continue
        methodology, candidates, candidate_warnings = load_candidate_events(path)
        warnings.extend([f"{path.name}: {warning}" for warning in candidate_warnings])
        if candidates:
            loaded_files.append(str(path))
            combined_candidates.extend(candidates)
        if methodology:
            methodologies[path.stem] = methodology

    methodology = _merge_methodologies(methodologies, loaded_files)
    return methodology, combined_candidates, warnings, loaded_files


def _merge_methodologies(methodologies: dict[str, Any], loaded_files: list[str]) -> dict[str, Any]:
    primary = methodologies.get("event_candidates")
    if isinstance(primary, dict):
        merged = dict(primary)
    else:
        merged = {}
    merged["candidate_files_loaded"] = loaded_files
    if "event_candidates_expansion" in methodologies:
        merged["expansion_methodology"] = methodologies["event_candidates_expansion"]
    return merged


def _count_by_category(candidates: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for candidate in candidates:
        theme = str(candidate.get("event_theme") or "unknown")
        counts[theme] = counts.get(theme, 0) + 1
    return counts


def _count_events_by_category(events: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for event in events:
        theme = str(event.get("event_theme") or "unknown")
        counts[theme] = counts.get(theme, 0) + 1
    return counts


def _has_verified_sources(candidate: dict[str, Any]) -> bool:
    if not candidate.get("news_verified"):
        return False
    if str(candidate.get("url") or "").startswith("http"):
        return True
    sources = candidate.get("additional_sources")
    return any(str(item.get("url") or "").startswith("http") for item in sources if isinstance(item, dict))


def _has_any_forward_return(event: dict[str, Any]) -> bool:
    returns = event.get("returns") or {}
    return any(key.startswith("return_") and value is not None for key, value in returns.items())


def _build_known_limitations(report: dict[str, Any], events: list[dict[str, Any]]) -> list[str]:
    limitations: list[str] = [
        "Coverage is curated MVP coverage, not a complete history of all market-moving events.",
        "Every event still has manual_check_required=true so a human can review source date, source URL, and asset mapping.",
    ]
    if _is_ashare_scope(str(report.get("market_scope") or "")):
        unresolved = [
            asset_id
            for asset_id, proxy in (report.get("selected_ashare_proxies") or {}).items()
            if not proxy.get("code_confirmed")
        ]
        if unresolved:
            limitations.append(
                "A-share proxy asset_code values are not confirmed for: "
                f"{', '.join(unresolved)}. Return calculation is intentionally skipped until these are set."
            )
        if report.get("missing_price_count"):
            limitations.append(
                "Some events have no A-share entry price because confirmed A-share proxy codes or matching local/AKShare daily OHLCV data are missing."
            )
        if report.get("events_with_incomplete_return_windows"):
            limitations.append(
                "Some recent events have null longer-horizon windows because the required future China trading days are not available yet."
            )
        if report.get("events_with_us_benchmark_data") == 0:
            limitations.append("No US-listed benchmark ETF data was used for the A-share main output.")
        return limitations
    if report.get("missing_price_count"):
        limitations.append("Some events have no entry price because local raw price files do not cover the event date and live Yahoo/yfinance fetching was unavailable.")
    if any(event.get("price_data", {}).get("price_check_required") for event in events):
        limitations.append("Some 60-day and 120-day return fields are null when the available local price window is too short.")
    if report.get("missing_news_count"):
        limitations.append("Some events do not have news_verified=true and should be reviewed before use in production inference.")
    return limitations


def _build_fix_suggestions(report: dict[str, Any]) -> list[str]:
    if _is_ashare_scope(str(report.get("market_scope") or "")):
        suggestions = [
            "Confirm the A-share proxy asset_code and exchange values in historical_event_lab/config/ashare_assets.json.",
            "Place audited A-share daily OHLCV CSV files under historical_event_lab/data/raw_prices/ using names like ASHARE_GOLD_PROXY.csv, ASHARE_CRUDE_OIL_PROXY.csv, and ASHARE_SEMICONDUCTOR_PROXY.csv.",
            "CSV files should include date/open/high/low/close/volume columns; Chinese AKShare-style columns 日期/开盘/最高/最低/收盘/成交量 are also accepted.",
            "Alternatively install akshare in the Python environment and run with network access enabled for mainland-market daily bars.",
        ]
        if report.get("events_with_us_benchmark_data"):
            suggestions.append("Remove GLD/USO/SOXX from the A-share proxy config; they are allowed only as optional benchmark outputs, not main returns.")
        return suggestions
    suggestions = [
        "For full historical returns, place audited daily OHLCV CSV files named GLD.csv, USO.csv, and SOXX.csv under historical_event_lab/data/raw_prices/ with date, open, high, low, close, volume columns.",
        "Alternatively install yfinance in the Python environment and run with network access enabled so the loader can fetch full daily history.",
    ]
    if any("yfinance" in warning for warning in report.get("warnings", [])):
        suggestions.append("Current run skipped yfinance because the optional dependency is missing.")
    if any("Yahoo chart daily price fetch failed" in warning for warning in report.get("warnings", [])):
        suggestions.append("Current run could not reach Yahoo chart from the sandbox; run outside the network sandbox or provide local price files.")
    return suggestions


def _append_audit_note(event: dict[str, Any], note: str) -> None:
    audit = event.setdefault("audit", {})
    current = str(audit.get("notes") or "").strip()
    audit["notes"] = f"{current} | {note}" if current else note


def _is_ashare_scope(market_scope: str) -> bool:
    return market_scope.strip().lower() in {"a-share", "ashare", "china a-share"}


def _build_selected_ashare_proxies(config: Any) -> dict[str, Any]:
    if not _is_ashare_scope(config.market_scope):
        return {}
    return {
        asset_id: {
            "asset_name": asset.asset_name,
            "asset_region": asset.asset_region,
            "asset_market": asset.asset_market,
            "asset_code": asset.asset_code,
            "exchange": asset.exchange,
            "data_source": asset.data_source,
            "local_csv_name": asset.local_csv_name,
            "proxy_reason": asset.proxy_reason,
            "code_confirmed": str(asset.asset_code).strip().upper() not in {"", "TODO", "TBD", "待确认"},
        }
        for asset_id, asset in config.assets.items()
    }


def _initial_proxy_price_status(config: Any) -> dict[str, Any]:
    if not _is_ashare_scope(config.market_scope):
        return {}
    return {
        asset_id: {
            "asset_code": asset.asset_code,
            "exchange": asset.exchange,
            "valid_price_data": False,
            "events_observed": 0,
            "events_with_entry_price": 0,
            "events_with_returns": 0,
            "sources_used": [],
            "issues": [],
        }
        for asset_id, asset in config.assets.items()
    }


def _warn_if_us_benchmark_assets(config: Any, report: dict[str, Any]) -> None:
    if not _is_ashare_scope(config.market_scope):
        return
    for asset_id, asset in config.assets.items():
        code = str(asset.asset_code).strip().upper()
        if code in US_BENCHMARK_CODES:
            warning = f"A-share config asset {asset_id} uses US benchmark code {code}; this is not allowed for main returns."
            report["warnings"].append(warning)
            report["us_benchmark_misuse_warnings"].append(warning)


def _update_ashare_proxy_price_status(
    report: dict[str, Any],
    event: dict[str, Any],
    price_result: Any,
    calculation: Any,
) -> None:
    asset = event.get("asset") or {}
    asset_id = str(asset.get("asset_id") or "")
    if not asset_id:
        return
    status = report.setdefault("ashare_proxy_price_status", {}).setdefault(asset_id, {
        "asset_code": asset.get("asset_code"),
        "exchange": asset.get("exchange"),
        "valid_price_data": False,
        "events_observed": 0,
        "events_with_entry_price": 0,
        "events_with_returns": 0,
        "sources_used": [],
        "issues": [],
    })
    status["events_observed"] = int(status.get("events_observed") or 0) + 1
    if calculation.entry_price is not None:
        status["valid_price_data"] = True
        status["events_with_entry_price"] = int(status.get("events_with_entry_price") or 0) + 1
    if any(value is not None for key, value in calculation.returns.items() if key.startswith("return_")):
        status["events_with_returns"] = int(status.get("events_with_returns") or 0) + 1
    if price_result.source:
        _append_unique(status["sources_used"], price_result.source)
    for item in [*price_result.errors, *calculation.issues]:
        _append_unique(status["issues"], item)


def _append_unique(values: list[Any], item: Any) -> None:
    if item not in values:
        values.append(item)


def _has_valid_ashare_return(event: dict[str, Any]) -> bool:
    if not _is_ashare_scope(str(event.get("market_scope") or "")):
        return False
    asset = event.get("asset") or {}
    if asset.get("asset_region") != "China":
        return False
    if str(asset.get("asset_market") or "") not in {"A-share ETF", "A-share equity", "QDII-FOF-LOF"}:
        return False
    return bool((event.get("audit") or {}).get("price_verified")) and _has_any_forward_return(event)


def _uses_us_benchmark_data(event: dict[str, Any]) -> bool:
    asset = event.get("asset") or {}
    price_data = event.get("price_data") or {}
    code = str(asset.get("asset_code") or "").strip().upper()
    source = str(price_data.get("source") or "").lower()
    return code in US_BENCHMARK_CODES or source.startswith(("yfinance", "stooq", "yahoo_chart"))


if __name__ == "__main__":
    raise SystemExit(main())
