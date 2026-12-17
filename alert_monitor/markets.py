from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


SourceName = Literal["oanda", "binance"]


@dataclass(frozen=True)
class Instrument:
    display: str
    provider_symbol: str
    source: SourceName


TIMEFRAMES = ("5m", "15m", "30m", "4h")
HISTORY_CANDLES = 200

INSTRUMENTS = (
    Instrument("EUR/USD", "EUR_USD", "oanda"),
    Instrument("USD/JPY", "USD_JPY", "oanda"),
    Instrument("GBP/USD", "GBP_USD", "oanda"),
    Instrument("USD/CHF", "USD_CHF", "oanda"),
    Instrument("USD/CAD", "USD_CAD", "oanda"),
    Instrument("AUD/USD", "AUD_USD", "oanda"),
    Instrument("NZD/USD", "NZD_USD", "oanda"),
    Instrument("XAU/USD (OANDA)", "XAU_USD", "oanda"),
    Instrument("XAG/USD (OANDA)", "XAG_USD", "oanda"),
    Instrument("BTC/USDT spot", "BTCUSDT", "binance"),
    Instrument("ETH/USDT spot", "ETHUSDT", "binance"),
    Instrument("BNB/USDT spot", "BNBUSDT", "binance"),
    Instrument("XRP/USDT spot", "XRPUSDT", "binance"),
    Instrument("SOL/USDT spot", "SOLUSDT", "binance"),
    Instrument("DOGE/USDT spot", "DOGEUSDT", "binance"),
    Instrument("ADA/USDT spot", "ADAUSDT", "binance"),
)
