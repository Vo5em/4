"""Bounded JSONL lifecycle journal for False Breakout scenarios."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import threading

_lock = threading.Lock()
_logger = None


def _journal_logger():
    global _logger
    if _logger is None:
        logger = logging.getLogger("false_breakout_scenario_journal")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        if not logger.handlers:
            path = Path("logs") / "false_breakout_scenarios.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=5, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(message)s"))
            logger.addHandler(handler)
        _logger = logger
    return _logger


def record_scenario_event(event: str, *, symbol: str, scenario: dict | None = None, **fields) -> None:
    """Write lifecycle changes only; never call this on each ticker update."""
    row = {
        "event": event,
        "at": datetime.now(timezone.utc).isoformat(),
        "symbol": symbol.upper(),
        **(scenario or {}),
        **fields,
    }
    try:
        with _lock:
            _journal_logger().info(json.dumps(row, ensure_ascii=False, default=str, separators=(",", ":")))
    except OSError:
        logging.getLogger(__name__).exception("False Breakout journal write failed")
