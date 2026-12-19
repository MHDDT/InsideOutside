from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


SourceName = Literal["biquote", "binance"]


@dataclass(frozen=True)
class Instrument:
    display: str
    provider_symbol: str
    source: SourceName


TIMEFRAMES = ("5m", "15m", "30m", "4h")
HISTORY_CANDLES = 200

INSTRUMENTS = (
    Instrument("EUR/USD", "EURUSD", "biquote"),
    Instrument("USD/JPY", "USDJPY", "biquote"),
    Instrument("GBP/USD", "GBPUSD", "biquote"),
    Instrument("USD/CHF", "USDCHF", "biquote"),
    Instrument("USD/CAD", "USDCAD", "biquote"),
    Instrument("AUD/USD", "AUDUSD", "biquote"),
    Instrument("NZD/USD", "NZDUSD", "biquote"),
    Instrument("XAU/USD (biquote)", "XAUUSD", "biquote"),
    Instrument("XAG/USD (biquote)", "XAGUSD", "biquote"),
    Instrument("BTC/USDT spot", "BTCUSDT", "binance"),
    Instrument("ETH/USDT spot", "ETHUSDT", "binance"),
    Instrument("BNB/USDT spot", "BNBUSDT", "binance"),
    Instrument("XRP/USDT spot", "XRPUSDT", "binance"),
    Instrument("SOL/USDT spot", "SOLUSDT", "binance"),
    Instrument("DOGE/USDT spot", "DOGEUSDT", "binance"),
    Instrument("ADA/USDT spot", "ADAUSDT", "binance"),
)
