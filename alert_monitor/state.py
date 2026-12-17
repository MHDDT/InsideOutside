from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from .core import Signal, parse_datetime, utc_now


class MonitorState:
    def __init__(
        self,
        last_processed: dict[str, str] | None = None,
        seen_signals: dict[str, str] | None = None,
        cooldown_until: dict[str, str] | None = None,
    ) -> None:
        self.last_processed = last_processed or {}
        self.seen_signals = seen_signals or {}
        self.cooldown_until = cooldown_until or {}

    @classmethod
    def load(cls, path: Path) -> MonitorState:
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("root must be an object")
            last_processed = data.get("last_processed", {})
            seen_signals = data.get("seen_signals", {})
            cooldown_until = data.get("cooldown_until", {})
            if (
                not isinstance(last_processed, dict)
                or not isinstance(seen_signals, dict)
                or not isinstance(cooldown_until, dict)
            ):
                raise ValueError("state fields must be objects")
            if not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in last_processed.items()
            ) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in seen_signals.items()
            ) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in cooldown_until.items()
            ):
                raise ValueError("state keys and values must be strings")
            for value in (
                *last_processed.values(),
                *seen_signals.values(),
                *cooldown_until.values(),
            ):
                parse_datetime(value)
            return cls(last_processed, seen_signals, cooldown_until)
        except (json.JSONDecodeError, OSError, ValueError) as exc:
            raise ValueError(f"Cannot read monitor state at {path}: {exc}") from exc

    def accept_new(self, signal: Signal) -> bool:
        if signal.signal_id in self.seen_signals:
            return False
        self.seen_signals[signal.signal_id] = signal.candle_close_time.isoformat()
        return True

    def prune(self, retention_days: int = 30) -> None:
        cutoff = utc_now() - timedelta(days=retention_days)
        self.seen_signals = {
            signal_id: value
            for signal_id, value in self.seen_signals.items()
            if parse_datetime(value) >= cutoff
        }

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "last_processed": self.last_processed,
            "seen_signals": self.seen_signals,
            "cooldown_until": self.cooldown_until,
        }
        temporary_path: str | None = None
        try:
            with NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary:
                temporary_path = temporary.name
                json.dump(payload, temporary, indent=2, sort_keys=True)
                temporary.write("\n")
            os.replace(temporary_path, path)
        finally:
            if temporary_path and os.path.exists(temporary_path):
                os.unlink(temporary_path)
