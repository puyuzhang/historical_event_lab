from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .asset_config import HistoricalLabConfig
except ImportError:  # Allows direct script execution from src/.
    from asset_config import HistoricalLabConfig


def build_knowledge_base(
    events: list[dict[str, Any]],
    config: HistoricalLabConfig,
    created_at: str | None = None,
    methodology: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "version": config.version,
        "created_at": created_at or datetime.now(timezone.utc).isoformat(),
        "scope": {
            "market_scope": config.market_scope,
            "assets": list(config.assets.keys()),
            "event_themes": config.event_themes,
            "price_frequency": config.price_frequency,
            "return_windows_trading_days": config.return_windows_trading_days,
        },
        "events": events,
    }
    if methodology:
        payload["methodology"] = methodology
    return payload


def write_candidate_outputs(
    output_dir: Path,
    raw_candidates: list[dict[str, Any]],
    deduped_candidates: list[dict[str, Any]],
    methodology: dict[str, Any] | None = None,
    duplicate_records: list[dict[str, Any]] | None = None,
    created_at: str | None = None,
) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = created_at or datetime.now(timezone.utc).isoformat()
    raw_path = output_dir / "candidate_events_raw.json"
    deduped_path = output_dir / "candidate_events_deduped.json"
    raw_payload = {
        "version": "0.2",
        "created_at": timestamp,
        "methodology": methodology or {},
        "candidate_count": len(raw_candidates),
        "candidates": raw_candidates,
    }
    deduped_payload = {
        "version": "0.2",
        "created_at": timestamp,
        "methodology": methodology or {},
        "raw_candidate_count": len(raw_candidates),
        "deduped_candidate_count": len(deduped_candidates),
        "duplicate_records": duplicate_records or [],
        "candidates": deduped_candidates,
    }
    raw_path.write_text(json.dumps(raw_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    deduped_path.write_text(json.dumps(deduped_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "candidate_events_raw": str(raw_path),
        "candidate_events_deduped": str(deduped_path),
    }


def write_json_outputs(
    output_dir: Path,
    knowledge_base: dict[str, Any],
) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    event_cases_dir = output_dir / "event_cases"
    event_cases_dir.mkdir(parents=True, exist_ok=True)
    for stale_path in event_cases_dir.glob("*.json"):
        stale_path.unlink()

    main_path = output_dir / "historical_event_knowledge_base.json"
    main_path.write_text(json.dumps(knowledge_base, ensure_ascii=False, indent=2), encoding="utf-8")

    event_case_paths = []
    for event in knowledge_base.get("events", []):
        event_id = str(event.get("event_id") or "unknown_event")
        event_path = event_cases_dir / f"{_safe_filename(event_id)}.json"
        event_path.write_text(json.dumps(event, ensure_ascii=False, indent=2), encoding="utf-8")
        event_case_paths.append(str(event_path))

    return {
        "knowledge_base_json": str(main_path),
        "event_cases_dir": str(event_cases_dir),
        "event_case_count": str(len(event_case_paths)),
    }


def write_run_report(output_dir: Path, run_report: dict[str, Any]) -> str:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "run_report.json"
    path.write_text(json.dumps(run_report, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def validate_knowledge_base(
    knowledge_base: dict[str, Any],
    windows: list[int],
) -> tuple[bool, list[str]]:
    issues: list[str] = []
    seen_ids: set[str] = set()
    required_event_keys = {
        "event_id",
        "observation_id",
        "event_instance_id",
        "parent_event_id",
        "asset_impact_id",
        "event_importance_score",
        "source_reliability_score",
        "trigger_date_confidence",
        "mapping_confidence",
        "production_ready",
        "market_scope",
        "event_theme",
        "event_name",
        "first_trigger",
        "asset",
        "signal",
        "price_data",
        "returns",
        "audit",
    }
    allowed_directions = {"bullish", "bearish", "uncertain"}

    events = knowledge_base.get("events")
    if not isinstance(events, list):
        return False, ["knowledge_base.events must be a list"]

    for index, event in enumerate(events):
        prefix = f"events[{index}]"
        missing_keys = sorted(required_event_keys - set(event.keys()))
        if missing_keys:
            issues.append(f"{prefix} missing keys: {', '.join(missing_keys)}")

        event_id = str(event.get("event_id") or "")
        if not event_id:
            issues.append(f"{prefix} missing event_id")
        elif event_id in seen_ids:
            issues.append(f"{prefix} duplicate event_id: {event_id}")
        seen_ids.add(event_id)

        for key in ("observation_id", "event_instance_id", "parent_event_id", "asset_impact_id"):
            if not str(event.get(key) or ""):
                issues.append(f"{prefix} missing {key}")
        if event.get("observation_id") != event.get("asset_impact_id"):
            issues.append(f"{prefix} observation_id must match asset_impact_id in the current schema")

        for key in ("event_importance_score", "source_reliability_score", "trigger_date_confidence", "mapping_confidence"):
            if event.get(key) is None:
                issues.append(f"{prefix} missing {key}")

        if (event.get("first_trigger") or {}).get("manual_check_required") and event.get("production_ready") is True:
            issues.append(f"{prefix} production_ready cannot be true while manual_check_required is true")

        asset = event.get("asset") or {}
        for key in ("asset_region", "asset_market", "asset_code"):
            if not asset.get(key):
                issues.append(f"{prefix} missing asset.{key}")
        if str(event.get("market_scope") or "").strip().lower() in {"a-share", "ashare", "china a-share"}:
            if asset.get("asset_region") != "China":
                issues.append(f"{prefix} A-share event must use asset_region=China")
            if str(asset.get("asset_market") or "") not in {"A-share ETF", "A-share equity", "QDII-FOF-LOF"}:
                issues.append(f"{prefix} A-share event must use supported China-tradable asset_market")
            if str(asset.get("asset_code") or "").upper() in {"GLD", "USO", "SOXX"}:
                issues.append(f"{prefix} A-share event cannot use US ETF asset_code={asset.get('asset_code')}")

        direction = (event.get("signal") or {}).get("direction")
        if direction not in allowed_directions:
            issues.append(f"{prefix} invalid signal.direction: {direction}")

        returns = event.get("returns") or {}
        for window in windows:
            key = f"return_{window}d"
            if key not in returns:
                issues.append(f"{prefix} missing returns.{key}")
        for key in ("max_return_120d", "max_drawdown_120d"):
            if key not in returns:
                issues.append(f"{prefix} missing returns.{key}")

    return not issues, issues


def _safe_filename(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_.-]+", "_", value.strip())
    return cleaned[:140] or "event"
