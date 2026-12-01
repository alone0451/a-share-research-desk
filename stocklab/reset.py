"""One-click local reset: backup personal data, then clear caches/history/config."""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKUP_ROOT = ROOT / "data" / "backups"


def _backup(config_path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = BACKUP_ROOT / f"reset_{stamp}"
    dst.mkdir(parents=True, exist_ok=True)
    for src in [
        config_path,
        # Do not back up the local LLM key: reset must actually remove it.
        ROOT / "data" / "memory.db",
        ROOT / "data" / "paper",
        ROOT / "data" / "strategies",
        ROOT / "reports" / "close_review.json",
        ROOT / "reports" / "web_last_run.json",
        ROOT / "reports" / "report.md",
        ROOT / "reports" / "backtest.md",
        ROOT / "reports" / "quant.json",
        ROOT / "reports" / "quant.md",
        ROOT / "reports" / "reviews",
    ]:
        if not src.exists():
            continue
        target = dst / src.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            if src.is_dir():
                shutil.copytree(src, target, dirs_exist_ok=True)
            else:
                shutil.copy2(src, target)
        except Exception:  # noqa: BLE001
            continue
    return dst


def _clear_dir(path: Path) -> None:
    if not path.exists():
        return
    for child in path.iterdir():
        try:
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
        except Exception:  # noqa: BLE001
            continue


def reset_all(config_path: str | Path) -> dict:
    config_path = Path(config_path)
    backup = _backup(config_path)
    blank = {
        "universe": [],
        "portfolio": {
            "capital_wan": 0, "cash_wan": 0, "cash_mode": "auto",
            "holdings": {}, "positions": {},
        },
        "watchlist": [],
        "setup_completed": False,
        "profile": "conservative",
        "llm": {"enabled": False},
        "schedule": {"enabled": True, "times": ["09:25", "11:35", "15:35"]},
    }
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(blank, ensure_ascii=False, indent=2), encoding="utf-8")
    # Remove only the local key file; environment variables cannot be removed by the app.
    try:
        (ROOT / "config" / "llm.local.json").unlink()
    except FileNotFoundError:
        pass
    for p in [
        ROOT / "data" / "cache",
        ROOT / "data" / "auction",
        ROOT / "data" / "paper",
        ROOT / "data" / "strategies",
        ROOT / "data" / "analysis_reports",
    ]:
        _clear_dir(p)
    for p in [
        ROOT / "data" / "memory.db",
        ROOT / "data" / "trades_import.json",
        ROOT / "data" / "session_schedule.json",
        ROOT / "data" / "close_review_last.json",
        ROOT / "reports" / "close_review.json",
        ROOT / "reports" / "web_last_run.json",
        ROOT / "reports" / "report.md",
        ROOT / "reports" / "backtest.md",
        ROOT / "reports" / "quant.json",
        ROOT / "reports" / "quant.md",
        ROOT / "reports" / "dashboard.html",
    ]:
        try:
            p.unlink()
        except FileNotFoundError:
            pass
    _clear_dir(ROOT / "reports" / "reviews")
    for p in (ROOT / "reports").glob("review_*.md"):
        try:
            p.unlink()
        except FileNotFoundError:
            pass
    return {"backup": str(backup.relative_to(ROOT)), "cleared": True}
