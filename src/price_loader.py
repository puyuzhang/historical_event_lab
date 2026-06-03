from __future__ import annotations

import csv
import json
import math
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any


@dataclass
class PriceLoadResult:
    symbol: str
    bars: list[dict[str, Any]]
    source: str | None
    warnings: list[str]
    errors: list[str]
    raw_path: str | None = None


EASTMONEY_FIELDS1 = "f1,f2,f3,f4,f5,f6"
EASTMONEY_FIELDS2 = "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"


def parse_date(value: Any) -> date | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) == 8 and text.isdigit():
        try:
            return date(int(text[:4]), int(text[4:6]), int(text[6:8]))
        except ValueError:
            return None
    if "T" in text:
        text = text.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(text).date()
        except ValueError:
            return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def safe_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _date_to_epoch(day: date) -> int:
    return int(datetime.combine(day, time.min, tzinfo=timezone.utc).timestamp())


def _normalize_keys(row: dict[str, Any]) -> dict[str, Any]:
    return {str(key).strip().lower().replace(" ", "_"): value for key, value in row.items()}


def normalize_bar(row: dict[str, Any]) -> dict[str, Any] | None:
    normalized = _normalize_keys(row)
    day = parse_date(
        normalized.get("date")
        or normalized.get("日期")
        or normalized.get("time")
        or normalized.get("timestamp")
        or normalized.get("datetime")
    )
    close = safe_float(
        normalized.get("close")
        or normalized.get("收盘")
        or normalized.get("adj_close")
        or normalized.get("adjclose")
    )
    if day is None or close is None:
        return None
    return {
        "date": day.isoformat(),
        "open": safe_float(normalized.get("open") or normalized.get("开盘")),
        "high": safe_float(normalized.get("high") or normalized.get("最高")),
        "low": safe_float(normalized.get("low") or normalized.get("最低")),
        "close": close,
        "volume": safe_float(normalized.get("volume") or normalized.get("成交量")),
    }


def filter_bars(bars: list[dict[str, Any]], start: date, end: date) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []
    for bar in bars:
        day = parse_date(bar.get("date"))
        if day is not None and start <= day <= end:
            filtered.append(bar)
    return sorted(filtered, key=lambda item: item["date"])


class PriceLoader:
    def __init__(self, raw_prices_dir: Path, cache_raw_prices: bool = True):
        self.raw_prices_dir = raw_prices_dir
        self.cache_raw_prices = cache_raw_prices

    def load_prices(self, symbol: str, start: date, end: date) -> PriceLoadResult:
        normalized_symbol = str(symbol).strip().upper()
        warnings: list[str] = []

        local_result = self._load_local_prices(normalized_symbol, start, end)
        warnings.extend(local_result.warnings)
        if local_result.bars:
            return local_result

        yfinance_result = self._load_yfinance_prices(normalized_symbol, start, end)
        warnings.extend(yfinance_result.warnings)
        if yfinance_result.bars:
            return yfinance_result

        stooq_result = self._load_stooq_prices(normalized_symbol, start, end)
        warnings.extend(stooq_result.warnings)
        if stooq_result.bars:
            stooq_result.warnings = warnings
            return stooq_result

        yahoo_result = self._load_yahoo_chart_prices(normalized_symbol, start, end)
        warnings.extend(yahoo_result.warnings)
        if yahoo_result.bars:
            yahoo_result.warnings = warnings
            return yahoo_result

        errors = []
        errors.extend(local_result.errors)
        errors.extend(yfinance_result.errors)
        errors.extend(stooq_result.errors)
        errors.extend(yahoo_result.errors)
        return PriceLoadResult(
            symbol=normalized_symbol,
            bars=[],
            source=None,
            warnings=warnings,
            errors=errors or ["no_daily_price_data"],
        )

    def load_ashare_prices(
        self,
        symbol: str,
        start: date,
        end: date,
        *,
        local_filenames: list[str] | None = None,
        asset_market: str = "",
        exchange: str = "",
    ) -> PriceLoadResult:
        normalized_symbol = str(symbol).strip().upper()
        if _is_unconfirmed_symbol(normalized_symbol):
            return PriceLoadResult(
                symbol=normalized_symbol,
                bars=[],
                source=None,
                warnings=[
                    "A-share proxy asset_code is TODO/unconfirmed; skipped price loading and did not use US ETF fallback."
                ],
                errors=["ashare_proxy_code_unconfirmed"],
            )

        warnings: list[str] = []
        local_result = self._load_local_prices(normalized_symbol, start, end, local_filenames=local_filenames)
        warnings.extend(local_result.warnings)
        if local_result.bars:
            return local_result

        akshare_result = self._load_akshare_prices(
            normalized_symbol,
            start,
            end,
            asset_market=asset_market,
            exchange=exchange,
        )
        warnings.extend(akshare_result.warnings)
        if akshare_result.bars:
            akshare_result.warnings = warnings
            return akshare_result

        eastmoney_result = self._load_eastmoney_prices(
            normalized_symbol,
            start,
            end,
            exchange=exchange,
        )
        warnings.extend(eastmoney_result.warnings)
        if eastmoney_result.bars:
            eastmoney_result.warnings = warnings
            return eastmoney_result

        errors = []
        errors.extend(local_result.errors)
        errors.extend(akshare_result.errors)
        errors.extend(eastmoney_result.errors)
        return PriceLoadResult(
            symbol=normalized_symbol,
            bars=[],
            source=None,
            warnings=warnings,
            errors=errors or ["no_ashare_daily_price_data"],
        )

    def _load_local_prices(
        self,
        symbol: str,
        start: date,
        end: date,
        local_filenames: list[str] | None = None,
    ) -> PriceLoadResult:
        warnings: list[str] = []
        candidates: list[Path] = []
        for filename in local_filenames or []:
            safe_name = Path(str(filename).strip()).name
            if safe_name:
                candidates.append(self.raw_prices_dir / safe_name)
        candidates.extend([
            self.raw_prices_dir / f"{symbol}.csv",
            self.raw_prices_dir / f"{symbol.lower()}.csv",
            self.raw_prices_dir / f"{symbol}.json",
            self.raw_prices_dir / f"{symbol.lower()}.json",
        ])
        seen: set[Path] = set()
        for path in candidates:
            if path in seen:
                continue
            seen.add(path)
            if not path.exists():
                continue
            try:
                bars = self._read_price_file(path)
                filtered = filter_bars(bars, start, end)
                return PriceLoadResult(
                    symbol=symbol,
                    bars=filtered,
                    source=f"local_raw_prices:{path.name}",
                    warnings=warnings,
                    errors=[] if filtered else [f"local_price_file_has_no_bars_in_range:{path.name}"],
                    raw_path=str(path),
                )
            except Exception as exc:
                warnings.append(f"Failed to read local price file {path.name}: {exc}")
        return PriceLoadResult(
            symbol=symbol,
            bars=[],
            source=None,
            warnings=warnings,
            errors=["local_price_file_not_found"],
        )

    def _read_price_file(self, path: Path) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        if path.suffix.lower() == ".csv":
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = [dict(row) for row in csv.DictReader(handle)]
        elif path.suffix.lower() == ".json":
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                rows = [item for item in raw if isinstance(item, dict)]
            elif isinstance(raw, dict):
                for key in ("bars", "prices", "data"):
                    value = raw.get(key)
                    if isinstance(value, list):
                        rows = [item for item in value if isinstance(item, dict)]
                        break
        return [bar for row in rows if (bar := normalize_bar(row)) is not None]

    def _load_yfinance_prices(self, symbol: str, start: date, end: date) -> PriceLoadResult:
        try:
            import yfinance as yf  # type: ignore
        except ImportError:
            return PriceLoadResult(
                symbol=symbol,
                bars=[],
                source=None,
                warnings=["Optional dependency yfinance is not installed; skipped yfinance daily price fetch."],
                errors=["missing_yfinance"],
            )

        try:
            ticker = yf.Ticker(symbol)
            frame = ticker.history(
                start=start.isoformat(),
                end=(end + timedelta(days=1)).isoformat(),
                interval="1d",
                auto_adjust=False,
            )
            bars: list[dict[str, Any]] = []
            for index, row in frame.iterrows():
                day = parse_date(index)
                close = safe_float(row.get("Close"))
                if day is None or close is None:
                    continue
                bars.append({
                    "date": day.isoformat(),
                    "open": safe_float(row.get("Open")),
                    "high": safe_float(row.get("High")),
                    "low": safe_float(row.get("Low")),
                    "close": close,
                    "volume": safe_float(row.get("Volume")),
                })
            bars = filter_bars(bars, start, end)
            raw_path = self._cache_bars(symbol, start, end, bars, "yfinance") if bars else None
            return PriceLoadResult(
                symbol=symbol,
                bars=bars,
                source="yfinance",
                warnings=[],
                errors=[] if bars else ["empty_yfinance_history"],
                raw_path=raw_path,
            )
        except Exception as exc:
            return PriceLoadResult(
                symbol=symbol,
                bars=[],
                source=None,
            warnings=[f"yfinance fetch failed for {symbol}: {exc}"],
            errors=["yfinance_fetch_failed"],
        )

    def _load_stooq_prices(self, symbol: str, start: date, end: date) -> PriceLoadResult:
        stooq_symbol = f"{symbol.lower()}.us"
        params = urllib.parse.urlencode({
            "s": stooq_symbol,
            "d1": start.strftime("%Y%m%d"),
            "d2": end.strftime("%Y%m%d"),
            "i": "d",
        })
        url = f"https://stooq.com/q/d/l/?{params}"
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 EventAgentHistoricalLab/0.2",
                "Accept": "text/csv,text/plain,*/*",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                text = response.read().decode("utf-8-sig")
            rows = [dict(row) for row in csv.DictReader(text.splitlines())]
            bars = [bar for row in rows if (bar := normalize_bar(row)) is not None]
            bars = filter_bars(bars, start, end)
            raw_path = self._cache_bars(symbol, start, end, bars, "stooq") if bars else None
            return PriceLoadResult(
                symbol=symbol,
                bars=bars,
                source="stooq",
                warnings=[],
                errors=[] if bars else ["empty_stooq_history"],
                raw_path=raw_path,
            )
        except Exception as exc:
            return PriceLoadResult(
                symbol=symbol,
                bars=[],
                source=None,
                warnings=[f"Stooq daily price fetch failed for {symbol}: {exc}"],
                errors=["stooq_fetch_failed"],
            )

    def _load_akshare_prices(
        self,
        symbol: str,
        start: date,
        end: date,
        *,
        asset_market: str,
        exchange: str,
    ) -> PriceLoadResult:
        try:
            import akshare as ak  # type: ignore
        except ImportError:
            return PriceLoadResult(
                symbol=symbol,
                bars=[],
                source=None,
                warnings=["Optional dependency akshare is not installed; skipped A-share daily price fetch."],
                errors=["missing_akshare"],
            )

        clean_symbol = _clean_ashare_symbol(symbol, exchange)
        start_text = start.strftime("%Y%m%d")
        end_text = end.strftime("%Y%m%d")
        try:
            if "LOF" in asset_market.upper():
                frame = ak.fund_lof_hist_em(
                    symbol=clean_symbol,
                    period="daily",
                    start_date=start_text,
                    end_date=end_text,
                    adjust="",
                )
                source = "akshare:fund_lof_hist_em"
            elif "ETF" in asset_market.upper():
                frame = ak.fund_etf_hist_em(
                    symbol=clean_symbol,
                    period="daily",
                    start_date=start_text,
                    end_date=end_text,
                    adjust="",
                )
                source = "akshare:fund_etf_hist_em"
            else:
                frame = ak.stock_zh_a_hist(
                    symbol=clean_symbol,
                    period="daily",
                    start_date=start_text,
                    end_date=end_text,
                    adjust="",
                )
                source = "akshare:stock_zh_a_hist"

            rows = frame.to_dict("records")
            bars = [bar for row in rows if (bar := normalize_bar(row)) is not None]
            bars = filter_bars(bars, start, end)
            raw_path = self._cache_bars(symbol, start, end, bars, source.replace(":", "_")) if bars else None
            return PriceLoadResult(
                symbol=symbol,
                bars=bars,
                source=source,
                warnings=[],
                errors=[] if bars else ["empty_akshare_history"],
                raw_path=raw_path,
            )
        except Exception as exc:
            return PriceLoadResult(
                symbol=symbol,
                bars=[],
                source=None,
                warnings=[f"AKShare A-share daily price fetch failed for {symbol}: {exc}"],
                errors=["akshare_fetch_failed"],
            )

    def _load_eastmoney_prices(
        self,
        symbol: str,
        start: date,
        end: date,
        *,
        exchange: str,
    ) -> PriceLoadResult:
        secid = _eastmoney_secid(symbol, exchange)
        if secid is None:
            return PriceLoadResult(
                symbol=symbol,
                bars=[],
                source=None,
                warnings=[f"Could not build Eastmoney secid for {symbol} exchange={exchange}."],
                errors=["eastmoney_secid_unresolved"],
            )
        params = urllib.parse.urlencode({
            "secid": secid,
            "fields1": EASTMONEY_FIELDS1,
            "fields2": EASTMONEY_FIELDS2,
            "klt": "101",
            "fqt": "0",
            "beg": start.strftime("%Y%m%d"),
            "end": end.strftime("%Y%m%d"),
        })
        url = f"https://push2his.eastmoney.com/api/qt/stock/kline/get?{params}"
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 EventAgentHistoricalLab/0.3",
                "Accept": "application/json,text/plain,*/*",
                "Referer": "https://quote.eastmoney.com/",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8"))
            data = payload.get("data") or {}
            klines = data.get("klines") or []
            bars = []
            for line in klines:
                if not isinstance(line, str):
                    continue
                parts = line.split(",")
                if len(parts) < 6:
                    continue
                bar = normalize_bar({
                    "date": parts[0],
                    "open": parts[1],
                    "close": parts[2],
                    "high": parts[3],
                    "low": parts[4],
                    "volume": parts[5],
                })
                if bar is not None:
                    bars.append(bar)
            bars = filter_bars(bars, start, end)
            raw_path = self._cache_bars(symbol, start, end, bars, "eastmoney") if bars else None
            return PriceLoadResult(
                symbol=symbol,
                bars=bars,
                source="eastmoney:push2his",
                warnings=[],
                errors=[] if bars else ["empty_eastmoney_history"],
                raw_path=raw_path,
            )
        except Exception as exc:
            return PriceLoadResult(
                symbol=symbol,
                bars=[],
                source=None,
                warnings=[f"Eastmoney A-share daily price fetch failed for {symbol}: {exc}"],
                errors=["eastmoney_fetch_failed"],
            )

    def _load_yahoo_chart_prices(self, symbol: str, start: date, end: date) -> PriceLoadResult:
        encoded_symbol = urllib.parse.quote(symbol)
        params = urllib.parse.urlencode({
            "period1": _date_to_epoch(start),
            "period2": _date_to_epoch(end + timedelta(days=1)),
            "interval": "1d",
            "events": "history",
            "includeAdjustedClose": "true",
        })
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded_symbol}?{params}"
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 EventAgentHistoricalLab/0.1",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                raw = json.loads(response.read().decode("utf-8"))
            result = (raw.get("chart", {}).get("result") or [None])[0]
            if not result:
                return PriceLoadResult(
                    symbol=symbol,
                    bars=[],
                    source=None,
                    warnings=[],
                    errors=["empty_yahoo_chart_result"],
                )
            timestamps = result.get("timestamp") or []
            quote = (result.get("indicators", {}).get("quote") or [{}])[0]
            bars = []
            for index, timestamp in enumerate(timestamps):
                day = datetime.fromtimestamp(int(timestamp), timezone.utc).date()
                close = _list_value(quote.get("close"), index)
                if close is None:
                    continue
                bars.append({
                    "date": day.isoformat(),
                    "open": _list_value(quote.get("open"), index),
                    "high": _list_value(quote.get("high"), index),
                    "low": _list_value(quote.get("low"), index),
                    "close": close,
                    "volume": _list_value(quote.get("volume"), index),
                })
            bars = filter_bars(bars, start, end)
            raw_path = self._cache_bars(symbol, start, end, bars, "yahoo_chart") if bars else None
            return PriceLoadResult(
                symbol=symbol,
                bars=bars,
                source="yahoo_chart",
                warnings=[],
                errors=[] if bars else ["empty_yahoo_chart_bars"],
                raw_path=raw_path,
            )
        except Exception as exc:
            return PriceLoadResult(
                symbol=symbol,
                bars=[],
                source=None,
                warnings=[f"Yahoo chart daily price fetch failed for {symbol}: {exc}"],
                errors=["yahoo_chart_fetch_failed"],
            )

    def _cache_bars(self, symbol: str, start: date, end: date, bars: list[dict[str, Any]], source: str) -> str | None:
        if not self.cache_raw_prices or not bars:
            return None
        self.raw_prices_dir.mkdir(parents=True, exist_ok=True)
        safe_source = source.replace(":", "_")
        path = self.raw_prices_dir / f"{symbol.lower()}_{start.isoformat()}_{end.isoformat()}_{safe_source}.json"
        payload = {
            "symbol": symbol,
            "source": source,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "bars": bars,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(path)


def _list_value(values: Any, index: int) -> float | None:
    if not isinstance(values, list) or index >= len(values):
        return None
    return safe_float(values[index])


def _is_unconfirmed_symbol(symbol: str) -> bool:
    normalized = str(symbol).strip().upper()
    return normalized in {"", "TODO", "TBD", "待确认"}


def _clean_ashare_symbol(symbol: str, exchange: str) -> str:
    text = str(symbol).strip().upper()
    for suffix in (".SH", ".SZ", ".BJ"):
        if text.endswith(suffix):
            return text[:-3]
    for prefix in ("SH", "SZ", "BJ"):
        if text.startswith(prefix) and len(text) > 2 and text[2:].isdigit():
            return text[2:]
    if exchange.upper() in {"SH", "SSE", "SHANGHAI"} and text.startswith("6"):
        return text
    if exchange.upper() in {"SZ", "SZSE", "SHENZHEN"} and text[:1] in {"0", "1", "2", "3"}:
        return text
    return text


def _eastmoney_secid(symbol: str, exchange: str) -> str | None:
    clean_symbol = _clean_ashare_symbol(symbol, exchange)
    if not clean_symbol.isdigit():
        return None
    normalized_exchange = str(exchange).strip().upper()
    if normalized_exchange in {"SH", "SSE", "SHANGHAI"}:
        return f"1.{clean_symbol}"
    if normalized_exchange in {"SZ", "SZSE", "SHENZHEN"}:
        return f"0.{clean_symbol}"
    if normalized_exchange in {"BJ", "BSE", "BEIJING"}:
        return f"0.{clean_symbol}"
    if clean_symbol.startswith(("5", "6", "9")):
        return f"1.{clean_symbol}"
    if clean_symbol.startswith(("0", "1", "2", "3")):
        return f"0.{clean_symbol}"
    return None
