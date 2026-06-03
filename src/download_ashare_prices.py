from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

CURRENT_DIR = Path(__file__).resolve().parent
if str(CURRENT_DIR) not in sys.path:
    sys.path.insert(0, str(CURRENT_DIR))

from asset_config import load_config
from price_loader import PriceLoadResult, PriceLoader, filter_bars, parse_date


BASE_DIR = Path(__file__).resolve().parents[1]
CONFIG_DIR = BASE_DIR / "config"
DATA_DIR = BASE_DIR / "data"
RAW_PRICES_DIR = DATA_DIR / "raw_prices"


def main() -> int:
    parser = argparse.ArgumentParser(description="Download A-share proxy daily OHLCV CSV files.")
    parser.add_argument("--start", default="2020-01-01", help="Start date, YYYY-MM-DD.")
    parser.add_argument("--end", default=date.today().isoformat(), help="End date, YYYY-MM-DD.")
    args = parser.parse_args()

    start = _require_date(args.start, "start")
    end = _require_date(args.end, "end")
    config = load_config(CONFIG_DIR / "ashare_assets.json")
    loader = PriceLoader(RAW_PRICES_DIR, cache_raw_prices=True)
    RAW_PRICES_DIR.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "market_scope": config.market_scope,
        "assets": {},
    }
    failed = False

    for asset_id, asset in config.assets.items():
        result = _fetch_remote_prices(loader, asset.asset_code, start, end, asset.asset_market, asset.exchange)
        output_name = asset.local_csv_name or f"{asset.asset_code}.csv"
        output_path = RAW_PRICES_DIR / Path(output_name).name
        if result.bars:
            _write_price_csv(output_path, result.bars)
        else:
            failed = True
        manifest["assets"][asset_id] = {
            "asset_name": asset.asset_name,
            "asset_code": asset.asset_code,
            "exchange": asset.exchange,
            "asset_market": asset.asset_market,
            "local_csv_name": output_path.name,
            "source": result.source,
            "rows": len(result.bars),
            "first_date": result.bars[0]["date"] if result.bars else None,
            "last_date": result.bars[-1]["date"] if result.bars else None,
            "warnings": result.warnings,
            "errors": result.errors,
        }

    manifest_path = RAW_PRICES_DIR / "ashare_price_source_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 1 if failed else 0


def _fetch_remote_prices(
    loader: PriceLoader,
    symbol: str,
    start: date,
    end: date,
    asset_market: str,
    exchange: str,
) -> PriceLoadResult:
    akshare_result = loader._load_akshare_prices(
        str(symbol),
        start,
        end,
        asset_market=asset_market,
        exchange=exchange,
    )
    if akshare_result.bars:
        return akshare_result

    eastmoney_result = loader._load_eastmoney_prices(str(symbol), start, end, exchange=exchange)
    if eastmoney_result.bars:
        eastmoney_result.warnings = [*akshare_result.warnings, *eastmoney_result.warnings]
        return eastmoney_result

    return PriceLoadResult(
        symbol=str(symbol),
        bars=[],
        source=None,
        warnings=[*akshare_result.warnings, *eastmoney_result.warnings],
        errors=[*akshare_result.errors, *eastmoney_result.errors] or ["no_remote_ashare_price_data"],
    )


def _write_price_csv(path: Path, bars: list[dict[str, Any]]) -> None:
    filtered = filter_bars(bars, parse_date(bars[0]["date"]) or date.min, parse_date(bars[-1]["date"]) or date.max)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["date", "open", "high", "low", "close", "volume"])
        writer.writeheader()
        for bar in filtered:
            writer.writerow({
                "date": bar.get("date"),
                "open": bar.get("open"),
                "high": bar.get("high"),
                "low": bar.get("low"),
                "close": bar.get("close"),
                "volume": bar.get("volume"),
            })


def _require_date(value: str, label: str) -> date:
    day = parse_date(value)
    if day is None:
        raise ValueError(f"Invalid {label} date: {value}")
    return day


if __name__ == "__main__":
    raise SystemExit(main())
