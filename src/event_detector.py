from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

try:
    from .asset_config import HistoricalLabConfig
except ImportError:  # Allows direct script execution from src/.
    from asset_config import HistoricalLabConfig


ALLOWED_DIRECTIONS = {"bullish", "bearish", "uncertain"}


def load_seed_events(seed_path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    if not seed_path.exists():
        return [], [f"Seed file not found: {seed_path}"]
    raw = json.loads(seed_path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)], warnings
    if isinstance(raw, dict) and isinstance(raw.get("events"), list):
        return [item for item in raw["events"] if isinstance(item, dict)], warnings
    return [], ["seed_events.json did not contain an events array"]


def load_candidate_events(candidate_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    if not candidate_path.exists():
        return {}, [], [f"Candidate file not found: {candidate_path}"]
    raw = json.loads(candidate_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("candidates"), list):
        return raw.get("methodology", {}), [item for item in raw["candidates"] if isinstance(item, dict)], warnings
    if isinstance(raw, list):
        return {}, [item for item in raw if isinstance(item, dict)], warnings
    return {}, [], ["event_candidates.json did not contain a candidates array"]


def deduplicate_candidates(candidates: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    deduped: list[dict[str, Any]] = []
    groups: dict[str, dict[str, Any]] = {}
    duplicate_records: list[dict[str, Any]] = []
    warnings: list[str] = []

    for candidate in candidates:
        key = _dedupe_key(candidate)
        if key not in groups:
            merged = dict(candidate)
            merged["dedupe_key"] = key
            merged["merged_candidate_ids"] = [_text(candidate.get("candidate_id"))]
            merged["additional_sources"] = _sources_from_candidate(candidate)
            groups[key] = merged
            deduped.append(merged)
            continue

        existing = groups[key]
        existing["merged_candidate_ids"].append(_text(candidate.get("candidate_id")))
        existing["additional_sources"] = _merge_sources(existing.get("additional_sources", []), _sources_from_candidate(candidate))
        existing["asset_impacts"] = _merge_asset_impacts(existing, candidate)
        existing["source_count"] = max(int(existing.get("source_count") or 0), int(candidate.get("source_count") or 0), len(existing["additional_sources"]))
        existing["news_verified"] = bool(existing.get("news_verified")) or bool(candidate.get("news_verified"))
        existing["manual_check_required"] = bool(existing.get("manual_check_required", True)) or bool(candidate.get("manual_check_required", True))
        existing["notes"] = _join_notes(existing.get("notes"), f"Deduped candidate: {candidate.get('candidate_id')}")
        duplicate_records.append({
            "dedupe_key": key,
            "kept_candidate_id": existing.get("candidate_id"),
            "merged_candidate_id": candidate.get("candidate_id"),
            "merged_event_name": candidate.get("event_name"),
        })

    if duplicate_records:
        warnings.append(f"Deduplicated {len(duplicate_records)} duplicate candidate(s).")
    return deduped, duplicate_records, warnings


def build_events_from_candidates(
    candidates: list[dict[str, Any]],
    config: HistoricalLabConfig,
) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    return _build_events(candidates, config, source_label="candidate")


def build_events_from_seeds(
    seeds: list[dict[str, Any]],
    config: HistoricalLabConfig,
) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    return _build_events(seeds, config, source_label="seed")


def _build_events(
    seeds: list[dict[str, Any]],
    config: HistoricalLabConfig,
    source_label: str,
) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    failed: list[dict[str, Any]] = []
    id_counts: dict[str, int] = {}

    for index, seed in enumerate(seeds, start=1):
        impacts = _asset_impacts_from_seed(seed)
        if not impacts:
            failed.append({
                f"{source_label}_index": index,
                "event_name": seed.get("event_name"),
                "issue": "candidate has no related_asset or asset_impacts",
            })
            continue

        try:
            parent_event_id = _parent_event_id(seed, index)
        except Exception:
            parent_event_id = f"unknown_parent_{index:03d}"

        for impact_index, impact in enumerate(impacts, start=1):
            try:
                event = _build_event(seed, config, index, impact, impact_index, parent_event_id)
            except Exception as exc:
                failed.append({
                    f"{source_label}_index": index,
                    "event_name": seed.get("event_name"),
                    "asset_impact": impact,
                    "issue": str(exc),
                })
                continue

            base_id = event["event_id"]
            id_counts[base_id] = id_counts.get(base_id, 0) + 1
            if id_counts[base_id] > 1:
                event["event_id"] = f"{base_id}_{id_counts[base_id]:03d}"
                warnings.append(f"Duplicate seed event_id adjusted: {base_id} -> {event['event_id']}")
            events.append(event)

    return events, warnings, failed


def _build_event(
    seed: dict[str, Any],
    config: HistoricalLabConfig,
    index: int,
    impact: dict[str, Any],
    impact_index: int,
    parent_event_id: str,
) -> dict[str, Any]:
    event_theme = _text(seed.get("event_theme") or "trump_related_events")
    if event_theme not in config.event_themes:
        raise ValueError(f"Unsupported event_theme: {event_theme}")

    asset_id = _text(impact.get("asset_id") or seed.get("related_asset") or seed.get("asset_id"))
    asset = config.get_asset(asset_id)
    if asset is None:
        raise ValueError(f"Unsupported related_asset: {asset_id}")

    trigger_date = _text(seed.get("first_trigger_date"))
    event_name = _text(seed.get("event_name"))
    direction = _text(impact.get("signal_direction") or seed.get("signal_direction") or "uncertain").lower()
    if direction not in ALLOWED_DIRECTIONS:
        direction = "uncertain"

    event_id = _text(impact.get("event_id") or seed.get("event_id")) or _make_event_id(trigger_date, asset_id, event_name, index)
    asset_impact_id = _text(impact.get("asset_impact_id")) or _make_asset_impact_id(parent_event_id, asset_id, impact_index)
    news_verified = bool(seed.get("news_verified", False))
    manual_check_required = bool(seed.get("manual_check_required", True))
    trigger_date_confidence = _float(seed.get("first_trigger_confidence"), 0.0)
    mapping_confidence = _float(
        impact.get("mapping_confidence"),
        _float(impact.get("signal_confidence"), _float(seed.get("signal_confidence"), 0.0)),
    )
    source_reliability_score = _source_reliability_score(seed)
    event_importance_score = _event_importance_score(seed)
    seed_notes = _join_notes(seed.get("notes"), impact.get("notes"))
    if _requires_proxy_caveat(asset.asset_market, asset.proxy_reason):
        seed_notes = _join_notes(seed_notes, f"Proxy caveat: {asset.proxy_reason}")
    additional_sources = seed.get("additional_sources")
    merged_candidate_ids = seed.get("merged_candidate_ids")
    selection_criteria = seed.get("selection_criteria")

    return {
        "event_id": event_id,
        "observation_id": asset_impact_id,
        "event_instance_id": parent_event_id,
        "parent_event_id": parent_event_id,
        "asset_impact_id": asset_impact_id,
        "event_importance_score": event_importance_score,
        "source_reliability_score": source_reliability_score,
        "trigger_date_confidence": trigger_date_confidence,
        "mapping_confidence": mapping_confidence,
        "production_ready": _production_ready(seed, manual_check_required),
        "market_scope": config.market_scope,
        "event_theme": event_theme,
        "event_name": event_name,
        "first_trigger": {
            "date": trigger_date,
            "title": _text(seed.get("first_trigger_title")),
            "source": _text(seed.get("source")),
            "url": _text(seed.get("url")),
            "summary": _text(seed.get("summary")),
            "confidence": trigger_date_confidence,
            "manual_check_required": manual_check_required,
            "additional_sources": additional_sources if isinstance(additional_sources, list) else _sources_from_candidate(seed),
        },
        "asset": {
            "asset_id": asset.asset_id,
            "asset_name": asset.asset_name,
            "asset_region": asset.asset_region,
            "asset_market": asset.asset_market,
            "asset_code": asset.asset_code,
            "exchange": asset.exchange,
            "data_source": asset.data_source,
            "proxy_reason": asset.proxy_reason,
            "asset_proxy_reason": asset.asset_proxy_reason,
        },
        "asset_impact": {
            "asset_impact_id": asset_impact_id,
            "parent_event_id": parent_event_id,
            "asset_id": asset.asset_id,
            "impact_summary": _text(impact.get("impact_summary")),
            "mapping_confidence": mapping_confidence,
        },
        "signal": {
            "direction": direction,
            "reasoning": _text(impact.get("reasoning") or seed.get("reasoning")),
            "confidence": _float(impact.get("signal_confidence"), _float(seed.get("signal_confidence"), 0.0)),
        },
        "price_data": {
            "frequency": config.price_frequency,
            "source": None,
            "entry_rule": _entry_rule_for_scope(config.market_scope),
            "entry_date": None,
            "entry_price": None,
            "price_check_required": True,
        },
        "returns": _empty_returns(config.return_windows_trading_days),
        "audit": {
            "news_verified": news_verified,
            "price_verified": False,
            "source_count": int(seed.get("source_count") or 0),
            "source_quality": _text(seed.get("source_quality")),
            "selection_criteria": selection_criteria if isinstance(selection_criteria, list) else [],
            "merged_candidate_ids": merged_candidate_ids if isinstance(merged_candidate_ids, list) else [_text(seed.get("candidate_id"))],
            "notes": seed_notes,
        },
    }


def _dedupe_key(candidate: dict[str, Any]) -> str:
    date_part = _text(candidate.get("first_trigger_date"))
    asset_part = _asset_part_for_dedupe(candidate)
    title = _text(candidate.get("event_name") or candidate.get("first_trigger_title"))
    words = [word for word in re.findall(r"[a-z0-9]+", title.lower()) if len(word) > 2]
    common_words = {
        "the", "and", "for", "with", "from", "that", "says", "announces", "announced",
        "trump", "policy", "event", "market",
    }
    keywords = "_".join(word for word in words if word not in common_words)[:40]
    if "tariff" in title.lower() and date_part == "2025-04-02":
        keywords = "reciprocal_tariffs"
        asset_part = "policy_multi_asset"
    return f"{date_part}|{asset_part}|{keywords}"


def _asset_part_for_dedupe(candidate: dict[str, Any]) -> str:
    asset_ids = _asset_ids_from_candidate(candidate)
    if asset_ids:
        return "+".join(sorted(asset_ids))
    return _text(candidate.get("related_asset") or candidate.get("asset_id"))


def _asset_ids_from_candidate(candidate: dict[str, Any]) -> list[str]:
    impacts = candidate.get("asset_impacts")
    asset_ids: list[str] = []
    if isinstance(impacts, list):
        for impact in impacts:
            if not isinstance(impact, dict):
                continue
            asset_id = _text(impact.get("asset_id") or impact.get("related_asset") or impact.get("asset"))
            if asset_id and asset_id not in asset_ids:
                asset_ids.append(asset_id)
    legacy_asset = _text(candidate.get("related_asset") or candidate.get("asset_id"))
    if legacy_asset and legacy_asset not in asset_ids:
        asset_ids.append(legacy_asset)
    return asset_ids


def _asset_impacts_from_seed(seed: dict[str, Any]) -> list[dict[str, Any]]:
    raw_impacts = seed.get("asset_impacts")
    impacts: list[dict[str, Any]] = []
    if isinstance(raw_impacts, list):
        for item in raw_impacts:
            if not isinstance(item, dict):
                continue
            asset_id = _text(item.get("asset_id") or item.get("related_asset") or item.get("asset"))
            if not asset_id:
                continue
            impact = dict(item)
            impact["asset_id"] = asset_id
            impact.setdefault("signal_direction", seed.get("signal_direction"))
            impact.setdefault("signal_confidence", seed.get("signal_confidence"))
            impact.setdefault("reasoning", seed.get("reasoning"))
            impacts.append(impact)
    if impacts:
        return impacts
    legacy_asset = _text(seed.get("related_asset") or seed.get("asset_id"))
    if not legacy_asset:
        return []
    return [{
        "asset_id": legacy_asset,
        "signal_direction": seed.get("signal_direction"),
        "signal_confidence": seed.get("signal_confidence"),
        "reasoning": seed.get("reasoning"),
        "impact_summary": seed.get("summary"),
    }]


def _merge_asset_impacts(existing: dict[str, Any], incoming: dict[str, Any]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for candidate in (existing, incoming):
        for impact in _asset_impacts_from_seed(candidate):
            asset_id = _text(impact.get("asset_id"))
            if not asset_id or asset_id in seen:
                continue
            seen.add(asset_id)
            merged.append(impact)
    return merged


def _parent_event_id(seed: dict[str, Any], index: int) -> str:
    explicit = _text(seed.get("parent_event_id") or seed.get("event_instance_id"))
    if explicit:
        return explicit
    return _make_parent_event_id(_text(seed.get("first_trigger_date")), _text(seed.get("event_name")), index)


def _sources_from_candidate(candidate: dict[str, Any]) -> list[dict[str, str]]:
    sources: list[dict[str, str]] = []
    source = _text(candidate.get("source"))
    url = _text(candidate.get("url"))
    title = _text(candidate.get("first_trigger_title"))
    if source or url:
        sources.append({"source": source, "url": url, "title": title})

    extra_sources = candidate.get("additional_sources")
    if isinstance(extra_sources, list):
        for item in extra_sources:
            if not isinstance(item, dict):
                continue
            extra_source = _text(item.get("source"))
            extra_url = _text(item.get("url"))
            extra_title = _text(item.get("title"))
            if extra_source or extra_url:
                sources.append({"source": extra_source, "url": extra_url, "title": extra_title})
    return _merge_sources([], sources)


def _merge_sources(existing: list[dict[str, str]], incoming: list[dict[str, str]]) -> list[dict[str, str]]:
    merged: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in [*existing, *incoming]:
        if not isinstance(item, dict):
            continue
        key = _text(item.get("url")) or f"{_text(item.get('source'))}|{_text(item.get('title'))}"
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append({
            "source": _text(item.get("source")),
            "url": _text(item.get("url")),
            "title": _text(item.get("title")),
        })
    return merged


def _join_notes(first: Any, second: Any) -> str:
    parts = [_text(first), _text(second)]
    return " | ".join(part for part in parts if part)


def _empty_returns(windows: list[int]) -> dict[str, Any]:
    output = {f"return_{window}d": None for window in windows}
    output["max_return_120d"] = None
    output["max_drawdown_120d"] = None
    return output


def _entry_rule_for_scope(market_scope: str) -> str:
    if market_scope.strip().lower() in {"a-share", "ashare", "china a-share"}:
        return "first_china_trading_day_open_after_event"
    return "next_trading_day_open"


def _requires_proxy_caveat(asset_market: str, proxy_reason: str) -> bool:
    combined = f"{asset_market} {proxy_reason}".lower()
    return any(term in combined for term in ("qdii", "lof", "nav", "premium", "discount", "折溢价"))


def _source_reliability_score(seed: dict[str, Any]) -> float:
    explicit = seed.get("source_reliability_score")
    if explicit is not None:
        return _round_score(_float(explicit, 0.0))

    quality = _text(seed.get("source_quality")).lower()
    source_count = int(seed.get("source_count") or 0)
    url = _text(seed.get("url"))
    score = 0.0
    if seed.get("news_verified"):
        score += 0.2
    if "official_plus" in quality:
        score += 0.45
    elif "official" in quality:
        score += 0.4
    elif "company_filing" in quality:
        score += 0.35
    elif "financial_news" in quality:
        score += 0.25
    elif quality:
        score += 0.15

    if source_count >= 3:
        score += 0.25
    elif source_count == 2:
        score += 0.2
    elif source_count == 1:
        score += 0.1
    if url.startswith("http"):
        score += 0.1
    return _round_score(score)


def _event_importance_score(seed: dict[str, Any]) -> float:
    explicit = seed.get("event_importance_score")
    if explicit is not None:
        return _round_score(_float(explicit, 0.0))

    criteria = seed.get("selection_criteria")
    normalized = [str(item).strip().lower() for item in criteria] if isinstance(criteria, list) else []
    score = 0.25
    score += min(len(normalized), 4) * 0.07
    if any(item in normalized for item in ("abnormal_price_movement", "market_moving_financial_news", "market_moving_official_statement")):
        score += 0.15
    if any(item in normalized for item in ("war_geopolitics", "sanctions", "tariffs", "export_controls", "monetary_policy", "supply", "demand")):
        score += 0.15
    if int(seed.get("source_count") or 0) >= 2:
        score += 0.1
    score += min(_float(seed.get("signal_confidence"), 0.0), 1.0) * 0.1
    return _round_score(score)


def _production_ready(seed: dict[str, Any], manual_check_required: bool) -> bool:
    if manual_check_required:
        return False
    return bool(seed.get("production_ready", False))


def _round_score(value: float) -> float:
    return round(max(0.0, min(float(value), 1.0)), 3)


def _make_event_id(trigger_date: str, asset_id: str, event_name: str, index: int) -> str:
    date_part = re.sub(r"[^0-9]", "", trigger_date) or "unknown_date"
    slug = _slugify(event_name)[:64] or "event"
    return f"{date_part}_{asset_id}_{slug}_{index:03d}"


def _make_parent_event_id(trigger_date: str, event_name: str, index: int) -> str:
    date_part = re.sub(r"[^0-9]", "", trigger_date) or "unknown_date"
    slug = _slugify(event_name)[:72] or "event"
    return f"{date_part}_{slug}_{index:03d}"


def _make_asset_impact_id(parent_event_id: str, asset_id: str, impact_index: int) -> str:
    return f"{parent_event_id}_{asset_id}_{impact_index:02d}"


def _slugify(value: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9]+", "_", value.strip().lower())
    return text.strip("_")


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _float(value: Any, fallback: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback
