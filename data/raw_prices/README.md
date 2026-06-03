# Raw Price Files

Use this directory for primary A-share daily OHLCV inputs.

Expected placeholder filenames:

- `ASHARE_GOLD_PROXY.csv`
- `ASHARE_CRUDE_OIL_PROXY.csv`
- `ASHARE_SEMICONDUCTOR_PROXY.csv`

Supported columns:

```text
date,open,high,low,close,volume
```

AKShare-style Chinese headers are also accepted by the loader:

```text
日期,开盘,最高,最低,收盘,成交量
```

The `us_benchmarks/` subfolder contains legacy optional US ETF files only. They are not used by the A-share runner.
