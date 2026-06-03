from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


DEFAULT_RETURN_WINDOWS = [1, 3, 5, 10, 20, 60, 120]


@dataclass(frozen=True)
class AssetConfig:
    asset_id: str
    asset_name: str
    asset_region: str
    asset_market: str
    asset_code: str
    price_symbol: str
    exchange: str
    data_source: str
    proxy_reason: str
    local_csv_name: str | None = None

    @property
    def asset_proxy_reason(self) -> str:
        return self.proxy_reason


@dataclass(frozen=True)
class HistoricalLabConfig:
    version: str
    market_scope: str
    assets: dict[str, AssetConfig]
    event_themes: list[str]
    price_frequency: str
    return_windows_trading_days: list[int]
    price_loader: dict[str, Any]

    def get_asset(self, asset_id: str) -> AssetConfig | None:
        return self.assets.get(asset_id)


def _require_text(raw: dict[str, Any], key: str, context: str) -> str:
    value = raw.get(key)
    if value is None or str(value).strip() == "":
        raise ValueError(f"Missing required {context}.{key}")
    return str(value).strip()


def _optional_text(raw: dict[str, Any], key: str, fallback: str = "") -> str:
    value = raw.get(key)
    if value is None:
        return fallback
    text = str(value).strip()
    return text if text else fallback


def load_config(config_path: Path) -> HistoricalLabConfig:
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    assets: dict[str, AssetConfig] = {}
    raw_assets = raw.get("assets", [])
    if isinstance(raw_assets, dict):
        asset_items = []
        for asset_id, item in raw_assets.items():
            if isinstance(item, dict):
                normalized_item = dict(item)
                normalized_item.setdefault("asset_id", asset_id)
                asset_items.append(normalized_item)
    else:
        asset_items = [item for item in raw_assets if isinstance(item, dict)]

    for item in asset_items:
        asset_code = _require_text(item, "asset_code", "asset")
        asset = AssetConfig(
            asset_id=_require_text(item, "asset_id", "asset"),
            asset_name=_require_text(item, "asset_name", "asset"),
            asset_region=_require_text(item, "asset_region", "asset"),
            asset_market=_require_text(item, "asset_market", "asset"),
            asset_code=asset_code,
            price_symbol=_optional_text(item, "price_symbol", asset_code),
            exchange=_optional_text(item, "exchange", "TODO"),
            data_source=_optional_text(item, "data_source", "local_csv_or_manual_csv"),
            proxy_reason=_optional_text(item, "proxy_reason", _optional_text(item, "asset_proxy_reason")),
            local_csv_name=_optional_text(item, "local_csv_name") or None,
        )
        if asset.asset_id in assets:
            raise ValueError(f"Duplicate asset_id in config: {asset.asset_id}")
        assets[asset.asset_id] = asset

    if not assets:
        raise ValueError(f"{config_path.name} must define at least one asset")

    windows = raw.get("return_windows_trading_days", DEFAULT_RETURN_WINDOWS)
    normalized_windows = [int(window) for window in windows]

    return HistoricalLabConfig(
        version=str(raw.get("version", "0.1")),
        market_scope=str(raw.get("market_scope", "Global")).strip() or "Global",
        assets=assets,
        event_themes=[str(theme) for theme in raw.get("event_themes", [])],
        price_frequency=str(raw.get("price_frequency", "daily")),
        return_windows_trading_days=normalized_windows,
        price_loader=dict(raw.get("price_loader", {})),
    )
