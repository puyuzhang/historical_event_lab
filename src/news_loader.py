from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any


def _as_records(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        for key in ("events", "articles", "news", "items"):
            value = raw.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def load_local_news(raw_news_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Load optional raw historical news files for future enrichment.

    The MVP primarily uses seed_events.json. This loader gives the module a
    clean path to consume existing or manually collected raw news later.
    """
    records: list[dict[str, Any]] = []
    warnings: list[str] = []
    if not raw_news_dir.exists():
        return records, warnings

    for path in sorted(raw_news_dir.glob("*")):
        if path.name.startswith(".") or not path.is_file():
            continue
        try:
            if path.suffix.lower() == ".json":
                records.extend(_as_records(json.loads(path.read_text(encoding="utf-8"))))
            elif path.suffix.lower() == ".csv":
                with path.open("r", encoding="utf-8-sig", newline="") as handle:
                    records.extend(dict(row) for row in csv.DictReader(handle))
        except Exception as exc:
            warnings.append(f"Failed to load raw news file {path.name}: {exc}")

    return records, warnings
