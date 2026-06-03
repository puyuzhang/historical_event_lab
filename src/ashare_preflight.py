from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

try:
    from .price_loader import PriceLoader, filter_bars, parse_date
except ImportError:  # Allows direct script execution from src/.
    from price_loader import PriceLoader, filter_bars, parse_date


US_BENCHMARK_CODES = {"GLD", "USO", "SOXX"}
SUPPORTED_ASHARE_MARKETS = {"A-share ETF", "A-share equity", "QDII-FOF-LOF"}


@dataclass
class PriceFileStatus:
    asset_id: str
    asset_code: str
    exchange: str
    path: str
    rows: int
    first_date: str | None
    last_date: str | None
    source: str | None
    warnings: list[str]
    errors: list[str]


def is_ashare_scope(market_scope: str) -> bool:
    return str(market_scope).strip().lower() in {"a-share", "ashare", "china a-share"}


def validate_ashare_config(config: Any) -> list[str]:
    issues: list[str] = []
    if not is_ashare_scope(config.market_scope):
        return issues

    for asset_id, asset in config.assets.items():
        code = str(asset.asset_code).strip().upper()
        exchange = str(asset.exchange).strip().upper()
        if code in {"", "TODO", "TBD", "待确认"}:
            issues.append(f"{asset_id}: asset_code is not confirmed")
        if exchange in {"", "TODO", "TBD", "待确认"}:
            issues.append(f"{asset_id}: exchange is not confirmed")
        if code in US_BENCHMARK_CODES:
            issues.append(f"{asset_id}: asset_code uses blocked US benchmark {code}")
        if asset.asset_region != "China":
            issues.append(f"{asset_id}: asset_region must be China")
        if asset.asset_market not in SUPPORTED_ASHARE_MARKETS:
            issues.append(f"{asset_id}: unsupported asset_market {asset.asset_market}")
        if not asset.local_csv_name:
            issues.append(f"{asset_id}: local_csv_name is required")
    return issues


def ensure_ashare_price_files(
    config: Any,
    raw_prices_dir: Path,
    loader: PriceLoader,
    *,
    start: date,
    end: date,
    min_rows: int = 1000,
) -> list[PriceFileStatus]:
    statuses: list[PriceFileStatus] = []
    if not is_ashare_scope(config.market_scope):
        return statuses

    config_issues = validate_ashare_config(config)
    if config_issues:
        raise RuntimeError("Invalid A-share proxy config: " + "; ".join(config_issues))

    raw_prices_dir.mkdir(parents=True, exist_ok=True)
    for asset_id, asset in config.assets.items():
        filename = Path(str(asset.local_csv_name)).name
        path = raw_prices_dir / filename
        status = _read_price_file_status(asset_id, asset.asset_code, asset.exchange, path)
        if _has_sufficient_rows(status, min_rows):
            statuses.append(status)
            continue

        result = loader._load_akshare_prices(
            asset.asset_code,
            start,
            end,
            asset_market=asset.asset_market,
            exchange=asset.exchange,
        )
        source = result.source
        warnings = list(result.warnings)
        errors = list(result.errors)
        if not result.bars:
            eastmoney_result = loader._load_eastmoney_prices(asset.asset_code, start, end, exchange=asset.exchange)
            source = eastmoney_result.source
            warnings.extend(eastmoney_result.warnings)
            errors.extend(eastmoney_result.errors)
            result = eastmoney_result

        if not result.bars:
            errors = errors or ["no_ashare_price_rows"]
            raise RuntimeError(
                f"A-share price CSV {path} has {status.rows} row(s), and remote fetch failed for "
                f"{asset_id} {asset.asset_code}.{asset.exchange}: {'; '.join(errors)}"
            )

        _write_price_csv(path, result.bars)
        refreshed_status = _read_price_file_status(asset_id, asset.asset_code, asset.exchange, path)
        refreshed_status.source = source
        refreshed_status.warnings.extend(warnings)
        refreshed_status.errors.extend(errors)
        if not _has_sufficient_rows(refreshed_status, min_rows):
            raise RuntimeError(
                f"A-share price CSV {path} still has only {refreshed_status.rows} row(s) after fetch; "
                f"expected at least {min_rows}."
            )
        statuses.append(refreshed_status)
    return statuses


def _read_price_file_status(asset_id: str, asset_code: str, exchange: str, path: Path) -> PriceFileStatus:
    warnings: list[str] = []
    errors: list[str] = []
    rows = 0
    first_date: str | None = None
    last_date: str | None = None

    if not path.exists():
        return PriceFileStatus(asset_id, asset_code, exchange, str(path), 0, None, None, None, warnings, ["price_csv_missing"])

    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                day = parse_date(row.get("date") or row.get("日期"))
                if day is None:
                    continue
                rows += 1
                if first_date is None:
                    first_date = day.isoformat()
                last_date = day.isoformat()
    except Exception as exc:
        errors.append(f"price_csv_read_failed:{exc}")

    if rows == 0:
        errors.append("price_csv_has_no_rows")
    return PriceFileStatus(asset_id, asset_code, exchange, str(path), rows, first_date, last_date, None, warnings, errors)


def _has_sufficient_rows(status: PriceFileStatus, min_rows: int) -> bool:
    return status.rows >= min_rows and not any(error == "price_csv_read_failed" for error in status.errors)


def _write_price_csv(path: Path, bars: list[dict[str, Any]]) -> None:
    sorted_bars = filter_bars(
        bars,
        parse_date(bars[0]["date"]) or date.min,
        parse_date(bars[-1]["date"]) or date.max,
    )
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["date", "open", "high", "low", "close", "volume"])
        writer.writeheader()
        for bar in sorted_bars:
            writer.writerow({
                "date": bar.get("date"),
                "open": bar.get("open"),
                "high": bar.get("high"),
                "low": bar.get("low"),
                "close": bar.get("close"),
                "volume": bar.get("volume"),
            })
