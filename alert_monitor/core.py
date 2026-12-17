from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal


Direction = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class Candle:
    start_time: datetime
    close_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True)
class Signal:
    instrument: str
    timeframe: str
    direction: Direction
    candle_close_time: datetime
    entry_reference: Decimal
    stop_reference: Decimal
    strong: bool
    cleared_mother_extreme: bool

    @property
    def signal_id(self) -> str:
        return "|".join(
            (
                self.instrument,
                self.timeframe,
                self.candle_close_time.astimezone(timezone.utc).isoformat(),
            )
        )


def detect_signal(
    candles: list[Candle],
    third_index: int,
    instrument: str,
    timeframe: str,
    context_lookback: int = 3,
) -> Signal | None:
    """Evaluate one completed Candle 3 against the preceding mother/inside pair."""
    if context_lookback < 0:
        raise ValueError("context_lookback cannot be negative")
    if third_index < context_lookback + 2 or third_index >= len(candles):
        return None

    mother = candles[third_index - 2]
    inside = candles[third_index - 1]
    third = candles[third_index]

    if inside.high > mother.high or inside.low < mother.low:
        return None

    context = candles[third_index - 2 - context_lookback : third_index - 2]
    falling = context_lookback == 0 or context[-1].close < context[0].close
    rising = context_lookback == 0 or context[-1].close > context[0].close

    if (
        falling
        and third.low < inside.low
        and third.close > inside.high
        and third.close > third.open
    ):
        cleared_mother = third.close > mother.high
        return Signal(
            instrument=instrument,
            timeframe=timeframe,
            direction="BUY",
            candle_close_time=third.close_time,
            entry_reference=third.close,
            stop_reference=third.low,
            strong=cleared_mother,
            cleared_mother_extreme=cleared_mother,
        )

    if (
        rising
        and third.high > inside.high
        and third.close < inside.low
        and third.close < third.open
    ):
        cleared_mother = third.close < mother.low
        return Signal(
            instrument=instrument,
            timeframe=timeframe,
            direction="SELL",
            candle_close_time=third.close_time,
            entry_reference=third.close,
            stop_reference=third.high,
            strong=cleared_mother,
            cleared_mother_extreme=cleared_mother,
        )

    return None


def scan_new_signals(
    candles: list[Candle],
    instrument: str,
    timeframe: str,
    last_processed_close: datetime | None,
    context_lookback: int,
) -> tuple[list[Signal], datetime | None]:
    """Scan only newly closed Candle 3 bars; on first use, inspect the latest bar."""
    if not candles:
        return [], last_processed_close

    ordered = sorted(candles, key=lambda candle: candle.start_time)
    if last_processed_close is None:
        candidate_indices = [len(ordered) - 1]
    else:
        candidate_indices = [
            index
            for index, candle in enumerate(ordered)
            if candle.close_time > last_processed_close
        ]

    signals = [
        signal
        for index in candidate_indices
        if (
            signal := detect_signal(
                ordered, index, instrument, timeframe, context_lookback
            )
        )
        is not None
    ]
    latest_close = ordered[-1].close_time
    if last_processed_close is not None and latest_close < last_processed_close:
        latest_close = last_processed_close
    return signals, latest_close


def format_price(price: Decimal) -> str:
    rendered = format(price, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


def format_signal(signal: Signal, source: str) -> str:
    stop_anchor = (
        "Candle 3 low; below this reference for BUY"
        if signal.direction == "BUY"
        else "Candle 3 high; above this reference for SELL"
    )
    mother_extreme = "high" if signal.direction == "BUY" else "low"
    strength = "STRONG" if signal.strong else "STANDARD"
    close_time = signal.candle_close_time.astimezone(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )
    cleared = "Yes" if signal.cleared_mother_extreme else "No"
    return (
        f"Liquidity sweep — {signal.direction} ({strength})\n"
        f"Instrument: {signal.instrument} ({source})\n"
        f"Timeframe: {signal.timeframe}\n"
        f"Candle 3 closed: {close_time}\n"
        f"Entry reference (Candle 3 close): {format_price(signal.entry_reference)}\n"
        f"Stop reference ({stop_anchor}): {format_price(signal.stop_reference)}\n"
        f"Candle 3 close also cleared Candle 1 {mother_extreme}: {cleared}\n"
        "Reference levels only—not a trade instruction or guaranteed fill."
    )


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"Timestamp must include a timezone: {value}")
    return parsed.astimezone(timezone.utc)


TIMEFRAME_MINUTES = {
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "4h": 240,
}


def timeframe_delta(timeframe: str) -> timedelta:
    try:
        return timedelta(minutes=TIMEFRAME_MINUTES[timeframe])
    except KeyError as exc:
        raise ValueError(f"Unsupported timeframe: {timeframe}") from exc
