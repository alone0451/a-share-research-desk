from __future__ import annotations

import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_FILE = ROOT / "config" / "quant_universe.json"
BACKTEST_FILE = ROOT / "config" / "backtest_universe.json"

DEFAULT_CODES = [
    "sh600519", "sh601318", "sh600036", "sz000651", "sz000333",
    "sh600900", "sh600276", "sh688981", "sh600887", "sh601088",
    "sh600028", "sh601857", "sh600030", "sz000001", "sh600000",
    "sh601166", "sh600016", "sh601288", "sh601398", "sh601939",
    "sh600104", "sz000625", "sh600009", "sh601111", "sh600585",
    "sz000725", "sz002415", "sz300750", "sz002594", "sh601012",
    "sh600309", "sz000063", "sh600050", "sh601728", "sh600941",
    "sh601985", "sh600011", "sh600795", "sh601899", "sh603259",
]


def normalize(raw: str) -> str:
    s = str(raw).strip().lower().replace(".", "")
    if not s:
        return ""
    if s.startswith(("sh", "sz", "bj")):
        return s
    if s[0] == "6":
        return "sh" + s
    if s[0] == "9":
        return "bj" + s
    if s[0] in ("0", "3"):
        return "sz" + s
    if s[0] in ("4", "8"):
        return "bj" + s
    return s


def load_universe(path: str | Path | None = None) -> list[str]:
    p = Path(path) if path else DEFAULT_FILE
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [normalize(x) for x in data if normalize(x)]
        except Exception:  # noqa: BLE001
            pass
    return list(DEFAULT_CODES)


def load_backtest_universe(path: str | Path | None = None) -> list[str]:
    """User-managed pool used only by strategy backtests.

    Falls back to the default 40 when no custom pool has been saved.
    """
    p = Path(path) if path else BACKTEST_FILE
    if not p.exists():
        return list(DEFAULT_CODES)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        raw = data.get("codes") if isinstance(data, dict) else data
        out = [normalize(x) for x in (raw or []) if normalize(x)]
        return list(dict.fromkeys(out)) or list(DEFAULT_CODES)
    except Exception:  # noqa: BLE001
        return list(DEFAULT_CODES)


def save_backtest_universe(codes: list[str], path: str | Path | None = None) -> list[str]:
    """Persist a custom backtest pool. Keeps at least 2 symbols to be usable."""
    p = Path(path) if path else BACKTEST_FILE
    out = [normalize(x) for x in (codes or []) if normalize(x)]
    out = list(dict.fromkeys(out))
    if len(out) < 2:
        raise ValueError("自定义股票池至少需要 2 只")
    if len(out) > 300:
        raise ValueError("自定义股票池最多 300 只")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({
        "codes": out,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def load_snapshots(path: str | Path | None = None) -> list[dict]:
    """Optional historical universe snapshots.

    Format:
      [{"as_of": "2024-01-01", "codes": ["sh600000", ...]}, ...]
    Without this file the backtest uses the current universe and remains
    survivorship-biased; the report says so.
    """
    p = Path(path) if path else (ROOT / "config" / "quant_universe_history.json")
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        out = []
        for item in data:
            if not isinstance(item, dict) or not item.get("as_of"):
                continue
            codes = [normalize(c) for c in item.get("codes", []) if normalize(c)]
            out.append({"as_of": str(item["as_of"]), "codes": codes})
        return sorted(out, key=lambda x: x["as_of"])
    except Exception:  # noqa: BLE001
        return []
