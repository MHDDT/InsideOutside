from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from alert_monitor.core import Candle, detect_signal, format_signal, scan_new_signals
from alert_monitor.cli import scan
from alert_monitor.markets import Instrument
from alert_monitor.providers import (
    BinanceCandleSource,
    BiquoteCandleSource,
    OandaCandleSource,
    ProviderRateLimitError,
)
from alert_monitor.state import MonitorState


START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def candle(
    index: int,
    open_price: str,
    high: str,
    low: str,
    close: str,
) -> Candle:
    start = START + timedelta(minutes=index * 5)
    return Candle(
        start_time=start,
        close_time=start + timedelta(minutes=5),
        open=Decimal(open_price),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
    )


def buy_pattern(strong: bool = False) -> list[Candle]:
    close = "111" if strong else "109"
    high = "112" if strong else "110"
    return [
        candle(0, "112", "113", "108", "110"),
        candle(1, "110", "111", "104", "105"),
        candle(2, "105", "106", "99", "100"),
        candle(3, "100", "110", "90", "100"),
        candle(4, "100", "108", "92", "101"),
        candle(5, "95", high, "91", close),
    ]


def sell_pattern(strong: bool = False) -> list[Candle]:
    close = "89" if strong else "91"
    low = "88" if strong else "90"
    return [
        candle(0, "98", "102", "97", "100"),
        candle(1, "100", "107", "99", "105"),
        candle(2, "105", "111", "104", "110"),
        candle(3, "110", "120", "90", "110"),
        candle(4, "110", "118", "92", "109"),
        candle(5, "115", "119", low, close),
    ]


class PatternTests(unittest.TestCase):
    def test_buy_standard_and_strong_signals_use_candle_three_references(self) -> None:
        standard = detect_signal(buy_pattern(), 5, "EUR/USD", "5m", 3)
        strong = detect_signal(buy_pattern(strong=True), 5, "EUR/USD", "5m", 3)

        self.assertIsNotNone(standard)
        self.assertEqual(standard.direction, "BUY")
        self.assertFalse(standard.strong)
        self.assertFalse(standard.cleared_mother_extreme)
        self.assertEqual(standard.entry_reference, Decimal("109"))
        self.assertEqual(standard.stop_reference, Decimal("91"))
        self.assertTrue(strong.strong)
        self.assertTrue(strong.cleared_mother_extreme)

    def test_sell_standard_and_strong_signals(self) -> None:
        standard = detect_signal(sell_pattern(), 5, "BTC/USDT", "15m", 3)
        strong = detect_signal(sell_pattern(strong=True), 5, "BTC/USDT", "15m", 3)

        self.assertIsNotNone(standard)
        self.assertEqual(standard.direction, "SELL")
        self.assertFalse(standard.strong)
        self.assertEqual(standard.entry_reference, Decimal("91"))
        self.assertEqual(standard.stop_reference, Decimal("119"))
        self.assertTrue(strong.strong)

    def test_alert_includes_close_entry_stop_and_mother_extreme_status(self) -> None:
        signal = detect_signal(buy_pattern(strong=True), 5, "EUR/USD", "5m", 3)
        alert = format_signal(signal, "oanda")

        self.assertIn("BUY (STRONG)", alert)
        self.assertIn("Candle 3 closed: 2026-01-01 00:30:00 UTC", alert)
        self.assertIn("Entry reference (Candle 3 close): 111", alert)
        self.assertIn("Stop reference (Candle 3 low; below this reference for BUY): 91", alert)
        self.assertIn("Candle 3 close also cleared Candle 1 high: Yes", alert)

    def test_inside_candle_may_touch_mother_extremes(self) -> None:
        candles = buy_pattern()
        candles[4] = candle(4, "100", "110", "90", "101")
        candles[5] = candle(5, "95", "112", "89", "111")
        self.assertIsNotNone(detect_signal(candles, 5, "EUR/USD", "5m", 3))

    def test_rejects_non_inside_second_candle_and_wick_only_reversal(self) -> None:
        outside = buy_pattern()
        outside[4] = candle(4, "100", "111", "92", "101")
        wick_only = buy_pattern()
        wick_only[5] = candle(5, "95", "110", "91", "108")

        self.assertIsNone(detect_signal(outside, 5, "EUR/USD", "5m", 3))
        self.assertIsNone(detect_signal(wick_only, 5, "EUR/USD", "5m", 3))

    def test_candle_three_color_is_required(self) -> None:
        wrong_color = buy_pattern()
        wrong_color[5] = candle(5, "110", "112", "91", "109")
        self.assertIsNone(detect_signal(wrong_color, 5, "EUR/USD", "5m", 3))

    def test_falling_or_rising_context_is_an_optional_heuristic(self) -> None:
        rising_before_buy = buy_pattern()
        rising_before_buy[0] = candle(0, "100", "102", "99", "100")
        rising_before_buy[1] = candle(1, "100", "107", "99", "105")
        rising_before_buy[2] = candle(2, "105", "111", "104", "110")

        self.assertIsNone(
            detect_signal(rising_before_buy, 5, "EUR/USD", "5m", 3)
        )
        self.assertIsNotNone(
            detect_signal(rising_before_buy, 5, "EUR/USD", "5m", 0)
        )


