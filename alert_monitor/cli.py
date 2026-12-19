from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import timedelta
from pathlib import Path
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .core import Signal, format_signal, parse_datetime, scan_new_signals, utc_now
from .markets import HISTORY_CANDLES, INSTRUMENTS, TIMEFRAMES
from .providers import (
    BinanceCandleSource,
    BiquoteCandleSource,
    CandleSource,
    ProviderError,
    ProviderRateLimitError,
)
from .state import MonitorState


def scan(
    alerts_path: Path,
    state_path: Path,
    context_lookback: int,
    biquote_source: CandleSource | None = None,
    binance_source: CandleSource | None = None,
) -> list[Signal]:
    if context_lookback < 0 or context_lookback == 1 or context_lookback > 20:
        raise ValueError("context_lookback must be 0 or 2–20")
    biquote = biquote_source or BiquoteCandleSource()
    binance = binance_source or BinanceCandleSource()
    sources: dict[str, CandleSource] = {"biquote": biquote, "binance": binance}
    state = MonitorState.load(state_path)
    state.prune()
    new_signals: list[Signal] = []
    failures: list[str] = []
    blocked_sources: set[str] = set()
    successes = 0
    now = utc_now()
    for source_name, cooldown_value in list(state.cooldown_until.items()):
        if parse_datetime(cooldown_value) > now:
            blocked_sources.add(source_name)
            failures.append(
                f"{source_name} is rate-limited until "
                f"{parse_datetime(cooldown_value).isoformat()}"
            )
        else:
            del state.cooldown_until[source_name]

    for instrument in INSTRUMENTS:
        if instrument.source in blocked_sources:
            continue
        source = sources[instrument.source]
        for timeframe in TIMEFRAMES:
            if instrument.source in blocked_sources:
                break
            state_key = f"{instrument.provider_symbol}|{timeframe}"
            previous_close = state.last_processed.get(state_key)
            try:
                candles = source.fetch_candles(
                    instrument, timeframe, HISTORY_CANDLES
                )
            except ProviderRateLimitError as exc:
                cooldown_until = utc_now() + timedelta(
                    seconds=exc.retry_after_seconds
                )
                state.cooldown_until[instrument.source] = cooldown_until.isoformat()
                blocked_sources.add(instrument.source)
                failures.append(
                    f"{instrument.display} {timeframe}: {exc}; source paused until "
                    f"{cooldown_until.isoformat()}"
                )
                continue
            except ProviderError as exc:
                failures.append(f"{instrument.display} {timeframe}: {exc}")
                continue
            successes += 1
            state.cooldown_until.pop(instrument.source, None)
            last_processed = (
                parse_datetime(previous_close) if previous_close is not None else None
            )
            signals, latest_close = scan_new_signals(
                candles,
                instrument.display,
                timeframe,
                last_processed,
                context_lookback,
            )
            if latest_close is not None:
                state.last_processed[state_key] = latest_close.isoformat()
            new_signals.extend(
                signal for signal in signals if state.accept_new(signal)
            )

    if failures:
        print(
            f"WARNING: {len(failures)} instrument/timeframe request(s) failed:",
            file=sys.stderr,
        )
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)

    state.save(state_path)
    alerts_path.parent.mkdir(parents=True, exist_ok=True)
    alerts_path.write_text(
        json.dumps(
            [
                {
                    "signal_id": signal.signal_id,
                    "instrument": signal.instrument,
                    "timeframe": signal.timeframe,
                    "direction": signal.direction,
                    "candle_close_time": signal.candle_close_time.isoformat(),
                    "entry_reference": str(signal.entry_reference),
                    "stop_reference": str(signal.stop_reference),
                    "strong": signal.strong,
                    "cleared_mother_extreme": signal.cleared_mother_extreme,
                    "source": next(
                        market.source
                        for market in INSTRUMENTS
                        if market.display == signal.instrument
                    ),
                }
                for signal in new_signals
            ],
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    if successes == 0:
        detail = "; ".join(failures) or "No market candles were returned."
        raise RuntimeError(f"No instruments could be scanned. {detail}")
    print(
        f"Scan complete: {successes} instrument/timeframe request(s) succeeded; "
        f"{len(new_signals)} new signal(s)."
    )
    return new_signals


def _load_alerts(path: Path) -> list[dict[str, object]]:
    try:
        alerts = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read alerts file at {path}: {exc}") from exc
    if not isinstance(alerts, list) or not all(isinstance(item, dict) for item in alerts):
        raise ValueError(f"Alerts file at {path} must contain a JSON list")
    return alerts


def _signal_from_alert(alert: dict[str, object]) -> Signal:
    direction = alert["direction"]
    if direction not in ("BUY", "SELL"):
        raise ValueError("Alert direction must be BUY or SELL")

    return Signal(
        instrument=str(alert["instrument"]),
        timeframe=str(alert["timeframe"]),
        direction=direction,
        candle_close_time=parse_datetime(str(alert["candle_close_time"])),
        entry_reference=Decimal(str(alert["entry_reference"])),
        stop_reference=Decimal(str(alert["stop_reference"])),
        strong=bool(alert["strong"]),
        cleared_mother_extreme=bool(alert["cleared_mother_extreme"]),
    )


def send_telegram_message(
    message: str,
    bot_token: str,
    chat_id: str,
) -> None:
    if not bot_token or not chat_id:
        raise ValueError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required")
    body = urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
    request = Request(
        f"https://api.telegram.org/bot{bot_token}/sendMessage",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"Telegram returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Telegram request failed: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError("Telegram returned invalid JSON") from exc
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise RuntimeError("Telegram did not accept the notification")


def _run_line() -> str:
    """GitHub Actions run number line, or empty text when run elsewhere."""
    number = os.getenv("GITHUB_RUN_NUMBER", "").strip()
    return f"\nRun: #{number}" if number else ""


def notify(alerts_path: Path, bot_token: str, chat_id: str) -> None:
    alerts = _load_alerts(alerts_path)
    if not alerts:
        send_telegram_message(
            "Liquidity-sweep scan finished: nothing found." + _run_line(),
            bot_token,
            chat_id,
        )
        print("No new signals; sent a 'nothing found' message.")
        return
    for alert in alerts:
        source = str(alert.get("source", "market data"))
        send_telegram_message(
            format_signal(_signal_from_alert(alert), source) + _run_line(),
            bot_token,
            chat_id,
        )
    print(f"Sent {len(alerts)} Telegram notification(s).")


def notify_test(bot_token: str, chat_id: str) -> None:
    send_telegram_message(
        "Liquidity-sweep monitor test message. Telegram delivery is configured; "
        "this is not a market signal." + _run_line(),
        bot_token,
        chat_id,
    )
    print("Telegram test message sent.")


def _context_lookback(value: str) -> int:
    try:
        lookback = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if lookback < 0 or lookback == 1 or lookback > 20:
        raise argparse.ArgumentTypeError("must be 0 or 2–20")
    return lookback


def main() -> int:
    parser = argparse.ArgumentParser(description="Three-candle liquidity-sweep monitor")
    commands = parser.add_subparsers(dest="command", required=True)

    scan_parser = commands.add_parser("scan", help="Fetch candles and find new signals")
    scan_parser.add_argument("--alerts-file", type=Path, required=True)
    scan_parser.add_argument(
        "--state-file", type=Path, default=Path("runtime/monitor-state.json")
    )
    try:
        context_default = _context_lookback(os.getenv("CONTEXT_LOOKBACK", "3"))
    except argparse.ArgumentTypeError as exc:
        parser.error(f"CONTEXT_LOOKBACK {exc}")
    scan_parser.add_argument(
        "--context-lookback",
        type=_context_lookback,
        default=context_default,
    )

    notify_parser = commands.add_parser("notify", help="Send saved signals to Telegram")
    notify_parser.add_argument("--alerts-file", type=Path, required=True)
    commands.add_parser("notify-test", help="Send a test Telegram message")
    args = parser.parse_args()

    try:
        if args.command == "scan":
            scan(
                alerts_path=args.alerts_file,
                state_path=args.state_file,
                context_lookback=args.context_lookback,
            )
        elif args.command == "notify":
            notify(
                args.alerts_file,
                os.getenv("TELEGRAM_BOT_TOKEN", ""),
                os.getenv("TELEGRAM_CHAT_ID", ""),
            )
        else:
            notify_test(
                os.getenv("TELEGRAM_BOT_TOKEN", ""),
                os.getenv("TELEGRAM_CHAT_ID", ""),
            )
    except (RuntimeError, ValueError, ProviderError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
