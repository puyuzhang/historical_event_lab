from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

try:
    from .price_loader import parse_date, safe_float
except ImportError:  # Allows direct script execution from src/.
    from price_loader import parse_date, safe_float


@dataclass
class ReturnCalculationResult:
    entry_date: str | None
    entry_price: float | None
    returns: dict[str, float | None]
    price_verified: bool
    price_check_required: bool
    fallback_price_used: bool
    issues: list[str]


def calculate_forward_returns(
    first_trigger_date: str,
    bars: list[dict[str, Any]],
    windows: list[int],
) -> ReturnCalculationResult:
    trigger_day = parse_date(first_trigger_date)
    returns = _empty_returns(windows)
    if trigger_day is None:
        return ReturnCalculationResult(
            entry_date=None,
            entry_price=None,
            returns=returns,
            price_verified=False,
            price_check_required=True,
            fallback_price_used=False,
            issues=[f"Invalid first_trigger.date: {first_trigger_date}"],
        )

    sorted_bars = _sorted_bars(bars)
    if not sorted_bars:
        return ReturnCalculationResult(
            entry_date=None,
            entry_price=None,
            returns=returns,
            price_verified=False,
            price_check_required=True,
            fallback_price_used=False,
            issues=["No daily price bars available."],
        )

    entry_index = _find_next_tradable_index(sorted_bars, trigger_day)
    if entry_index is None:
        return ReturnCalculationResult(
            entry_date=None,
            entry_price=None,
            returns=returns,
            price_verified=False,
            price_check_required=True,
            fallback_price_used=False,
            issues=["No tradable day found after first_trigger.date."],
        )

    entry_bar = sorted_bars[entry_index]
    entry_open = safe_float(entry_bar.get("open"))
    entry_close = safe_float(entry_bar.get("close"))
    fallback_used = False
    issues: list[str] = []
    if entry_open is not None:
        entry_price = entry_open
    elif entry_close is not None:
        entry_price = entry_close
        fallback_used = True
        issues.append("Entry open price missing; used entry close price fallback.")
    else:
        return ReturnCalculationResult(
            entry_date=entry_bar.get("date"),
            entry_price=None,
            returns=returns,
            price_verified=False,
            price_check_required=True,
            fallback_price_used=False,
            issues=["Entry bar has neither open nor close price."],
        )

    for window in windows:
        target_index = entry_index + int(window)
        key = f"return_{window}d"
        if target_index >= len(sorted_bars):
            issues.append(f"Insufficient future bars for {key}.")
            continue
        close_price = safe_float(sorted_bars[target_index].get("close"))
        if close_price is None:
            issues.append(f"Missing close price for {key}.")
            continue
        returns[key] = _round_return(close_price / entry_price - 1)

    max_window = 120
    if entry_index + max_window >= len(sorted_bars):
        issues.append("Insufficient future bars for max_return_120d and max_drawdown_120d.")
    else:
        window_bars = sorted_bars[entry_index:entry_index + max_window + 1]
        closes = [safe_float(bar.get("close")) for bar in window_bars]
        if any(close is None for close in closes):
            issues.append("Missing close price inside 120-trading-day window.")
        else:
            typed_closes = [float(close) for close in closes if close is not None]
            returns["max_return_120d"] = _round_return(max(typed_closes) / entry_price - 1)
            returns["max_drawdown_120d"] = _round_return(_max_drawdown(entry_price, typed_closes))

    forward_return_values = [
        value
        for key, value in returns.items()
        if key.startswith("return_")
    ]
    price_verified = entry_price is not None and any(value is not None for value in forward_return_values)
    return ReturnCalculationResult(
        entry_date=entry_bar.get("date"),
        entry_price=round(entry_price, 6),
        returns=returns,
        price_verified=price_verified,
        price_check_required=any(value is None for value in returns.values()),
        fallback_price_used=fallback_used,
        issues=issues,
    )


def _empty_returns(windows: list[int]) -> dict[str, float | None]:
    output: dict[str, float | None] = {f"return_{window}d": None for window in windows}
    output["max_return_120d"] = None
    output["max_drawdown_120d"] = None
    return output


def _sorted_bars(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clean_bars = [bar for bar in bars if parse_date(bar.get("date")) is not None]
    return sorted(clean_bars, key=lambda bar: str(bar.get("date")))


def _find_next_tradable_index(bars: list[dict[str, Any]], trigger_day: date) -> int | None:
    for index, bar in enumerate(bars):
        bar_day = parse_date(bar.get("date"))
        if bar_day is not None and bar_day > trigger_day:
            return index
    return None


def _max_drawdown(entry_price: float, closes: list[float]) -> float:
    peak = entry_price
    max_drawdown = 0.0
    for close in closes:
        peak = max(peak, close)
        drawdown = close / peak - 1
        max_drawdown = min(max_drawdown, drawdown)
    return max_drawdown


def _round_return(value: float) -> float:
    return round(value, 6)