class ClosedCandleProviderTests(unittest.TestCase):
    class Response:
        def __init__(self, value: object) -> None:
            self.value = json.dumps(value).encode("utf-8")

        def __enter__(self) -> ClosedCandleProviderTests.Response:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            return self.value

    def test_oanda_ignores_incomplete_candles(self) -> None:
        rows = [
            {
                "time": "2026-01-01T00:00:00.000000000Z",
                "complete": True,
                "mid": {"o": "1.1", "h": "1.2", "l": "1.0", "c": "1.15"},
            },
            {
                "time": "2026-01-01T00:05:00.000000000Z",
                "complete": False,
                "mid": {"o": "1.15", "h": "1.3", "l": "1.1", "c": "1.25"},
            },
        ]
        source = OandaCandleSource(
            "fixture-token",
            opener=lambda *_args, **_kwargs: self.Response({"candles": rows}),
        )

        candles = source.fetch_candles(Instrument("EUR/USD", "EUR_USD", "oanda"), "5m", 2)

        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0].close, Decimal("1.15"))
        self.assertEqual(
            candles[0].close_time,
            datetime(2026, 1, 1, 0, 5, tzinfo=timezone.utc),
        )

    def test_oanda_spaces_new_requests_by_half_a_second(self) -> None:
        clock = [0.0]
        sleeps: list[float] = []

        def sleep(seconds: float) -> None:
            sleeps.append(seconds)
            clock[0] += seconds

        source = OandaCandleSource(
            "fixture-token",
            opener=lambda *_args, **_kwargs: self.Response({"candles": []}),
            sleep=sleep,
            monotonic=lambda: clock[0],
        )
        instrument = Instrument("EUR/USD", "EUR_USD", "oanda")

        source.fetch_candles(instrument, "5m", 1)
        source.fetch_candles(instrument, "5m", 1)

        self.assertEqual(sleeps, [0.5])

    def test_biquote_skips_open_bar_and_returns_oldest_first(self) -> None:
        now = datetime(2026, 1, 1, 0, 12, tzinfo=timezone.utc)
        bars = [  # biquote lists the newest bar first
            {"openTime": "2026-01-01T00:10:00Z", "open": 1.15, "high": 1.3,
             "low": 1.1, "close": 1.25, "isOpen": True},
            {"openTime": "2026-01-01T00:05:00Z", "open": 1.1, "high": 1.2,
             "low": 1.05, "close": 1.15, "isOpen": False},
            {"openTime": "2026-01-01T00:00:00Z", "open": 1.0, "high": 1.12,
             "low": 0.99, "close": 1.1, "isOpen": False},
        ]
        seen: list[str] = []

        def opener(request, **_kwargs):
            seen.append(request.full_url)
            return self.Response({"symbol": "EURUSD", "interval": "5m", "bars": bars})

        source = BiquoteCandleSource(opener=opener, now=lambda: now)

        candles = source.fetch_candles(Instrument("EUR/USD", "EURUSD", "biquote"), "5m", 500)

        self.assertEqual([c.close for c in candles], [Decimal("1.1"), Decimal("1.15")])
        self.assertEqual(
            candles[1].close_time, datetime(2026, 1, 1, 0, 10, tzinfo=timezone.utc)
        )
        self.assertIn("/api/EURUSD/ohlc?", seen[0])
        self.assertIn("interval=5m", seen[0])
        self.assertIn("limit=288", seen[0])  # capped to biquote's 5m window

    def test_biquote_never_returns_unfinished_bar_even_if_flag_is_missing(self) -> None:
        now = datetime(2026, 1, 1, 0, 7, tzinfo=timezone.utc)
        bars = [
            {"openTime": "2026-01-01T00:05:00Z", "open": 1, "high": 2, "low": 1, "close": 2},
        ]
        source = BiquoteCandleSource(
            opener=lambda *_a, **_k: self.Response({"bars": bars}),
            now=lambda: now,
        )

        candles = source.fetch_candles(Instrument("EUR/USD", "EURUSD", "biquote"), "5m", 5)

        self.assertEqual(candles, [])

    def test_binance_ignores_current_unclosed_kline(self) -> None:
        now = datetime(2026, 1, 1, 0, 9, 30, tzinfo=timezone.utc)
        rows = [
            [1767225600000, "100", "102", "99", "101", "1", 1767225899999],
            [1767225900000, "101", "103", "100", "102", "1", 1767226199999],
        ]
        source = BinanceCandleSource(
            opener=lambda *_args, **_kwargs: self.Response(rows),
            now=lambda: now,
        )

        candles = source.fetch_candles(
            Instrument("BTC/USDT", "BTCUSDT", "binance"), "5m", 2
        )

        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0].close, Decimal("101"))


