from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Callable, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from .core import Candle, timeframe_delta
from .markets import Instrument


class ProviderError(RuntimeError):
    """Raised when a market-data provider cannot return usable candles."""


class ProviderRateLimitError(ProviderError):
    def __init__(self, message: str, retry_after_seconds: float) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class CandleSource(Protocol):
    def fetch_candles(
        self, instrument: Instrument, timeframe: str, limit: int
    ) -> list[Candle]: ...


def _decimal(value: object, field: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ProviderError(f"Provider returned an invalid {field} value") from exc
    if not parsed.is_finite():
        raise ProviderError(f"Provider returned a non-finite {field} value")
    return parsed


def _request_json(
    request: Request,
    opener: Callable[..., object],
    provider: str,
) -> object:
    try:
        with opener(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code in {418, 429}:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            try:
                delay = max(1.0, float(retry_after)) if retry_after else (
                    60.0 if exc.code == 429 else 300.0
                )
            except ValueError:
                delay = 60.0 if exc.code == 429 else 300.0
            retry_after_text = retry_after or f"{int(delay)} seconds"
            raise ProviderRateLimitError(
                f"{provider} returned HTTP {exc.code}; retry after "
                f"{retry_after_text}",
                delay,
            ) from exc
        raise ProviderError(f"{provider} returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"{provider} request failed: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ProviderError(f"{provider} returned invalid JSON") from exc


class OandaCandleSource:
    def __init__(
        self,
        access_token: str,
        environment: str = "practice",
        opener: Callable[..., object] = urlopen,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if environment not in {"practice", "live"}:
            raise ValueError("OANDA environment must be 'practice' or 'live'")
        if not access_token:
            raise ValueError("OANDA access token is required")
        self._opener = opener
        self._sleep = sleep
        self._monotonic = monotonic
        self._last_request_at: float | None = None
        host = (
            "api-fxpractice.oanda.com"
            if environment == "practice"
            else "api-fxtrade.oanda.com"
        )
        self._base_url = f"https://{host}/v3"
        self._access_token = access_token

    def fetch_candles(
        self, instrument: Instrument, timeframe: str, limit: int
    ) -> list[Candle]:
        granularity = {"5m": "M5", "15m": "M15", "30m": "M30", "4h": "H4"}.get(
            timeframe
        )
        if granularity is None:
            raise ValueError(f"Unsupported OANDA timeframe: {timeframe}")
        now = self._monotonic()
        if self._last_request_at is not None:
            wait = 0.5 - (now - self._last_request_at)
            if wait > 0:
                self._sleep(wait)
        self._last_request_at = self._monotonic()
        query = urlencode({"granularity": granularity, "price": "M", "count": limit})
        request = Request(
            f"{self._base_url}/instruments/{instrument.provider_symbol}/candles?{query}",
            headers={"Authorization": f"Bearer {self._access_token}"},
        )
        payload = _request_json(request, self._opener, "OANDA")
        if not isinstance(payload, dict) or not isinstance(payload.get("candles"), list):
            raise ProviderError(f"OANDA returned no candle list for {instrument.display}")
        duration = timeframe_delta(timeframe)
        candles: list[Candle] = []
        for row in payload["candles"]:
            if not isinstance(row, dict) or row.get("complete") is not True:
                continue
            mid = row.get("mid")
            if not isinstance(mid, dict):
                raise ProviderError(f"OANDA candle for {instrument.display} has no mid prices")
            try:
                start = datetime.fromisoformat(str(row["time"]).replace("Z", "+00:00"))
                if start.tzinfo is None:
                    raise ValueError("timestamp has no timezone")
                start = start.astimezone(timezone.utc)
            except (KeyError, ValueError) as exc:
                raise ProviderError(
                    f"OANDA returned an invalid candle time for {instrument.display}"
                ) from exc
            candles.append(
                Candle(
                    start_time=start,
                    close_time=start + duration,
                    open=_decimal(mid.get("o"), "open"),
                    high=_decimal(mid.get("h"), "high"),
                    low=_decimal(mid.get("l"), "low"),
                    close=_decimal(mid.get("c"), "close"),
                )
            )
        return candles


class BiquoteCandleSource:
    """Free, keyless candles from biquote.io (MetaTrader 5 feed, mid prices).

    Quotes are indicative, not exchange-official. Each interval only keeps a
    rolling window of recent bars, so ``limit`` is capped to that window.
    """

    _INTERVALS = {"5m": "5m", "15m": "15m", "30m": "30m", "4h": "4h"}
    _MAX_BARS = {"5m": 288, "15m": 192, "30m": 192, "4h": 180}

    def __init__(
        self,
        opener: Callable[..., object] = urlopen,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._opener = opener
        self._now = now or (lambda: datetime.now(timezone.utc))

    def fetch_candles(
        self, instrument: Instrument, timeframe: str, limit: int
    ) -> list[Candle]:
        interval = self._INTERVALS.get(timeframe)
        if interval is None:
            raise ValueError(f"Unsupported biquote timeframe: {timeframe}")
        query = urlencode(
            {"interval": interval, "limit": min(limit, self._MAX_BARS[timeframe])}
        )
        request = Request(
            f"https://biquote.io/api/{quote(instrument.provider_symbol, safe='')}/ohlc?{query}",
            headers={"Accept": "application/json", "User-Agent": "alert-monitor/1.0"},
        )
        payload = _request_json(request, self._opener, "biquote")
        bars = payload.get("bars") if isinstance(payload, dict) else None
        if not isinstance(bars, list):
            raise ProviderError(f"biquote returned no bar list for {instrument.display}")
        duration = timeframe_delta(timeframe)
        now = self._now().astimezone(timezone.utc)
        candles: list[Candle] = []
        for row in bars:
            if not isinstance(row, dict):
                raise ProviderError(
                    f"biquote returned an invalid bar for {instrument.display}"
                )
            if row.get("isOpen"):
                continue  # still forming
            try:
                start = datetime.fromisoformat(str(row["openTime"]).replace("Z", "+00:00"))
                if start.tzinfo is None:
                    raise ValueError("timestamp has no timezone")
                start = start.astimezone(timezone.utc)
            except (KeyError, ValueError) as exc:
                raise ProviderError(
                    f"biquote returned an invalid bar time for {instrument.display}"
                ) from exc
            if start + duration > now:
                continue  # safety net: never alert on an unfinished candle
            candles.append(
                Candle(
                    start_time=start,
                    close_time=start + duration,
                    open=_decimal(row.get("open"), "open"),
                    high=_decimal(row.get("high"), "high"),
                    low=_decimal(row.get("low"), "low"),
                    close=_decimal(row.get("close"), "close"),
                )
            )
        candles.sort(key=lambda item: item.start_time)  # biquote lists newest first
        return candles


class BinanceCandleSource:
    def __init__(
        self,
        opener: Callable[..., object] = urlopen,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._opener = opener
        self._now = now or (lambda: datetime.now(timezone.utc))

    def fetch_candles(
        self, instrument: Instrument, timeframe: str, limit: int
    ) -> list[Candle]:
        interval = {"5m": "5m", "15m": "15m", "30m": "30m", "4h": "4h"}.get(
            timeframe
        )
        if interval is None:
            raise ValueError(f"Unsupported Binance timeframe: {timeframe}")
        query = urlencode({"symbol": instrument.provider_symbol, "interval": interval, "limit": limit})
        request = Request(f"https://data-api.binance.vision/api/v3/klines?{query}")
        payload = _request_json(request, self._opener, "Binance")
        if not isinstance(payload, list):
            raise ProviderError(
                f"Binance returned an invalid candle list for {instrument.display}"
            )
        now = self._now().astimezone(timezone.utc).timestamp() * 1000
        candles: list[Candle] = []
        for row in payload:
            if not isinstance(row, list) or len(row) < 7:
                raise ProviderError(
                    f"Binance returned an invalid candle for {instrument.display}"
                )
            try:
                start = datetime.fromtimestamp(int(row[0]) / 1000, tz=timezone.utc)
                close_time_ms = int(row[6])
                if close_time_ms >= now:
                    continue
                close_time = datetime.fromtimestamp(
                    close_time_ms / 1000, tz=timezone.utc
                ) + timedelta(milliseconds=1)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ProviderError(
                    f"Binance returned an invalid candle time for {instrument.display}"
                ) from exc
            candles.append(
                Candle(
                    start_time=start,
                    close_time=close_time,
                    open=_decimal(row[1], "open"),
                    high=_decimal(row[2], "high"),
                    low=_decimal(row[3], "low"),
                    close=_decimal(row[4], "close"),
                )
            )
        return candles