class DeduplicationTests(unittest.TestCase):
    def test_new_candle_is_processed_once_and_state_survives_reload(self) -> None:
        candles = buy_pattern()
        signals, cursor = scan_new_signals(candles, "EUR/USD", "5m", None, 3)
        self.assertEqual(len(signals), 1)

        with TemporaryDirectory() as directory:
            state_path = Path(directory) / "monitor-state.json"
            state = MonitorState()
            self.assertTrue(state.accept_new(signals[0]))
            state.last_processed["EUR_USD|5m"] = cursor.isoformat()
            state.save(state_path)

            restored = MonitorState.load(state_path)
            self.assertFalse(restored.accept_new(signals[0]))
            repeated, next_cursor = scan_new_signals(
                candles,
                "EUR/USD",
                "5m",
                datetime.fromisoformat(restored.last_processed["EUR_USD|5m"]),
                3,
            )

        self.assertEqual(repeated, [])
        self.assertEqual(next_cursor, cursor)

    def test_stale_provider_data_does_not_move_cursor_backwards(self) -> None:
        candles = buy_pattern()
        later = candles[-1].close_time + timedelta(minutes=5)

        signals, cursor = scan_new_signals(candles, "EUR/USD", "5m", later, 3)

        self.assertEqual(signals, [])
        self.assertEqual(cursor, later)

    def test_rate_limit_cooldown_is_saved_and_stops_source_requests(self) -> None:
        class FixtureSource:
            def __init__(self, rate_limit_first: bool = False) -> None:
                self.calls = 0
                self.rate_limit_first = rate_limit_first

            def fetch_candles(self, _instrument, _timeframe, _limit):
                self.calls += 1
                if self.rate_limit_first and self.calls == 1:
                    raise ProviderRateLimitError("retry later", 120)
                return []

        with TemporaryDirectory() as directory:
            state_path = Path(directory) / "monitor-state.json"
            alerts_path = Path(directory) / "alerts.json"
            biquote = FixtureSource()
            binance = FixtureSource(rate_limit_first=True)

            scan(
                alerts_path,
                state_path,
                3,
                biquote_source=biquote,
                binance_source=binance,
            )
            saved_state = MonitorState.load(state_path)

        self.assertEqual(biquote.calls, 9 * 4)
        self.assertEqual(binance.calls, 1)
        self.assertIn("binance", saved_state.cooldown_until)


if __name__ == "__main__":
    unittest.main()
