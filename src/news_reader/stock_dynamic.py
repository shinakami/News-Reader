#!/usr/bin/env python3
"""Tkinter stock quote window with live cards and OHLC candlestick charts."""

from __future__ import annotations

import argparse
import csv
from http.client import HTTPException
import io
import json
import math
import queue
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import font as tkfont
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Sequence
import urllib.request
import urllib.parse
import urllib.error
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from PIL import Image, ImageColor, ImageOps, ImageTk

from news_reader.cli_types import positive_int
from news_reader.market_ai import MarketAiWindow
from news_reader.display import display_scale, fit_window
from news_reader.etf_sizes import Size, SizeCache, profile_size
from news_reader.api_cache import shared_report
from news_reader.margin import bind_margin_inspector, listed_margin_history, draw_margin
from news_reader.background_media import MediaPlayer, on_background
from news_reader.vix_panel import VixPanel, daily_history
from news_reader.yahoo_tw import fetch_yahoo_tw_chart_items, YAHOO_TW_CHART_URL
from news_reader.stock_monitor import (
    INDICES,
    YAHOO_INDICES,
    EtfQuote,
    IndexQuote,
    fetch_market_data,
    fetch_twse_json,
    first_level,
    make_context,
    to_float,
    to_int,
)


CHART_COLORS = {
    "加權指數": "#2563eb",
    "櫃買指數": "#7c3aed",
    "電子類指數": "#0891b2",
    "金融保險類指數": "#ca8a04",
    "S&P 500": "#2563eb",
    "道瓊工業": "#7c3aed",
    "NASDAQ": "#0891b2",
    "費城半導體": "#ca8a04",
    "台指近期": "#dc2626",
    "小型台指近期": "#2563eb",
    "電子近期": "#0d9488",
    "金融近期": "#d97706",
}

YAHOO_SYMBOL_BY_NAME = {name: symbol for symbol, name in YAHOO_INDICES.items()}
MA_PERIODS = (5, 10, 20)

US_INDEX_SYMBOLS = {
    "S&P 500": "^GSPC",
    "道瓊工業": "^DJI",
    "NASDAQ": "^IXIC",
    "費城半導體": "^SOX",
}
TAIFEX_FRONT_MONTHS = {
    "台指近期": "TX",
    "小型台指近期": "MTX",
    "電子近期": "TE",
    "金融近期": "TF",
}
YAHOO_TW_FUTURE_SYMBOLS = {
    "台指近期": "WTX&",
    "小型台指近期": "WMT&",
    "電子近期": "WTE&",
    "金融近期": "WTF&",
}
US_CHART_NAMES = list(US_INDEX_SYMBOLS)
TAIWAN_FUTURE_CHART_NAMES = list(YAHOO_TW_FUTURE_SYMBOLS)
TAIWAN_ADR_SYMBOLS = {
    "TSM": "台積電 ADR",
    "UMC": "聯電 ADR",
    "ASX": "日月光投控 ADR",
    "CHT": "中華電信 ADR",
    "AUOTY": "友達 ADR",
    "BLTE": "Belite Bio ADS",
    "IMOS": "南茂科技 ADS",
    "HIMX": "奇景光電 ADS",
    "SIMO": "慧榮科技 ADS",
    "VITCY": "威盛科技 ADR（OTC）",
}
DEFAULT_US_STOCKS = {
    "NVDA": "NVIDIA",
    "AAPL": "Apple",
    "MSFT": "Microsoft",
    "AMZN": "Amazon",
    "GOOGL": "Alphabet",
    "META": "Meta",
    "TSLA": "Tesla",
    "AMD": "AMD",
    "AVGO": "Broadcom",
    "NFLX": "Netflix",
    "COST": "Costco",
}
DEFAULT_TAIWAN_STOCKS = {
    "2330": "台積電",
    "2317": "鴻海",
    "2454": "聯發科",
    "2308": "台達電",
    "2382": "廣達",
    "2303": "聯電",
    "3711": "日月光投控",
    "2412": "中華電",
    "2881": "富邦金",
    "2882": "國泰金",
    "2891": "中信金",
    "3231": "緯創",
}
TAIFEX_HISTORY_URL = "https://www.taifex.com.tw/cht/3/futDataDown"

ETF_LIST_URL = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
ETF_PRODUCTS_URLS = (
    "https://wwwc.twse.com.tw/zh/ETFortune/ajaxProductsResult",
    "https://www.twse.com.tw/zh/ETFortune/ajaxProductsResult",
)
INSTITUTION_TRADES_URL = "https://www.twse.com.tw/fund/BFI82U?response=json"
TWSE_BREADTH_URL = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?response=json&type=MS"
TPEX_BREADTH_URL = "https://www.tpex.org.tw/openapi/v1/tpex_mainborad_highlight"
ETF_CODE_PATTERN = re.compile(r"^00[0-9A-Z]+$")
ETF_BATCH_SIZE = 45

THEMES = {
    "night": {
        "label": "深夜",
        "bg": "#0b111b",
        "surface": "#172333",
        "surface_alt": "#101a28",
        "text": "#eff4fa",
        "muted": "#abbccd",
        "line": "#34475c",
        "grid": "#26374a",
        "up": "#f87171",
        "down": "#34d399",
        "up_fill": "#3f1f26",
        "down_fill": "#14362b",
        "accent": "#60a5fa",
        "ma5": "#38bdf8",
        "ma10": "#a78bfa",
        "ma20": "#fb923c",
        "selected": "#284767",
    },
}

DASHBOARD_BACKGROUND_MODES = {
    "填滿": "fill",
    "符合": "fit",
    "延伸": "stretch",
    "並排": "tile",
    "置中": "center",
}


def movement_tag(change: float | None) -> str:
    if not change:
        return "neutral"
    return "up" if change > 0 else "down"


def update_quote_row(tree, key, values, tag):
    # Keep the existing row identity so polling does not remove keyboard focus
    # or the selection just before the user opens a detail chart.
    if tree.exists(key):
        tree.item(key, values=values, tags=(tag,))
    else:
        tree.insert("", "end", iid=key, values=values, tags=(tag,))


def trim_quote_rows(tree, keys):
    keep = set(keys)
    for key in tree.get_children():
        if key not in keep:
            tree.delete(key)


def seed_watchlist(tree, symbols):
    missing = ("--",) * (len(tree["columns"]) - 2)
    for code, name in symbols.items():
        if not tree.exists(code):
            tree.insert("", "end", iid=code, values=(code, name, *missing))


@dataclass(frozen=True)
class MarketCandle:
    timestamp: int
    label: str
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class SecurityQuote:
    symbol: str
    name: str
    price: float | None
    previous_close: float | None
    open_price: float | None
    high: float | None
    low: float | None
    volume: int | None
    market_time: str
    market_timestamp: int | None = None
    source: str = "Yahoo Finance"
    limit_up_price: float | None = None
    limit_down_price: float | None = None
    is_limit_up: bool = False
    is_limit_down: bool = False

    @property
    def change(self) -> float | None:
        if self.price is None or self.previous_close is None:
            return None
        return self.price - self.previous_close

    @property
    def change_percent(self) -> float | None:
        if self.change is None or not self.previous_close:
            return None
        return self.change / self.previous_close * 100

    @property
    def limit_status(self) -> str:
        if self.is_limit_up:
            return "漲停"
        if self.is_limit_down:
            return "跌停"
        return ""


def moving_average(candles: list[MarketCandle], period: int) -> list[float | None]:
    values: list[float | None] = []
    total = 0.0
    closes: list[float] = []
    for candle in candles:
        closes.append(candle.close)
        total += candle.close
        if len(closes) > period:
            total -= closes[-period - 1]
        values.append(total / period if len(closes) >= period else None)
    return values


def parse_yahoo_candles(result: dict, limit: int, intraday: bool) -> list[MarketCandle]:
    timestamps = result.get("timestamp") or []
    quote_sets = result.get("indicators", {}).get("quote") or []
    if not quote_sets:
        return []
    quote = quote_sets[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    candles: list[MarketCandle] = []
    for index, timestamp in enumerate(timestamps):
        try:
            values = (
                float(opens[index]),
                float(highs[index]),
                float(lows[index]),
                float(closes[index]),
            )
        except (IndexError, TypeError, ValueError):
            continue
        local_time = datetime.fromtimestamp(timestamp)
        label = local_time.strftime("%m/%d %H:%M" if intraday else "%Y-%m-%d")
        candles.append(MarketCandle(int(timestamp), label, *values))
    return candles[-max(2, limit):]


def aggregate_daily_candles(
    candles: list[MarketCandle],
    limit: int,
) -> list[MarketCandle]:
    grouped: dict[str, list[MarketCandle]] = {}
    for candle in candles:
        date_label = datetime.fromtimestamp(candle.timestamp).strftime("%Y-%m-%d")
        grouped.setdefault(date_label, []).append(candle)
    daily: list[MarketCandle] = []
    for date_label, rows in grouped.items():
        rows.sort(key=lambda item: item.timestamp)
        daily.append(
            MarketCandle(
                rows[0].timestamp,
                date_label,
                rows[0].open,
                max(item.high for item in rows),
                min(item.low for item in rows),
                rows[-1].close,
            )
        )
    daily.sort(key=lambda item: item.timestamp)
    return daily[-max(2, limit):]


def is_taiwan_market_open(now: datetime | None = None) -> bool:
    current = now or datetime.now()
    return (
        current.weekday() < 5
        and clock_time(9, 0) <= current.time() <= clock_time(13, 35)
    )


def chart_mode_for_time(now: datetime | None = None) -> str:
    return "intraday" if is_taiwan_market_open(now) else "daily"


def chart_mode_for_market_time(
    api_time: str,
    now: datetime | None = None,
) -> str:
    current = now or datetime.now()
    mode = chart_mode_for_time(current)
    if mode != "intraday":
        return mode
    date_match = re.search(r"\b(\d{8})\b", api_time)
    if date_match and date_match.group(1) != current.strftime("%Y%m%d"):
        return "daily"
    return mode


def us_eastern_timezone(current: datetime) -> timezone | ZoneInfo:
    try:
        return ZoneInfo("America/New_York")
    except ZoneInfoNotFoundError:
        current_utc = current.astimezone(timezone.utc)
        year = current_utc.year

        march_first = datetime(year, 3, 1, tzinfo=timezone.utc)
        first_march_sunday = 1 + (6 - march_first.weekday()) % 7
        second_march_sunday = first_march_sunday + 7
        dst_start = datetime(
            year,
            3,
            second_march_sunday,
            7,
            tzinfo=timezone.utc,
        )

        november_first = datetime(year, 11, 1, tzinfo=timezone.utc)
        first_november_sunday = 1 + (6 - november_first.weekday()) % 7
        dst_end = datetime(
            year,
            11,
            first_november_sunday,
            6,
            tzinfo=timezone.utc,
        )
        offset_hours = -4 if dst_start <= current_utc < dst_end else -5
        return timezone(timedelta(hours=offset_hours))


def is_us_market_open(now: datetime | None = None) -> bool:
    current = now or datetime.now().astimezone()
    if current.tzinfo is None:
        current = current.astimezone()
    eastern = current.astimezone(us_eastern_timezone(current))
    return (
        eastern.weekday() < 5
        and clock_time(9, 30) <= eastern.time().replace(tzinfo=None) <= clock_time(16, 5)
    )


def chart_mode_for_us_time(now: datetime | None = None) -> str:
    return "intraday" if is_us_market_open(now) else "daily"


def chart_mode_for_us_quotes(
    quotes: list[SecurityQuote],
    now: datetime | None = None,
) -> str:
    current = now or datetime.now().astimezone()
    mode = chart_mode_for_us_time(current)
    if mode != "intraday":
        return mode
    eastern_zone = us_eastern_timezone(current)
    expected_date = current.astimezone(eastern_zone).date()
    quote_dates = {
        datetime.fromtimestamp(quote.market_timestamp, eastern_zone).date()
        for quote in quotes
        if quote.market_timestamp
    }
    if quote_dates and expected_date not in quote_dates:
        return "daily"
    return mode


def fetch_yahoo_candles(
    symbol: str,
    timeout: int,
    retries: int,
    limit: int,
    prefer_intraday: bool | None = None,
) -> tuple[list[MarketCandle], str]:
    encoded = urllib.parse.quote(symbol, safe="")
    attempts = max(0, retries) + 1
    last_error: Exception | None = None
    intraday = is_taiwan_market_open() if prefer_intraday is None else prefer_intraday
    plans = (
        [("5d", "5m", "5 分 K", 8, False)]
        if intraday
        else [
            ("6mo", "1d", "日 K", min(20, limit), False),
            ("1mo", "30m", "日 K", min(10, limit), True),
        ]
    )
    for range_name, interval, grain, minimum, aggregate_daily in plans:
        url = (
            "https://query1.finance.yahoo.com/v8/finance/chart/"
            f"{encoded}?range={range_name}&interval={interval}"
        )
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0", "Connection": "close"},
        )
        for attempt in range(attempts):
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                results = payload.get("chart", {}).get("result") or []
                if not results:
                    raise RuntimeError(
                        payload.get("chart", {}).get("error")
                        or "Yahoo historical chart returned no result"
                    )
                candles = parse_yahoo_candles(
                    results[0],
                    limit * 20 if aggregate_daily else limit,
                    intraday=interval != "1d",
                )
                if aggregate_daily:
                    candles = aggregate_daily_candles(candles, limit)
                if len(candles) >= minimum:
                    return candles, grain
            except (OSError, json.JSONDecodeError, RuntimeError) as exc:
                last_error = exc
            if attempt < attempts - 1:
                time.sleep(0.35 * (attempt + 1))
    if last_error:
        raise RuntimeError(f"Yahoo 歷史 K 線資料抓取失敗：{last_error}")
    raise RuntimeError("Yahoo 歷史 K 線資料不足")




def security_quote_from_yahoo_tw_item(
    requested_symbol: str,
    display_name: str,
    item: dict | None,
) -> SecurityQuote:
    chart = (item or {}).get("chart") or {}
    meta = chart.get("meta") or {}
    quote = chart.get("quote") or {}
    price = to_float(str(quote.get("price") or ""))
    limit_up_price = to_float(
        str(quote.get("limitUpPrice") or meta.get("limitUpPrice") or "")
    )
    limit_down_price = to_float(
        str(quote.get("limitDownPrice") or meta.get("limitDownPrice") or "")
    )
    is_limit_up = quote.get("limitUp") is True
    is_limit_down = quote.get("limitDown") is True
    if price is None:
        if is_limit_up:
            price = limit_up_price
        elif is_limit_down:
            price = limit_down_price
    refreshed_text = str(quote.get("refreshedTs") or "")
    timestamp: int | None = None
    if refreshed_text and refreshed_text != "-":
        try:
            timestamp = int(
                datetime.fromisoformat(
                    refreshed_text.replace("Z", "+00:00")
                ).timestamp()
            )
        except ValueError:
            pass
    if timestamp is None and meta.get("regularMarketTime"):
        timestamp = int(meta["regularMarketTime"])
    market_time = (
        datetime.fromtimestamp(timestamp).strftime("%m/%d %H:%M:%S")
        if timestamp
        else "--"
    )
    symbol = requested_symbol
    if "." in requested_symbol:
        base = requested_symbol.split(".", 1)[0]
        exchange = str(meta.get("exchange") or "")
        if exchange == "TWO":
            symbol = f"{base}.TWO"
        elif exchange in {"TAI", "TWSE"}:
            symbol = f"{base}.TW"
    return SecurityQuote(
        symbol=symbol,
        name=display_name or str(meta.get("name") or requested_symbol),
        price=price,
        previous_close=to_float(
            str(
                quote.get("previousClose")
                or meta.get("chartPreviousClose")
                or meta.get("previousClose")
                or ""
            )
        ),
        open_price=to_float(str(quote.get("openPrice") or "")),
        high=to_float(str(quote.get("dayHighPrice") or "")),
        low=to_float(str(quote.get("dayLowPrice") or "")),
        volume=to_int(str(quote.get("volume") or "")),
        market_time=market_time,
        market_timestamp=timestamp,
        source="Yahoo 股市" if price is not None else "Yahoo 股市（暫無資料）",
        limit_up_price=limit_up_price,
        limit_down_price=limit_down_price,
        is_limit_up=is_limit_up,
        is_limit_down=is_limit_down,
    )


def fetch_yahoo_security_quote(
    symbol: str,
    display_name: str,
    timeout: int,
    retries: int,
) -> SecurityQuote:
    items = fetch_yahoo_tw_chart_items([symbol], timeout, retries)
    quote = security_quote_from_yahoo_tw_item(
        symbol,
        display_name,
        items.get(symbol),
    )
    if quote.price is None:
        raise RuntimeError(f"{symbol} Yahoo 台灣行情暫無資料")
    return quote


def fetch_yahoo_security_quotes(
    symbols: dict[str, str],
    timeout: int,
    retries: int,
) -> list[SecurityQuote]:
    if not symbols:
        return []
    items = fetch_yahoo_tw_chart_items(list(symbols), timeout, retries)
    rows = {
        symbol: security_quote_from_yahoo_tw_item(
            symbol,
            name,
            items.get(symbol),
        )
        for symbol, name in symbols.items()
    }
    return [rows[symbol] for symbol in symbols]


def fetch_taiwan_security_quote(
    code: str,
    display_name: str,
    timeout: int,
    retries: int,
) -> SecurityQuote:
    requested_name = "" if display_name == code else display_name
    symbol = f"{code}.TW"
    items = fetch_yahoo_tw_chart_items([symbol], timeout, retries)
    return security_quote_from_yahoo_tw_item(
        symbol,
        requested_name,
        items.get(symbol),
    )


def fetch_taiwan_security_quotes(
    symbols: dict[str, str],
    timeout: int,
    retries: int,
) -> dict[str, SecurityQuote]:
    if not symbols:
        return {}
    requested = {
        f"{code}.TW": (code, "" if name == code else name)
        for code, name in symbols.items()
    }
    items = fetch_yahoo_tw_chart_items(list(requested), timeout, retries)
    return {
        code: security_quote_from_yahoo_tw_item(
            symbol,
            display_name,
            items.get(symbol),
        )
        for symbol, (code, display_name) in requested.items()
    }


def fetch_yahoo_tw_futures(
    symbols: dict[str, str],
    timeout: int,
    retries: int,
    limit: int,
) -> tuple[
    dict[str, list[MarketCandle]],
    dict[str, str],
    dict[str, float | None],
    list[str],
    list[str],
]:
    """Fetch Taiwan futures quotes and 5-minute candles in one Yahoo TW batch."""
    encoded_symbols = urllib.parse.quote(
        json.dumps(list(symbols.values()), ensure_ascii=False, separators=(",", ":")),
        safe="",
    )
    resource = (
        f"{YAHOO_TW_CHART_URL};autoRefresh={int(time.time() * 1000)}"
        f";period=5m;range=1d;symbols={encoded_symbols};type=null"
    )
    query = urllib.parse.urlencode(
        {
            "device": "desktop",
            "ecma": "modern",
            "intl": "tw",
            "lang": "zh-Hant-TW",
            "region": "TW",
            "site": "finance",
            "tz": "Asia/Taipei",
            "returnMeta": "true",
        }
    )
    request = urllib.request.Request(
        f"{resource}?{query}",
        headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://tw.stock.yahoo.com/future/",
            "Cache-Control": "no-cache",
            "Connection": "close",
        },
    )
    attempts = max(0, retries) + 1
    payload: dict | None = None
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except (OSError, json.JSONDecodeError) as exc:
            last_error = exc
        if attempt < attempts - 1:
            time.sleep(0.35 * (attempt + 1))
    if payload is None:
        raise RuntimeError(f"Yahoo 台灣期貨行情載入失敗：{last_error}")

    by_symbol = {
        item.get("symbol"): item
        for item in payload.get("data") or []
        if item.get("symbol")
    }
    histories: dict[str, list[MarketCandle]] = {}
    grains: dict[str, str] = {}
    previous_closes: dict[str, float | None] = {}
    refreshed_times: list[str] = []
    errors: list[str] = []

    for name, symbol in symbols.items():
        item = by_symbol.get(symbol)
        if not item:
            histories[name] = []
            grains[name] = "Yahoo 5 分 K（暫無資料）"
            previous_closes[name] = None
            errors.append(f"{name}：Yahoo 未回傳資料")
            continue
        chart = item.get("chart") or {}
        meta = chart.get("meta") or {}
        quote = chart.get("quote") or {}
        candles = parse_yahoo_candles(chart, limit, intraday=True)
        price = to_float(str(quote.get("price") or ""))
        previous_close = to_float(
            str(
                quote.get("previousClose")
                or meta.get("chartPreviousClose")
                or meta.get("previousClose")
                or ""
            )
        )
        refreshed_text = str(quote.get("refreshedTs") or "")
        timestamp = meta.get("regularMarketTime")
        if refreshed_text and refreshed_text != "-":
            refreshed_times.append(refreshed_text)
            try:
                timestamp = int(
                    datetime.fromisoformat(
                        refreshed_text.replace("Z", "+00:00")
                    ).timestamp()
                )
            except ValueError:
                pass

        if timestamp and candles and abs(candles[-1].timestamp - timestamp) > 43_200:
            latest_bucket = int(timestamp) - int(timestamp) % 300
            shift = latest_bucket - candles[-1].timestamp
            candles = [
                MarketCandle(
                    candle.timestamp + shift,
                    datetime.fromtimestamp(candle.timestamp + shift).strftime(
                        "%m/%d %H:%M"
                    ),
                    candle.open,
                    candle.high,
                    candle.low,
                    candle.close,
                )
                for candle in candles
            ]

        if price is not None and candles:
            latest = candles[-1]
            candles[-1] = MarketCandle(
                latest.timestamp,
                latest.label,
                latest.open,
                max(latest.high, price),
                min(latest.low, price),
                price,
            )
        elif price is not None:
            open_price = to_float(str(quote.get("openPrice") or "")) or price
            high = to_float(str(quote.get("dayHighPrice") or "")) or price
            low = to_float(str(quote.get("dayLowPrice") or "")) or price
            moment = datetime.fromtimestamp(timestamp) if timestamp else datetime.now()
            candles = [
                MarketCandle(
                    int(moment.timestamp()),
                    moment.strftime("%m/%d %H:%M"),
                    open_price,
                    max(high, open_price, price),
                    min(low, open_price, price),
                    price,
                )
            ]

        histories[name] = candles[-max(2, limit):]
        grains[name] = (
            "Yahoo 5 分 K"
            if candles
            else "Yahoo 5 分 K（暫無成交）"
        )
        previous_closes[name] = previous_close
        if not candles:
            errors.append(f"{name}：目前沒有盤中成交資料")

    return histories, grains, previous_closes, refreshed_times, errors


def fetch_taifex_front_month_candles(
    contract: str,
    timeout: int,
    retries: int,
    verify_ssl: bool,
    limit: int,
) -> tuple[list[MarketCandle], str]:
    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=30)
    form = urllib.parse.urlencode(
        {
            "down_type": "1",
            "queryStartDate": start_date.strftime("%Y/%m/%d"),
            "queryEndDate": end_date.strftime("%Y/%m/%d"),
            "commodity_id": contract,
            "commodity_id2": "",
        }
    ).encode()
    request = urllib.request.Request(
        TAIFEX_HISTORY_URL,
        data=form,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://www.taifex.com.tw/cht/3/futDailyMarketView",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    attempts = max(0, retries) + 1
    raw = b""
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(
                request,
                timeout=timeout,
                context=make_context(verify_ssl),
            ) as response:
                raw = response.read()
            break
        except OSError as exc:
            last_error = exc
        if attempt < attempts - 1:
            time.sleep(0.35 * (attempt + 1))
    if not raw:
        raise RuntimeError(f"TAIFEX {contract} 近月資料下載失敗：{last_error}")
    text = raw.decode("cp950", errors="replace")
    rows = csv.DictReader(io.StringIO(text))
    grouped: dict[str, dict[str, list[dict[str, str]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for row in rows:
        if (row.get("契約") or "").strip() != contract:
            continue
        date_text = (row.get("交易日期") or "").strip()
        month = (row.get("到期月份(週別)") or "").strip()
        values = [
            to_float(row.get("開盤價")),
            to_float(row.get("最高價")),
            to_float(row.get("最低價")),
            to_float(row.get("收盤價")),
        ]
        if not date_text or not re.fullmatch(r"\d{6}", month) or any(
            value is None for value in values
        ):
            continue
        grouped[date_text][month].append(row)

    candles: list[MarketCandle] = []
    latest_month = ""
    for date_text in sorted(grouped):
        months = sorted(grouped[date_text])
        if not months:
            continue
        front_month = months[0]
        sessions = grouped[date_text][front_month]
        night = [row for row in sessions if "盤後" in (row.get("交易時段") or "")]
        regular = [row for row in sessions if "一般" in (row.get("交易時段") or "")]
        ordered = [*night, *regular] or sessions
        opens = [to_float(row.get("開盤價")) for row in ordered]
        highs = [to_float(row.get("最高價")) for row in ordered]
        lows = [to_float(row.get("最低價")) for row in ordered]
        closes = [to_float(row.get("收盤價")) for row in ordered]
        if any(value is None for value in [*opens, *highs, *lows, *closes]):
            continue
        local_date = datetime.strptime(date_text, "%Y/%m/%d")
        candles.append(
            MarketCandle(
                int(local_date.timestamp()),
                local_date.strftime("%Y-%m-%d"),
                opens[0],
                max(highs),
                min(lows),
                closes[-1],
            )
        )
        latest_month = front_month
    if len(candles) < 2:
        raise RuntimeError(f"TAIFEX {contract} 近月歷史資料不足")
    return candles[-max(2, limit):], f"{latest_month} 近月日 K"


def draw_candlestick_plot(
    canvas: tk.Canvas,
    theme: dict[str, str],
    candles: list[MarketCandle],
    previous_close: float | None,
    left: float,
    top: float,
    right: float,
    bottom: float,
) -> None:
    plot_w = max(1.0, right - left)
    plot_h = max(1.0, bottom - top)
    if not candles:
        canvas.create_text(
            (left + right) / 2,
            (top + bottom) / 2,
            text="正在載入歷史 K 線…",
            fill=theme["muted"],
            font=("Microsoft JhengHei UI", 10),
        )
        return

    averages = {
        period: moving_average(candles, period)
        for period in MA_PERIODS
    }
    scale_values = [value for candle in candles for value in (candle.high, candle.low)]
    scale_values.extend(
        value
        for values in averages.values()
        for value in values
        if value is not None
    )
    if previous_close is not None:
        scale_values.append(previous_close)
    low = min(scale_values)
    high = max(scale_values)
    padding = (high - low) * 0.08 or max(abs(high) * 0.001, 0.1)
    low -= padding
    high += padding
    span = high - low or 1.0

    def y_for(value: float) -> float:
        return top + (high - value) / span * plot_h

    for band in range(4):
        band_left = left + band * plot_w / 4
        band_right = left + (band + 1) * plot_w / 4
        if band % 2 == 0:
            canvas.create_rectangle(
                band_left,
                top,
                band_right,
                bottom,
                fill=theme["surface"],
                outline="",
            )

    for index in range(4):
        y = top + index * plot_h / 3
        value = high - index * span / 3
        canvas.create_line(left, y, right, y, fill=theme["grid"])
        canvas.create_text(
            right + 7,
            y,
            text=fmt_number(value),
            fill=theme["muted"],
            anchor="w",
            font=("Segoe UI", 8),
        )
    canvas.create_line(left, bottom, right, bottom, fill=theme["line"])

    if previous_close is not None and low <= previous_close <= high:
        baseline_y = y_for(previous_close)
        canvas.create_line(
            left,
            baseline_y,
            right,
            baseline_y,
            fill=theme["muted"],
            dash=(4, 4),
        )
        canvas.create_text(
            left + 4,
            baseline_y - 8,
            text=f"昨收 {fmt_number(previous_close)}",
            fill=theme["muted"],
            anchor="w",
            font=("Microsoft JhengHei UI", 8),
        )

    step = plot_w / max(1, len(candles))
    body_width = max(2.0, min(9.0, step * 0.64))
    for index, candle in enumerate(candles):
        x = left + (index + 0.5) * step
        rising = candle.close >= candle.open
        candle_color = theme["up"] if rising else theme["down"]
        canvas.create_line(
            x,
            y_for(candle.high),
            x,
            y_for(candle.low),
            fill=candle_color,
            width=1,
        )
        open_y = y_for(candle.open)
        close_y = y_for(candle.close)
        body_top = min(open_y, close_y)
        body_bottom = max(open_y, close_y)
        if body_bottom - body_top < 1.5:
            body_bottom = body_top + 1.5
        canvas.create_rectangle(
            x - body_width / 2,
            body_top,
            x + body_width / 2,
            body_bottom,
            fill=candle_color,
            outline=candle_color,
        )

    for period in MA_PERIODS:
        coords: list[float] = []
        for index, value in enumerate(averages[period]):
            if value is None:
                continue
            coords.extend(
                [
                    left + (index + 0.5) * step,
                    y_for(value),
                ]
            )
        if len(coords) >= 4:
            canvas.create_line(
                *coords,
                fill=theme[f"ma{period}"],
                width=1.6,
                smooth=True,
            )

    label_indices = sorted({0, len(candles) // 3, len(candles) * 2 // 3, len(candles) - 1})
    for index in label_indices:
        x = left + (index + 0.5) * step
        canvas.create_text(
            x,
            bottom + 12,
            text=(
                candles[index].label[5:]
                if "-" in candles[index].label
                else candles[index].label
            ),
            fill=theme["muted"],
            anchor="n",
            font=("Segoe UI", 7),
        )

    high_index = max(range(len(candles)), key=lambda index: candles[index].high)
    high_candle = candles[high_index]
    high_x = left + (high_index + 0.5) * step
    high_y = y_for(high_candle.high)
    canvas.create_text(
        high_x,
        max(top + 8, high_y - 9),
        text=fmt_number(high_candle.high),
        fill=theme["up"],
        anchor="s",
        font=("Segoe UI", 8, "bold"),
    )

    latest = candles[-1].close
    latest_y = y_for(latest)
    latest_color = theme["up"] if latest >= candles[-1].open else theme["down"]
    label = fmt_number(latest)
    label_width = max(48, 7 * len(label))
    canvas.create_rectangle(
        right + 4,
        latest_y - 9,
        right + 4 + label_width,
        latest_y + 9,
        fill=latest_color,
        outline=latest_color,
    )
    canvas.create_text(
        right + 8,
        latest_y,
        text=label,
        fill="#ffffff",
        anchor="w",
        font=("Segoe UI", 8, "bold"),
    )


def fmt_number(value: float | int | None, digits: int = 2) -> str:
    if value is None:
        return "--"
    return f"{value:,.{digits}f}"


def fmt_signed(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "--"
    return f"{value:+,.{digits}f}"


def trend_color(theme: dict[str, str], latest: float | None, previous_close: float | None) -> str:
    if latest is None or previous_close is None:
        return theme["accent"]
    return theme["up"] if latest >= previous_close else theme["down"]


def trend_fill(theme: dict[str, str], latest: float | None, previous_close: float | None) -> str:
    if latest is None or previous_close is None:
        return theme["selected"]
    return theme["up_fill"] if latest >= previous_close else theme["down_fill"]


def pct_text(latest: float | None, previous_close: float | None) -> str:
    if latest is None or not previous_close:
        return "--"
    change = latest - previous_close
    pct = change / previous_close * 100
    return f"{fmt_signed(change)} ({fmt_signed(pct)}%)"


def format_percent_with_limit(value: float | None, limit_status: str = "") -> str:
    text = f"{fmt_signed(value)}%"
    return f"{text} {limit_status}" if limit_status else text


@dataclass(frozen=True)
class EtfMarketRow:
    code: str
    name: str
    price: float | None
    previous_close: float | None
    open_price: float | None
    high: float | None
    low: float | None
    volume: int | None
    trade_value: int | None
    transaction: int | None
    market_time: str
    source: str
    market_value: float | None = None
    size_date: str = ""
    listing_date: str = ""
    index_name: str = ""
    issuer: str = ""
    holders: int | None = None
    value_ytd: float | None = None
    volume_ytd: int | None = None
    limit_up_price: float | None = None
    limit_down_price: float | None = None
    is_limit_up: bool = False
    is_limit_down: bool = False

    @property
    def change(self) -> float | None:
        if self.price is None or self.previous_close is None:
            return None
        return self.price - self.previous_close

    @property
    def change_percent(self) -> float | None:
        if self.change is None or not self.previous_close:
            return None
        return self.change / self.previous_close * 100

    @property
    def limit_status(self) -> str:
        if self.is_limit_up:
            return "漲停"
        if self.is_limit_down:
            return "跌停"
        return ""


def security_quote_to_market_row(
    code: str,
    quote: SecurityQuote,
) -> EtfMarketRow:
    return EtfMarketRow(
        code=code,
        name=quote.name,
        price=quote.price,
        previous_close=quote.previous_close,
        open_price=quote.open_price,
        high=quote.high,
        low=quote.low,
        volume=quote.volume,
        trade_value=None,
        transaction=None,
        market_time=quote.market_time,
        source=quote.source,
        limit_up_price=quote.limit_up_price,
        limit_down_price=quote.limit_down_price,
        is_limit_up=quote.is_limit_up,
        is_limit_down=quote.is_limit_down,
    )


@dataclass(frozen=True)
class InstitutionTrade:
    name: str
    buy_amount: int
    sell_amount: int
    net_amount: int


@dataclass(frozen=True)
class InstitutionSnapshot:
    market_date: str
    rows: list[InstitutionTrade]
    source: str = "TWSE"


@dataclass(frozen=True)
class MarketBreadth:
    twse_date: str
    tpex_date: str
    twse_up: int
    twse_limit_up: int
    twse_flat: int
    twse_down: int
    twse_limit_down: int
    tpex_up: int
    tpex_limit_up: int
    tpex_flat: int
    tpex_down: int
    tpex_limit_down: int
    source_label: str = "收盤資料"
    twse_clock: str = ""
    tpex_clock: str = ""

    @property
    def totals(self) -> tuple[int, int, int]:
        return (
            self.twse_up + self.tpex_up,
            self.twse_flat + self.tpex_flat,
            self.twse_down + self.tpex_down,
        )

    @property
    def limit_totals(self) -> tuple[int, int]:
        return (
            self.twse_limit_up + self.tpex_limit_up,
            self.twse_limit_down + self.tpex_limit_down,
        )

    @property
    def dates_match(self) -> bool:
        return bool(self.twse_date and self.twse_date == self.tpex_date)


def parse_amount(value: str | int | None) -> int:
    if value is None:
        return 0
    return int(str(value).replace(",", ""))


def fetch_json(url: str, timeout: int, verify_ssl: bool) -> object:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(
        request,
        timeout=timeout,
        context=make_context(verify_ssl),
    ) as response:
        return json.loads(response.read().decode("utf-8-sig"))


def vix_intraday(meta: dict, now: datetime) -> str:
    session = meta["currentTradingPeriod"]["regular"]
    stamp = meta["regularMarketTime"]
    if not (meta["symbol"] == "^VIX" and session["start"] <= stamp <= now.timestamp() < session["end"]
            and now.timestamp() - stamp <= 1800):
        return ""
    price = float(meta["regularMarketPrice"])
    if not math.isfinite(price) or price <= 0:
        return ""
    local = datetime.fromtimestamp(stamp, us_eastern_timezone(now))
    return f"Yahoo｜{price:.2f} 點｜盤中（可能延遲）{local:%m-%d %H:%M:%S} 美東"


def fetch_taiwan_vix(timeout: int, verify_ssl: bool, points=None) -> str:
    now = datetime.now(timezone(timedelta(hours=8)))
    def read(url, body=None):
        req = urllib.request.Request(url, data=body, headers={
            "User-Agent": "Mozilla/5.0", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout, context=make_context(verify_ssl)) as response:
            return response.read()

    if now.weekday() < 5 and clock_time(8, 45) <= now.time() < clock_time(13, 45):
        try:
            data = json.loads(read("https://mis.taifex.com.tw/futures/api/getQuoteListVIX",
                                   b'{"SortColumn":"","AscDesc":"A"}'))
            for row in data["RtData"]["QuoteList"]:
                if row["SymbolID"] != "TAIWANVIX":
                    continue
                stamp = datetime.strptime(row["CDate"] + row["CTime"], "%Y%m%d%H%M%S").replace(tzinfo=now.tzinfo)
                price = float(row["CLastPrice"])
                if 0 <= (now - stamp).total_seconds() <= 300 and math.isfinite(price) and price > 0:
                    if points is not None:
                        points.append((stamp, price))
                    return f"{price:.2f} 點｜盤中 {stamp:%Y-%m-%d %H:%M:%S}"
        except (KeyError, TypeError, ValueError, OSError, HTTPException):
            pass
    previous = now.replace(day=1) - timedelta(days=1)
    for month in (now, previous):
        url = f"https://www.taifex.com.tw/file/taifex/Dailydownload/vix/log2data/{month:%Y%m}new.txt"
        try:
            rows = re.findall(rb"(?m)^([0-9]{8})\s+([0-9]{8})[ \t]+([0-9]+\.[0-9]+)[ \t]+[0-9.]+", read(url))
            if rows:
                day, tick, price = max(rows)
                stamp = datetime.strptime((day + tick[:6]).decode(), "%Y%m%d%H%M%S")
                return f"{float(price):.2f} 點｜收盤 {stamp:%Y-%m-%d %H:%M:%S}"
        except (OSError, ValueError, HTTPException):
            continue
    raise ValueError("期交所暫無可用報價")


def fetch_vix_close(timeout: int, verify_ssl: bool) -> str:
    url = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=timeout, context=make_context(verify_ssl)) as response:
        rows = csv.DictReader(io.StringIO(response.read().decode("utf-8-sig")))
        last = None
        for row in rows:
            last = row
    if not last:
        raise ValueError("Cboe 未回傳資料")
    day = datetime.strptime(last.get("DATE") or "", "%m/%d/%Y").date()
    close = float(last.get("CLOSE") or "")
    if not math.isfinite(close) or close <= 0:
        raise ValueError("VIX 收盤值無效")
    return f"{close:.2f} 點｜收盤資料 {day}（美東交易日）"


def advance_share(up: int, flat: int, down: int) -> str:
    total = up + flat + down
    return f"{up / total:.1%}" if total else "--"


@shared_report(300)
def fetch_institution_trades(timeout: int, verify_ssl: bool) -> InstitutionSnapshot:
    try:
        return fetch_twse_institutions(timeout, verify_ssl)
    except (RuntimeError, OSError, HTTPException, ValueError):
        pass
    start = datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=14)
    url = ("https://api.finmindtrade.com/api/v4/data?"
           f"dataset=TaiwanStockTotalInstitutionalInvestors&start_date={start}")
    payload = fetch_json(url, timeout, verify_ssl)
    if not isinstance(payload, dict) or payload.get("status") != 200:
        raise RuntimeError("證交所與 FinMind 均未提供法人日報")
    days = defaultdict(dict)
    for row in payload.get("data") or []:
        stamp = row.get("date", "")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", stamp):
            days[stamp][row.get("name")] = row
    groups = (("外資及陸資", ("Foreign_Investor",)), ("投信", ("Investment_Trust",)),
              ("自營商", ("Dealer_self", "Dealer_Hedging")))
    for stamp in sorted(days, reverse=True):
        trades = []
        try:
            for name, keys in groups:
                buy, sell = (sum(int(days[stamp][k][field]) for k in keys) for field in ("buy", "sell"))
                trades.append(InstitutionTrade(name, buy, sell, buy - sell))
        except (KeyError, TypeError, ValueError):
            continue
        return InstitutionSnapshot(stamp.replace("-", ""), trades, "FinMind")
    raise RuntimeError("找不到完整的法人收盤資料")


def fetch_twse_institutions(timeout: int, verify_ssl: bool) -> InstitutionSnapshot:
    payload = fetch_json(INSTITUTION_TRADES_URL, timeout, verify_ssl)
    if not isinstance(payload, dict):
        raise RuntimeError("TWSE 三大法人資料格式錯誤")

    if payload.get("stat") != "OK":
        raise RuntimeError(payload.get("stat") or "TWSE 三大法人資料格式錯誤")

    raw_rows = {
        row[0]: tuple(parse_amount(value) for value in row[1:4])
        for row in payload.get("data", [])
        if len(row) >= 4
    }
    if not payload.get("date") or not {
        "外資及陸資(不含外資自營商)", "投信", "自營商(自行買賣)", "自營商(避險)"
    }.issubset(raw_rows):
        raise RuntimeError("證交所法人日報不完整")
    foreign = raw_rows["外資及陸資(不含外資自營商)"]
    trust = raw_rows.get("投信", (0, 0, 0))
    dealer_parts = [
        raw_rows.get("自營商(自行買賣)", (0, 0, 0)),
        raw_rows.get("自營商(避險)", (0, 0, 0)),
    ]
    dealer = tuple(sum(part[index] for part in dealer_parts) for index in range(3))
    rows = [
        InstitutionTrade("外資及陸資", *foreign),
        InstitutionTrade("投信", *trust),
        InstitutionTrade("自營商", *dealer),
    ]
    return InstitutionSnapshot(payload.get("date", ""), rows)


def parse_breadth_count(value: str | int | None) -> int:
    text = str(value or "0").split("(", 1)[0]
    return parse_amount(text)


def parse_breadth_counts(value: str | int | None) -> tuple[int, int]:
    """Parse TWSE values such as ``652(43)`` into total and limit count."""
    if value is None or not str(value).strip():
        raise RuntimeError("TWSE 漲跌家數欄位為空")
    text = str(value).strip()
    match = re.fullmatch(r"([\d,]+)(?:\(([\d,]+)\))?", text)
    if not match:
        raise RuntimeError(f"TWSE 漲跌家數格式錯誤：{text!r}")
    total = parse_amount(match.group(1))
    limit = parse_amount(match.group(2)) if match.group(2) else 0
    if limit > total:
        raise RuntimeError(
            f"TWSE 漲跌停家數不合理：總數 {total:,}、漲跌停 {limit:,}"
        )
    return total, limit


def roc_date_to_iso(value: str) -> str:
    if len(value) != 7 or not value.isdigit():
        return value
    return f"{int(value[:3]) + 1911:04d}{value[3:]}"


def yahoo_index_breadth(symbol: str, timeout: int, verify_ssl: bool):
    url = "https://tw.stock.yahoo.com/quote/" + urllib.parse.quote(symbol, safe="")
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(request, timeout=timeout, context=make_context(verify_ssl)) as response:
        page = response.read().decode("utf-8")
    marker = re.search(r'"quote"\s*:\s*\{\s*"data"\s*:\s*(?=\{"ask")', page)
    if not marker:
        raise ValueError("缺少市場行情")
    quote, _ = json.JSONDecoder().raw_decode(page, marker.end())
    now = datetime.now(timezone(timedelta(hours=8)))
    stamp = datetime.fromisoformat(quote["regularMarketTime"].replace("Z", "+00:00")).astimezone(now.tzinfo)
    if (quote["symbol"] != symbol or quote["marketStatus"] != "open"
            or stamp.date() != now.date() or not 0 <= (now - stamp).total_seconds() <= 300):
        raise ValueError("非當前盤中行情")
    counts = [int(quote["indexMeta"][key]["raw"]) for key in
              ("upCount", "limitUpCount", "unchangeCount", "downCount", "limitDownCount")]
    up, lu, flat, down, ld = counts
    if min(counts) < 0 or lu > up or ld > down or not up + flat + down:
        raise ValueError("市場統計不完整")
    return stamp, counts


def fetch_dashboard_breadth(timeout: int, verify_ssl: bool) -> MarketBreadth:
    now = datetime.now(timezone(timedelta(hours=8)))
    if now.weekday() < 5 and clock_time(9) <= now.time() < clock_time(13, 30):
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                listed, otc = list(pool.map(lambda s: yahoo_index_breadth(s, timeout, verify_ssl),
                                            ("^TWII", "^TWOII")))
            return MarketBreadth(listed[0].strftime("%Y%m%d"), otc[0].strftime("%Y%m%d"),
                                 *listed[1], *otc[1], "Yahoo 盤中",
                                 listed[0].strftime("%H:%M:%S"), otc[0].strftime("%H:%M:%S"))
        except (ValueError, KeyError, TypeError, OSError, HTTPException):
            pass  # A missing or stale snapshot must not be presented as a live count.
    return fetch_market_breadth(timeout, verify_ssl)


@shared_report(60)
def fetch_market_breadth(timeout: int, verify_ssl: bool) -> MarketBreadth:
    twse_payload = fetch_json(TWSE_BREADTH_URL, timeout, verify_ssl)
    tpex_payload = fetch_json(TPEX_BREADTH_URL, timeout, verify_ssl)
    if not isinstance(twse_payload, dict) or twse_payload.get("stat") != "OK":
        raise RuntimeError("TWSE 上市漲跌家數載入失敗")
    if not isinstance(tpex_payload, list) or not tpex_payload:
        raise RuntimeError("TPEx 上櫃漲跌家數載入失敗")

    breadth_table = next(
        (
            table
            for table in twse_payload.get("tables", [])
            if table.get("title") == "漲跌證券數合計"
        ),
        None,
    )
    if not breadth_table:
        raise RuntimeError("TWSE 上市漲跌家數格式錯誤")
    twse_rows = {row[0]: row for row in breadth_table.get("data", []) if len(row) >= 3}
    tpex = tpex_payload[0]
    required_twse_rows = {"上漲(漲停)", "持平", "下跌(跌停)"}
    missing_twse_rows = required_twse_rows - twse_rows.keys()
    if missing_twse_rows:
        raise RuntimeError(
            "TWSE 漲跌家數缺少欄位：" + "、".join(sorted(missing_twse_rows))
        )
    required_tpex_fields = {
        "Date",
        "PriceRiseCompanyNumbers",
        "LimitUpCompanyNumbers",
        "PriceFlatCompanyNumbers",
        "PriceDeclineCompanyNumbers",
        "LimitDownCompanyNumbers",
    }
    missing_tpex_fields = {
        field
        for field in required_tpex_fields
        if field not in tpex or not str(tpex.get(field, "")).strip()
    }
    if missing_tpex_fields:
        raise RuntimeError(
            "TPEx 漲跌家數缺少欄位：" + "、".join(sorted(missing_tpex_fields))
        )
    twse_up, twse_limit_up = parse_breadth_counts(
        twse_rows["上漲(漲停)"][2]
    )
    twse_down, twse_limit_down = parse_breadth_counts(
        twse_rows["下跌(跌停)"][2]
    )
    tpex_up = parse_amount(tpex.get("PriceRiseCompanyNumbers"))
    tpex_limit_up = parse_amount(tpex.get("LimitUpCompanyNumbers"))
    tpex_down = parse_amount(tpex.get("PriceDeclineCompanyNumbers"))
    tpex_limit_down = parse_amount(tpex.get("LimitDownCompanyNumbers"))
    if tpex_limit_up > tpex_up or tpex_limit_down > tpex_down:
        raise RuntimeError("TPEx 漲跌停家數大於漲跌家數，資料格式可能已變更")
    return MarketBreadth(
        twse_date=twse_payload.get("date", ""),
        tpex_date=roc_date_to_iso(tpex.get("Date", "")),
        twse_up=twse_up,
        twse_limit_up=twse_limit_up,
        twse_flat=parse_breadth_count(twse_rows["持平"][2]),
        twse_down=twse_down,
        twse_limit_down=twse_limit_down,
        tpex_up=tpex_up,
        tpex_limit_up=tpex_limit_up,
        tpex_flat=parse_amount(tpex.get("PriceFlatCompanyNumbers")),
        tpex_down=tpex_down,
        tpex_limit_down=tpex_limit_down,
    )


@shared_report(300)
def fetch_etf_list(timeout: int, verify_ssl: bool) -> list[dict[str, str]]:
    request = urllib.request.Request(ETF_LIST_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(
        request,
        timeout=timeout,
        context=make_context(verify_ssl),
    ) as response:
        rows = json.loads(response.read().decode("utf-8-sig"))
    return [
        row
        for row in rows
        if ETF_CODE_PATTERN.match(row.get("Code", ""))
    ]


def parse_float_text(value: str | float | None) -> float | None:
    try:
        number = float(str(value).replace(",", ""))
        return number if math.isfinite(number) else None
    except ValueError:
        return None


def yahoo_etf_sizes(page: str) -> dict[str, dict[str, str]]:
    marker = re.search(r'"main-0-EtfRanking"\s*:\s*\{', page)
    if not marker:
        return {}
    # Yahoo embeds a JavaScript object; missing performance metrics may be
    # literal undefined rather than JSON null. Only normalize unquoted values.
    fragment = re.sub(r'(:\s*)undefined(?=\s*[,}])', r'\1null', page[marker.end() - 1:])
    table, _ = json.JSONDecoder().raw_decode(fragment)
    profiles = {}
    for row in table.get("list") or []:
        code, _, market = str(row.get("symbol", "")).partition(".")
        size = parse_float_text(row.get("totalAssets"))
        if market == "TW" and ETF_CODE_PATTERN.fullmatch(code) and size is not None and size >= 0:
            profiles[code] = {"totalAv": str(size)}
    return profiles


@shared_report(600)
def fetch_etf_profile_map(timeout: int, verify_ssl: bool) -> dict[str, dict[str, str]]:
    for url in ETF_PRODUCTS_URLS:
        try:
            payload = fetch_json(url, timeout, verify_ssl)
        except (OSError, HTTPException, ValueError):
            continue
        if isinstance(payload, dict) and payload.get("status") == "success":
            profiles = {r["stockNo"]: r for r in payload.get("data") or []
                        if isinstance(r, dict) and r.get("stockNo")}
            if any(parse_float_text(r.get("totalAv")) is not None for r in profiles.values()):
                return profiles
    try:
        request = urllib.request.Request("https://tw.stock.yahoo.com/tw-etf/total-assets",
                                         headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=timeout, context=make_context(verify_ssl)) as response:
            return yahoo_etf_sizes(response.read().decode("utf-8"))
    except (OSError, HTTPException, ValueError):
        return {}


def etf_size_order(row: EtfMarketRow):
    return (row.market_value is None, -(row.market_value or 0), row.code)


def enrich_etf_row(row: EtfMarketRow, profile: dict[str, str] | None) -> EtfMarketRow:
    if not profile:
        return row
    return EtfMarketRow(
        code=row.code,
        name=profile.get("stockName") or row.name,
        price=row.price,
        previous_close=row.previous_close,
        open_price=row.open_price,
        high=row.high,
        low=row.low,
        volume=row.volume,
        trade_value=row.trade_value,
        transaction=row.transaction,
        market_time=row.market_time,
        source=row.source,
        market_value=parse_float_text(profile.get("totalAv")),
        listing_date=profile.get("listingDate", ""),
        index_name=profile.get("indexName", ""),
        issuer=profile.get("issuer", ""),
        holders=to_int(profile.get("holders")),
        value_ytd=parse_float_text(profile.get("valueYTD")),
        volume_ytd=to_int(profile.get("volumeYTD")),
        limit_up_price=row.limit_up_price,
        limit_down_price=row.limit_down_price,
        is_limit_up=row.is_limit_up,
        is_limit_down=row.is_limit_down,
    )


def row_from_openapi(row: dict[str, str]) -> EtfMarketRow:
    price = to_float(row.get("ClosingPrice"))
    change = to_float(row.get("Change"))
    previous_close = price - change if price is not None and change is not None else None
    return EtfMarketRow(
        code=row.get("Code", ""),
        name=row.get("Name", ""),
        price=price,
        previous_close=previous_close,
        open_price=to_float(row.get("OpeningPrice")),
        high=to_float(row.get("HighestPrice")),
        low=to_float(row.get("LowestPrice")),
        volume=to_int(row.get("TradeVolume")),
        trade_value=to_int(row.get("TradeValue")),
        transaction=to_int(row.get("Transaction")),
        market_time=row.get("Date", "--"),
        source="TWSE OpenAPI",
    )


def row_from_mis(item: dict[str, str], fallback: EtfMarketRow | None = None) -> EtfMarketRow:
    price = to_float(item.get("z"))
    bid = first_level(item.get("b"))
    ask = first_level(item.get("a"))
    limit_up_price = to_float(item.get("u"))
    limit_down_price = to_float(item.get("w"))
    if price is None:
        if bid is not None and ask is None:
            price = bid
        elif ask is not None and bid is None:
            price = ask
        elif bid is not None and ask is not None:
            price = (bid + ask) / 2
    previous_close = to_float(item.get("y"))
    if price is None and fallback is not None:
        return fallback
    is_limit_up = (
        price is not None
        and limit_up_price is not None
        and abs(price - limit_up_price) < 1e-9
    )
    is_limit_down = (
        price is not None
        and limit_down_price is not None
        and abs(price - limit_down_price) < 1e-9
    )
    return EtfMarketRow(
        code=item.get("c", fallback.code if fallback else ""),
        name=item.get("n", fallback.name if fallback else ""),
        price=price if price is not None else (fallback.price if fallback else None),
        previous_close=previous_close if previous_close is not None else (fallback.previous_close if fallback else None),
        open_price=to_float(item.get("o")) or (fallback.open_price if fallback else None),
        high=to_float(item.get("h")) or (fallback.high if fallback else None),
        low=to_float(item.get("l")) or (fallback.low if fallback else None),
        volume=to_int(item.get("v")) or (fallback.volume if fallback else None),
        trade_value=fallback.trade_value if fallback else None,
        transaction=fallback.transaction if fallback else None,
        market_time=" ".join(filter(None, (item.get("d"), item.get("t") or item.get("%")))) or "--",
        source="TWSE MIS",
        limit_up_price=limit_up_price,
        limit_down_price=limit_down_price,
        is_limit_up=is_limit_up,
        is_limit_down=is_limit_down,
    )


def chunked(values: list[str], size: int) -> list[list[str]]:
    return [values[index : index + size] for index in range(0, len(values), size)]


def fetch_all_etf_quotes(timeout: int, retries: int, verify_ssl: bool, on_rows=None, on_ranked=None) -> list[EtfMarketRow]:
    def fetch_group(group):
        symbols = "|".join(f"tse_{code}.tw" for code in group)
        data = fetch_twse_json(symbols, timeout, verify_ssl, retries)
        return {item["c"]: row_from_mis(item, fallback[item["c"]])
                for item in data.get("msgArray", []) if item.get("c") in fallback}

    with ThreadPoolExecutor(max_workers=3) as pool:
        profile_job = pool.submit(fetch_etf_profile_map, timeout, verify_ssl)
        openapi_rows = fetch_etf_list(timeout, verify_ssl)
        fallback = {row["Code"]: row_from_openapi(row) for row in openapi_rows}
        codes = list(fallback)
        if on_rows:
            on_rows([fallback[code] for code in sorted(codes)])
        jobs = [pool.submit(fetch_group, group) for group in chunked(codes, ETF_BATCH_SIZE)]
        quotes = {}
        profiles = {}
        for job in as_completed([profile_job, *jobs]):
            if job is profile_job:
                try:
                    profiles = job.result()
                except Exception:
                    profiles = {}
                if profiles and on_ranked:
                    on_ranked(sorted((enrich_etf_row(quotes.get(c, fallback[c]), profiles.get(c))
                                      for c in codes), key=etf_size_order))
                continue
            try:
                batch = job.result()
            except RuntimeError:
                continue
            quotes.update(batch)
            if on_rows and batch:
                on_rows([enrich_etf_row(row, profiles.get(row.code)) for row in batch.values()])

    rows = [
        enrich_etf_row(quotes.get(code, fallback[code]), profiles.get(code))
        for code in codes
    ]
    return sorted(rows, key=etf_size_order)


def fetch_one_etf_quote(code: str, timeout: int, retries: int, verify_ssl: bool) -> EtfMarketRow:
    fallback = None
    profile = None
    try:
        profile = fetch_etf_profile_map(timeout, verify_ssl).get(code)
    except Exception:
        profile = None
    for row in fetch_etf_list(timeout, verify_ssl):
        if row.get("Code") == code:
            fallback = enrich_etf_row(row_from_openapi(row), profile)
            break

    try:
        data = fetch_twse_json(f"tse_{code}.tw", timeout, verify_ssl, retries)
        items = data.get("msgArray", [])
        if items:
            return enrich_etf_row(row_from_mis(items[0], fallback), profile)
    except RuntimeError:
        pass
    if fallback:
        return fallback
    raise RuntimeError(f"找不到 ETF：{code}")


class StockDynamicApp:
    def __init__(
        self,
        root: tk.Tk,
        interval: int,
        source: str,
        timeout: int,
        retries: int,
        include_etfs: bool,
        verify_ssl: bool,
        history_limit: int,
    ) -> None:
        self.root = root
        self.interval = interval
        self.source = source
        self.timeout = timeout
        self.retries = retries
        self.include_etfs = include_etfs
        self.verify_ssl = verify_ssl
        self.history_limit = history_limit
        self.candles: dict[str, list[MarketCandle]] = defaultdict(list)
        self.candle_grains: dict[str, str] = {}
        self.chart_mode = ""
        self.tw_pending = set()
        self.tw_errors = {}
        self.tw_history_key = None
        self.tw_history_updated = 0.0
        self.tw_api_time = ""
        self.index_previous_close: dict[str, float | None] = {}
        self.etf_rows: dict[str, EtfMarketRow] = {}
        self.size_cache = SizeCache() if include_etfs else None
        self.size_retry = {}
        self.size_backoff_until = 0
        self.size_worker_active = False
        self.size_stop = threading.Event()
        self.size_before_batch = {}
        self.size_queue = []
        self.tw_stock_symbols = dict(DEFAULT_TAIWAN_STOCKS)
        self.tw_stock_rows: dict[str, SecurityQuote] = {}
        self.active_page = "taiwan"
        self.us_candles: dict[str, list[MarketCandle]] = defaultdict(list)
        self.us_candle_grains: dict[str, str] = {}
        self.us_chart_mode = ""
        self.us_previous_close: dict[str, float | None] = {}
        self.us_stock_symbols = dict(DEFAULT_US_STOCKS)
        self.us_index_rows: dict[str, SecurityQuote] = {}
        self.adr_rows: dict[str, SecurityQuote] = {}
        self.us_stock_rows: dict[str, SecurityQuote] = {}
        self.us_history_loaded = {}
        self.us_pending = set()
        self.us_errors = {}
        self.market_window: MarketOverviewWindow | None = None
        self.futures_window: TaiwanFuturesWindow | None = None
        self.ai_market_window: MarketAiWindow | None = None
        self.last_quote_status = "正在載入行情"
        self.last_quote_source = source
        self.background_settings_window: tk.Toplevel | None = None
        self.background_image: Image.Image | None = None
        self.background_image_path = ""
        self.background_player = None
        self.background_play_job = None
        self.background_transparency = tk.DoubleVar(value=65.0)
        self.background_transparency_text = tk.StringVar(value="背景透明度：65%")
        self.background_file_text = tk.StringVar(value="尚未載入背景媒體")
        self.background_mode_text = tk.StringVar(value="填滿")
        self.background_photo_refs: dict[tk.Canvas, ImageTk.PhotoImage] = {}
        self.background_frame_labels: dict[ttk.Frame, tk.Canvas] = {}
        self.background_frame_photos: dict[ttk.Frame, ImageTk.PhotoImage] = {}
        self.wallpaper_surfaces = {}
        self.wallpaper_positions = {}
        self.wallpaper_hosts = set()
        self.prepared_wallpaper = {}
        self.wallpaper_layout_due = 0.0
        self.wallpaper_ready = frozenset()
        self.wallpaper_pause_until = 0.0
        self.background_render_cache: dict[tuple[object, ...], Image.Image] = {}
        self.background_bound_hosts: set[str] = set()
        self.background_redraw_job: str | None = None
        self.result_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.loading = False
        self.loading_page = ""
        self.refresh_job: str | None = None
        self.closed = False
        self.theme_name = "night"
        self.theme = THEMES[self.theme_name]

        self.root.title("股票動態儀表板")
        fit_window(self.root, (1240, 840), (560, 440))
        self.resize_chart_job = None
        self.root.configure(bg=self.theme["bg"])
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.status_text = tk.StringVar(value="正在載入行情...")
        self.source_text = tk.StringVar(value=f"來源：{source}")
        self.subtitle_text = tk.StringVar(value="台股四大指數、ETF 與個股即時看板")
        self.page_title = tk.StringVar(value="台股行情")
        self.market_page_button_text = tk.StringVar(value="切換美股")
        self.style = ttk.Style()
        self.card_widgets: list[ttk.Frame] = []
        self.current_layout = None
        self.wallpaper_ui_cost = 0.0
        self.wallpaper_poll_due = 0.0
        self.build_ui()
        self.register_global_background(self.root)
        self.apply_theme()
        self.root.bind("<Configure>", self.on_root_resize)
        self.root.bind("<MouseWheel>", self.on_page_mousewheel, add="+")
        if self.size_cache and self.size_cache.catalog:
            self.update_etfs([replace(row_from_openapi({"Code": c, "Name": name}), source="規模快取")
                              for c, name in self.size_cache.catalog.items()])
        self.refresh()
        self.root.after(50, self.process_results)

    def build_ui(self) -> None:
        self.style.theme_use("clam")
        self.style.configure("Flat.TButton", padding=(14, 7))

        header = ttk.Frame(self.root, style="TFrame")
        header.pack(fill="x")
        self.header_inner = ttk.Frame(header, style="Header.TFrame", padding=(18, 12))
        self.header_inner.pack(fill="x", padx=16, pady=(16, 10))

        title = ttk.Label(
            self.header_inner,
            textvariable=self.page_title,
            style="Header.TLabel",
            font=("Microsoft JhengHei UI", 20, "bold"),
        )
        title.grid(row=0, column=0, sticky="w")
        subtitle = ttk.Label(
            self.header_inner,
            textvariable=self.subtitle_text,
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 10),
        )
        subtitle.grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))
        self.status_label = ttk.Label(
            self.header_inner,
            textvariable=self.status_text,
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 10),
        )
        self.status_label.grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.source_label = ttk.Label(
            self.header_inner,
            textvariable=self.source_text,
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 10),
        )
        self.source_label.grid(row=2, column=1, sticky="e", pady=(8, 0))
        self.header_actions = ttk.Frame(self.header_inner, style="Header.TFrame")
        self.header_actions.grid(row=0, column=1, sticky="e")
        self.header_action_buttons = [
            ttk.Button(
                self.header_actions,
                text="市場籌碼",
                style="Flat.TButton",
                command=self.open_market_overview,
            ),
            ttk.Button(
                self.header_actions,
                text="台指期貨",
                style="Flat.TButton",
                command=self.open_taiwan_futures,
            ),
            ttk.Button(
                self.header_actions,
                textvariable=self.market_page_button_text,
                style="Market.Flat.TButton",
                command=self.switch_market_page,
            ),
            ttk.Button(
                self.header_actions,
                text="AI 盤勢分析",
                style="Flat.TButton",
                command=self.open_ai_market,
            ),
            ttk.Button(
                self.header_actions,
                text="背景設定",
                style="Flat.TButton",
                command=self.open_background_settings,
            ),
            ttk.Button(
                self.header_actions,
                text="立即更新",
                style="Flat.TButton",
                command=self.refresh_all,
            ),
        ]
        self.compact_actions = ttk.Menubutton(self.header_inner, text="功能選單")
        menu = tk.Menu(self.compact_actions, tearoff=False, background=self.theme["surface"],
                       foreground=self.theme["text"])
        for button in self.header_action_buttons:
            menu.add_command(label=button.cget("text"), command=button.invoke)
        menu.configure(postcommand=lambda: menu.entryconfigure(2, label=self.market_page_button_text.get()))
        self.compact_actions.configure(menu=menu)
        for index, button in enumerate(self.header_action_buttons):
            button.grid(row=0, column=index, sticky="ew", padx=(0 if index == 0 else 4, 0))
        self.header_inner.columnconfigure(0, weight=1)

        self.page_host = ttk.Frame(self.root, style="TFrame")
        self.page_host.pack(fill="both", expand=True)
        self.page_host.rowconfigure(0, weight=1)
        self.page_host.columnconfigure(0, weight=1)
        self.taiwan_page = ttk.Frame(self.page_host, style="TFrame")
        self.taiwan_page.grid(row=0, column=0, sticky="nsew")
        self.taiwan_scroll_canvas, self.taiwan_content = self.create_scrollable_page(
            self.taiwan_page
        )

        self.card_frame = ttk.Frame(self.taiwan_content, style="TFrame")
        self.card_frame.pack(fill="x", padx=16, pady=8)
        self.cards: dict[str, dict[str, ttk.Label]] = {}
        for idx, name in enumerate(INDICES.values()):
            frame = ttk.Frame(self.card_frame, style="Card.TFrame", padding=16)
            frame.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else 10, 0))
            self.card_widgets.append(frame)
            accent = tk.Frame(frame, height=4, bg=CHART_COLORS.get(name, self.theme["accent"]))
            accent.pack(fill="x", side="top", pady=(0, 12))
            ttk.Label(
                frame,
                text=name,
                style="CardTitle.TLabel",
                font=("Microsoft JhengHei UI", 11, "bold"),
            ).pack(anchor="w")
            value = ttk.Label(
                frame,
                text="--",
                style="CardValue.TLabel",
                font=("Segoe UI", 25, "bold"),
            )
            value.pack(anchor="w", pady=(10, 2))
            change = ttk.Label(
                frame,
                text="--",
                style="Muted.TLabel",
                font=("Segoe UI", 11, "bold"),
            )
            change.pack(anchor="w")
            time_label = ttk.Label(frame, text="--", style="Muted.TLabel")
            time_label.pack(anchor="w", pady=(8, 0))
            self.cards[name] = {"value": value, "change": change, "time": time_label, "accent": accent}
            self.card_frame.columnconfigure(idx, weight=1, uniform="cards")

        self.body = ttk.Frame(self.taiwan_content, style="TFrame", height=520)
        self.body.grid_propagate(False)
        self.body.columnconfigure(0, weight=3)
        self.body.columnconfigure(1, weight=2)
        self.body.rowconfigure(0, weight=1)

        self.tw_vix_text = tk.StringVar(value="臺指 VIX｜等待期交所行情")
        self.tw_vix_next = 0.0
        self.tw_vix_last = ""
        ttk.Label(self.taiwan_content, textvariable=self.tw_vix_text,
                  style="CardTitle.TLabel", padding=(12, 6)).pack(fill="x", padx=16)
        self.vix_panels = {"taiwan": VixPanel(self.taiwan_content, "臺指 VIX", self.tw_vix_text,
            self.theme, lambda: datetime.now(timezone(timedelta(hours=8))).date())}
        self.vix_history_due = {"taiwan": 0.0, "us": 0.0}
        self.body.pack(fill="both", expand=True, padx=16, pady=(4, 16))
        self.main_pane = tk.PanedWindow(
            self.body,
            orient="horizontal",
            sashwidth=8,
            sashrelief="raised",
            showhandle=True,
            bd=0,
            opaqueresize=True,
        )
        self.main_pane.grid(row=0, column=0, columnspan=2, sticky="nsew")

        self.chart_panel = ttk.Frame(self.main_pane, style="Card.TFrame", padding=16)
        ttk.Label(
            self.chart_panel,
            text="四大指數 K 線與均線",
            style="CardTitle.TLabel",
            font=("Microsoft JhengHei UI", 13, "bold"),
        ).pack(anchor="w")
        self.chart_pane = tk.PanedWindow(
            self.chart_panel,
            orient="vertical",
            sashwidth=7,
            sashrelief="raised",
            showhandle=True,
            bd=0,
            opaqueresize=True,
        )
        self.chart_pane.pack(fill="both", expand=True, pady=(8, 0))
        self.chart_rows: list[tk.PanedWindow] = []
        self.index_canvases: dict[str, tk.Canvas] = {}
        index_names = list(INDICES.values())
        for row_index in range(2):
            row_pane = tk.PanedWindow(
                self.chart_pane,
                orient="horizontal",
                sashwidth=7,
                sashrelief="raised",
                showhandle=True,
                bd=0,
                opaqueresize=True,
            )
            self.chart_rows.append(row_pane)
            self.chart_pane.add(row_pane, stretch="always", minsize=150)
            for col_index in range(2):
                name = index_names[row_index * 2 + col_index]
                canvas = tk.Canvas(
                    row_pane,
                    bg=self.theme["surface"],
                    highlightthickness=0,
                    height=200,
                    width=280,
                )
                self.index_canvases[name] = canvas
                row_pane.add(canvas, stretch="always", minsize=180)
                canvas.bind("<Configure>", self.queue_visible_charts)

        self.right_panel = ttk.Frame(self.main_pane, style="TFrame")
        self.right_panel.rowconfigure(0, weight=1)
        self.right_panel.columnconfigure(0, weight=1)

        self.taiwan_tables_pane = tk.PanedWindow(
            self.right_panel,
            orient="vertical",
            sashwidth=7,
            sashrelief="raised",
            showhandle=True,
            bd=0,
            opaqueresize=True,
        )
        self.taiwan_tables_pane.grid(row=0, column=0, sticky="nsew")

        self.etf_panel = ttk.Frame(
            self.taiwan_tables_pane,
            style="Card.TFrame",
            padding=16,
        )
        self.etf_heading = tk.StringVar(value="台灣上市 ETF｜資產規模載入中")
        ttk.Label(
            self.etf_panel,
            textvariable=self.etf_heading,
            style="CardTitle.TLabel",
            font=("Microsoft JhengHei UI", 13, "bold"),
        ).pack(anchor="w")
        columns = ("code", "name", "market_value", "price", "change", "percent", "volume", "source")
        table_frame = ttk.Frame(self.etf_panel, style="Card.TFrame")
        table_frame.pack(fill="both", expand=True, pady=(8, 0))
        self.etf_tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            height=16,
        )
        etf_scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.etf_tree.yview)
        etf_xscrollbar = ttk.Scrollbar(table_frame, orient="horizontal", command=self.etf_tree.xview)
        self.etf_tree.configure(yscrollcommand=etf_scrollbar.set, xscrollcommand=etf_xscrollbar.set)
        self.etf_tree.tag_configure("up", foreground=self.theme["up"])
        self.etf_tree.tag_configure("down", foreground=self.theme["down"])
        headings = {
            "code": "代號",
            "name": "名稱",
            "market_value": "資產規模(億元)",
            "price": "現價",
            "change": "漲跌",
            "percent": "%",
            "volume": "量",
            "source": "來源",
        }
        widths = {
            "code": 64,
            "name": 160,
            "market_value": 95,
            "price": 80,
            "change": 80,
            "percent": 70,
            "volume": 95,
            "source": 90,
        }
        for column in columns:
            self.etf_tree.heading(column, text=headings[column])
            self.etf_tree.column(column, width=widths[column], anchor="e")
        self.etf_tree.column("code", anchor="w")
        self.etf_tree.column("name", anchor="w")
        self.etf_tree.grid(row=0, column=0, sticky="nsew")
        etf_scrollbar.grid(row=0, column=1, sticky="ns")
        etf_xscrollbar.grid(row=1, column=0, sticky="ew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)
        self.etf_tree.bind("<Double-1>", self.open_selected_etf)
        self.etf_tree.bind("<Return>", self.open_selected_etf)

        self.tw_stock_panel = ttk.Frame(
            self.taiwan_tables_pane,
            style="Card.TFrame",
            padding=16,
        )
        tw_stock_header = ttk.Frame(self.tw_stock_panel, style="Card.TFrame")
        tw_stock_header.pack(fill="x")
        ttk.Label(
            tw_stock_header,
            text="台股個股",
            style="CardTitle.TLabel",
            font=("Microsoft JhengHei UI", 13, "bold"),
        ).pack(side="left")
        self.tw_stock_text = tk.StringVar()
        tw_entry = ttk.Entry(
            tw_stock_header,
            textvariable=self.tw_stock_text,
            width=10,
        )
        tw_entry.bind("<Return>", lambda _: self.add_taiwan_stock_symbol())
        ttk.Button(
            tw_stock_header,
            text="加入代號",
            style="Flat.TButton",
            command=self.add_taiwan_stock_symbol,
        ).pack(side="right")
        tw_entry.pack(side="right", padx=(6, 6))
        ttk.Label(
            self.tw_stock_panel,
            text="輸入代號按 Enter 加入；選取個股後按 Enter 或雙擊查看 K 線",
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 8),
        ).pack(anchor="w", pady=(2, 6))
        self.tw_stock_tree = self.create_taiwan_stock_tree(self.tw_stock_panel)
        seed_watchlist(self.tw_stock_tree, self.tw_stock_symbols)
        self.tw_stock_tree.bind("<Double-1>", self.open_selected_taiwan_stock)
        self.tw_stock_tree.bind("<Return>", self.open_selected_taiwan_stock)

        self.taiwan_tables_pane.add(
            self.etf_panel,
            stretch="always",
            minsize=210,
        )
        self.taiwan_tables_pane.add(
            self.tw_stock_panel,
            stretch="always",
            minsize=190,
        )
        self.main_pane.add(self.chart_panel, stretch="always", minsize=360)
        self.main_pane.add(self.right_panel, stretch="always", minsize=360)
        self.build_us_page()
        self.taiwan_page.tkraise()
        initial_width = self.root.winfo_width()
        self.layout_for_width(initial_width if initial_width > 1 else 1240)

    def create_scrollable_page(
        self,
        parent: ttk.Frame,
    ) -> tuple[tk.Canvas, ttk.Frame]:
        canvas = tk.Canvas(parent, highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        content = ttk.Frame(canvas, style="TFrame")
        canvas.create_window(0, 0, window=content, anchor="nw", tags=("page",))
        content.bind(
            "<Configure>",
            lambda _event, target=canvas: target.configure(
                scrollregion=target.bbox("all")
            ),
        )
        canvas.bind(
            "<Configure>",
            lambda _event: self.fit_page(canvas, content),
        )
        return canvas, content

    @staticmethod
    def fit_page(canvas: tk.Canvas, content: ttk.Frame) -> None:
        # Fill spare viewport height, but never shrink the scrollable content
        # below the height needed by its cards and chart/table panels.
        canvas.itemconfigure(
            "page", width=canvas.winfo_width(),
            height=max(canvas.winfo_height(), content.winfo_reqheight()),
        )

    def create_taiwan_stock_tree(self, parent: ttk.Frame) -> ttk.Treeview:
        table_frame = ttk.Frame(parent, style="Card.TFrame")
        table_frame.pack(fill="both", expand=True)
        columns = (
            "code",
            "name",
            "price",
            "change",
            "percent",
            "volume",
            "time",
            "source",
        )
        tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            height=8,
        )
        scrollbar = ttk.Scrollbar(
            table_frame,
            orient="vertical",
            command=tree.yview,
        )
        xscrollbar = ttk.Scrollbar(
            table_frame,
            orient="horizontal",
            command=tree.xview,
        )
        tree.configure(
            yscrollcommand=scrollbar.set,
            xscrollcommand=xscrollbar.set,
        )
        headings = {
            "code": "代號",
            "name": "名稱",
            "price": "現價",
            "change": "漲跌",
            "percent": "%",
            "volume": "成交量",
            "time": "時間",
            "source": "來源",
        }
        widths = {
            "code": 68,
            "name": 140,
            "price": 82,
            "change": 82,
            "percent": 70,
            "volume": 100,
            "time": 92,
            "source": 110,
        }
        for column in columns:
            tree.heading(column, text=headings[column])
            tree.column(column, width=widths[column], anchor="e")
        tree.column("code", anchor="w")
        tree.column("name", anchor="w")
        tree.column("source", anchor="w")
        tree.tag_configure("up", foreground=self.theme["up"])
        tree.tag_configure("down", foreground=self.theme["down"])
        tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        xscrollbar.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        return tree

    def build_us_page(self) -> None:
        self.us_page = ttk.Frame(self.page_host, style="TFrame")
        self.us_page.grid(row=0, column=0, sticky="nsew")
        self.us_scroll_canvas, self.us_content = self.create_scrollable_page(
            self.us_page
        )

        self.us_card_frame = ttk.Frame(self.us_content, style="TFrame")
        self.us_card_frame.pack(fill="x", padx=16, pady=8)
        self.us_cards: dict[str, dict[str, ttk.Label | tk.Frame]] = {}
        self.us_card_widgets: list[ttk.Frame] = []
        for index, name in enumerate(US_INDEX_SYMBOLS):
            frame = ttk.Frame(self.us_card_frame, style="Card.TFrame", padding=16)
            frame.grid(
                row=0,
                column=index,
                sticky="nsew",
                padx=(0 if index == 0 else 10, 0),
            )
            self.us_card_widgets.append(frame)
            accent = tk.Frame(
                frame,
                height=4,
                bg=CHART_COLORS.get(name, self.theme["accent"]),
            )
            accent.pack(fill="x", side="top", pady=(0, 12))
            ttk.Label(
                frame,
                text=name,
                style="CardTitle.TLabel",
                font=("Microsoft JhengHei UI", 11, "bold"),
            ).pack(anchor="w")
            value = ttk.Label(
                frame,
                text="--",
                style="CardValue.TLabel",
                font=("Segoe UI", 25, "bold"),
            )
            value.pack(anchor="w", pady=(10, 2))
            change = ttk.Label(
                frame,
                text="--",
                style="Muted.TLabel",
                font=("Segoe UI", 11, "bold"),
            )
            change.pack(anchor="w")
            time_label = ttk.Label(frame, text="--", style="Muted.TLabel")
            time_label.pack(anchor="w", pady=(8, 0))
            self.us_cards[name] = {
                "value": value,
                "change": change,
                "time": time_label,
                "accent": accent,
            }
            self.us_card_frame.columnconfigure(index, weight=1, uniform="us_cards")

        self.us_main_pane = tk.PanedWindow(
            self.us_content,
            orient="horizontal",
            height=520,
            sashwidth=8,
            sashrelief="raised",
            showhandle=True,
            bd=0,
            opaqueresize=True,
        )
        self.us_main_pane.pack(fill="both", expand=True, padx=16, pady=(4, 16))

        self.us_chart_panel = ttk.Frame(
            self.us_main_pane,
            style="Card.TFrame",
            padding=16,
        )
        ttk.Label(
            self.us_chart_panel,
            text="美股四大指數 K 線",
            style="CardTitle.TLabel",
            font=("Microsoft JhengHei UI", 13, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            self.us_chart_panel,
            text="美股開盤顯示 5 分 K，休市後自動切換日 K",
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 9),
        ).pack(anchor="w", pady=(2, 6))
        self.vix_text = tk.StringVar(value="VIX 波動率指數｜等待行情")
        self.vix_next_fetch = 0.0
        self.vix_last_close = ""
        self.vix_close_expiry = 0.0
        ttk.Label(self.us_chart_panel, textvariable=self.vix_text,
                  style="CardTitle.TLabel").pack(anchor="w", pady=(0, 4))
        self.vix_panels["us"] = VixPanel(self.us_chart_panel, "美國 VIX", self.vix_text,
            self.theme, lambda: datetime.now(us_eastern_timezone(datetime.now(timezone.utc))).date())
        self.us_chart_grid = ttk.Frame(self.us_chart_panel, style="Card.TFrame")
        self.us_chart_grid.pack(fill="both", expand=True)
        self.us_chart_canvases: dict[str, tk.Canvas] = {}
        for index, name in enumerate(US_CHART_NAMES):
            row = index // 2
            column = index % 2
            canvas = tk.Canvas(
                self.us_chart_grid,
                bg=self.theme["surface"],
                highlightthickness=0,
                height=120,
                width=280,
            )
            canvas.grid(
                row=row,
                column=column,
                sticky="nsew",
                padx=(0 if column == 0 else 4, 4 if column == 0 else 0),
                pady=(0 if row == 0 else 4, 0),
            )
            canvas.bind(
                "<Configure>",
                self.queue_visible_charts,
            )
            self.us_chart_canvases[name] = canvas
        for column in range(2):
            self.us_chart_grid.columnconfigure(column, weight=1, uniform="us_charts")
        for row in range(2):
            self.us_chart_grid.rowconfigure(row, weight=1, uniform="us_charts")

        self.us_tables_pane = tk.PanedWindow(
            self.us_main_pane,
            orient="vertical",
            sashwidth=7,
            sashrelief="raised",
            showhandle=True,
            bd=0,
            opaqueresize=True,
        )
        adr_panel = ttk.Frame(self.us_tables_pane, style="Card.TFrame", padding=14)
        ttk.Label(
            adr_panel,
            text="台灣企業 ADR／ADS（完整清單）",
            style="CardTitle.TLabel",
            font=("Microsoft JhengHei UI", 12, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            adr_panel,
            text="美國交易所與 OTC 市場共 10 檔；無即時行情時仍保留代號",
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 8),
        ).pack(anchor="w", pady=(2, 6))
        self.adr_tree = self.create_security_tree(adr_panel)
        seed_watchlist(self.adr_tree, TAIWAN_ADR_SYMBOLS)

        stocks_panel = ttk.Frame(
            self.us_tables_pane,
            style="Card.TFrame",
            padding=14,
        )
        stock_header = ttk.Frame(stocks_panel, style="Card.TFrame")
        stock_header.pack(fill="x")
        ttk.Label(
            stock_header,
            text="美國個股（常用＋自訂）",
            style="CardTitle.TLabel",
            font=("Microsoft JhengHei UI", 12, "bold"),
        ).pack(side="left")
        self.us_symbol_text = tk.StringVar()
        us_entry = ttk.Entry(
            stock_header,
            textvariable=self.us_symbol_text,
            width=12,
        )
        us_entry.bind("<Return>", lambda _: self.add_us_stock_symbol())
        ttk.Button(
            stock_header,
            text="加入代號",
            style="Flat.TButton",
            command=self.add_us_stock_symbol,
        ).pack(side="right")
        us_entry.pack(side="right", padx=(6, 6))
        ttk.Label(
            stocks_panel,
            text="預載大型個股；可加入任一 Yahoo 美股代號，例如 PLTR、BRK-B",
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 8),
        ).pack(anchor="w", pady=(2, 6))
        self.us_stock_tree = self.create_security_tree(stocks_panel)
        seed_watchlist(self.us_stock_tree, self.us_stock_symbols)

        self.us_tables_pane.add(adr_panel, stretch="always", minsize=170)
        self.us_tables_pane.add(stocks_panel, stretch="always", minsize=210)
        self.us_main_pane.add(self.us_chart_panel, stretch="always", minsize=440)
        self.us_main_pane.add(self.us_tables_pane, stretch="always", minsize=380)

    def create_security_tree(self, parent: ttk.Frame) -> ttk.Treeview:
        table_frame = ttk.Frame(parent, style="Card.TFrame")
        table_frame.pack(fill="both", expand=True)
        columns = (
            "symbol",
            "name",
            "price",
            "change",
            "percent",
            "volume",
            "time",
        )
        tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            height=8,
        )
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        xscrollbar = ttk.Scrollbar(table_frame, orient="horizontal", command=tree.xview)
        tree.configure(
            yscrollcommand=scrollbar.set,
            xscrollcommand=xscrollbar.set,
        )
        headings = {
            "symbol": "代號",
            "name": "名稱",
            "price": "現價(USD)",
            "change": "漲跌",
            "percent": "%",
            "volume": "成交量",
            "time": "台北時間",
        }
        widths = {
            "symbol": 70,
            "name": 155,
            "price": 90,
            "change": 82,
            "percent": 70,
            "volume": 100,
            "time": 98,
        }
        for column in columns:
            tree.heading(column, text=headings[column])
            tree.column(column, width=widths[column], anchor="e")
        tree.column("symbol", anchor="w")
        tree.column("name", anchor="w")
        tree.tag_configure("up", foreground=self.theme["up"])
        tree.tag_configure("down", foreground=self.theme["down"])
        tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        xscrollbar.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        return tree

    def on_root_resize(self, event: tk.Event) -> None:
        if event.widget is self.root:
            self.layout_for_width(event.width)
            self.schedule_background_redraw()

    def on_page_mousewheel(self, event: tk.Event) -> str | None:
        self.defer_wallpaper_paint()
        if isinstance(event.widget, ttk.Treeview):
            return None
        canvas = (
            self.us_scroll_canvas
            if self.active_page == "us"
            else self.taiwan_scroll_canvas
        )
        canvas.yview_scroll(-int(event.delta / 120), "units")
        return "break"

    def refresh_page_scrollregions(self) -> None:
        for canvas, content in (
            (self.taiwan_scroll_canvas, self.taiwan_content),
            (self.us_scroll_canvas, self.us_content),
        ):
            self.fit_page(canvas, content)
            canvas.configure(scrollregion=canvas.bbox("all"))

    def layout_for_width(self, width: int, force: bool = False) -> None:
        physical_width = width
        scale = display_scale(self.root)
        width = round(width / scale)
        card_columns = 4
        if width < 620:
            card_columns = 1
        elif width < 840:
            card_columns = 2

        stacked_body = width < 900
        compact_charts = width < 760
        stacked_header = width < 1120
        action_columns = 2 if width < 500 else 3 if width < 840 else 6
        menu_only = stacked_header and (width < 590 or self.root.winfo_height() / scale < 490)
        layout_key = (card_columns, stacked_body, compact_charts, stacked_header, action_columns, menu_only)
        wrap = max(120, physical_width - round(80 * scale))
        for label in (self.source_label, self.status_label):
            label.configure(wraplength=wrap if stacked_header else wrap // 2, justify="left")
        if self.current_layout == layout_key and not force:
            return
        self.current_layout = layout_key

        self.header_actions.grid_forget()
        self.compact_actions.grid_remove()
        self.source_label.grid_forget()
        if stacked_header:
            self.source_label.grid(
                row=3,
                column=0,
                columnspan=2,
                sticky="w",
                pady=(4, 0),
            )
            self.header_actions.grid(
                row=4,
                column=0,
                columnspan=2,
                sticky="ew",
                pady=(10, 0),
            )
        else:
            self.source_label.grid(row=2, column=1, sticky="e", pady=(8, 0))
            self.header_actions.grid(row=0, column=1, sticky="e")
        if menu_only:
            self.header_actions.grid_remove()
            self.compact_actions.grid(row=0, column=1, sticky="e")
        self.status_label.grid_configure(columnspan=2 if stacked_header else 1)
        for row in range(2):
            self.header_actions.rowconfigure(row, weight=0)
        for column in range(6):
            self.header_actions.columnconfigure(column, weight=0, uniform="")
        for index, button in enumerate(self.header_action_buttons):
            button.grid_forget()
            row, column = divmod(index, action_columns)
            button.grid(
                row=row,
                column=column,
                sticky="ew",
                padx=(0 if column == 0 else 4, 0),
                pady=(0 if row == 0 else 4, 0),
            )
        for column in range(action_columns):
            self.header_actions.columnconfigure(
                column, weight=1, uniform="header_actions"
            )
        self.style.configure(
            "Flat.TButton",
            padding=(8, 5) if width < 900 else (14, 7),
        )

        for column in range(4):
            self.card_frame.columnconfigure(column, weight=0, uniform="")
        for row in range(4):
            self.card_frame.rowconfigure(row, weight=0)
        for idx, frame in enumerate(self.card_widgets):
            frame.grid_forget()
            row = idx // card_columns
            column = idx % card_columns
            padx = (0 if column == 0 else 10, 0)
            pady = (0 if row == 0 else 10, 0)
            frame.grid(row=row, column=column, sticky="nsew", padx=padx, pady=pady)
        for column in range(card_columns):
            self.card_frame.columnconfigure(column, weight=1, uniform="cards")
        for row in range((len(self.card_widgets) + card_columns - 1) // card_columns):
            self.card_frame.rowconfigure(row, weight=1)

        for column in range(4):
            self.us_card_frame.columnconfigure(column, weight=0, uniform="")
        for row in range(4):
            self.us_card_frame.rowconfigure(row, weight=0)
        for index, frame in enumerate(self.us_card_widgets):
            frame.grid_forget()
            row = index // card_columns
            column = index % card_columns
            frame.grid(
                row=row,
                column=column,
                sticky="nsew",
                padx=(0 if column == 0 else 10, 0),
                pady=(0 if row == 0 else 10, 0),
            )
        for column in range(card_columns):
            self.us_card_frame.columnconfigure(column, weight=1, uniform="us_cards")
        for row in range(
            (len(self.us_card_widgets) + card_columns - 1) // card_columns
        ):
            self.us_card_frame.rowconfigure(row, weight=1)

        for index in range(2):
            self.body.columnconfigure(index, weight=0)
            self.body.rowconfigure(index, weight=0)
        self.body.grid_columnconfigure(0, minsize=0)
        self.body.grid_columnconfigure(1, minsize=0)
        self.body.grid_rowconfigure(0, minsize=0)
        self.body.grid_rowconfigure(1, minsize=0)

        if stacked_body:
            self.body.columnconfigure(0, weight=1)
            self.body.rowconfigure(0, weight=3)
            self.main_pane.configure(orient="vertical")
            self.us_main_pane.configure(orient="vertical")
            self.main_pane.grid(row=0, column=0, sticky="nsew")
        else:
            self.body.columnconfigure(0, weight=3)
            self.body.columnconfigure(1, weight=2)
            self.body.rowconfigure(0, weight=1)
            self.main_pane.configure(orient="horizontal")
            self.us_main_pane.configure(orient="horizontal")
            self.main_pane.grid(row=0, column=0, columnspan=2, sticky="nsew")

        body_height = round((1050 if compact_charts else 860 if stacked_body else 520) * scale)
        self.body.configure(height=body_height)
        self.us_main_pane.configure(height=body_height)
        for row_pane in self.chart_rows:
            row_pane.configure(orient="vertical" if compact_charts else "horizontal")
            self.chart_pane.paneconfigure(
                row_pane,
                minsize=210 if compact_charts else 150,
            )
            for canvas in row_pane.panes():
                row_pane.paneconfigure(
                    canvas,
                    minsize=100 if compact_charts else 180,
                )

        for row in range(4):
            self.us_chart_grid.rowconfigure(row, weight=0, uniform="")
        for column in range(2):
            self.us_chart_grid.columnconfigure(column, weight=0, uniform="")
        for index, name in enumerate(US_CHART_NAMES):
            canvas = self.us_chart_canvases[name]
            canvas.grid_forget()
            row = index if compact_charts else index // 2
            column = 0 if compact_charts else index % 2
            canvas.grid(
                row=row,
                column=column,
                sticky="nsew",
                padx=(0 if column == 0 else 4, 4 if column == 0 and not compact_charts else 0),
                pady=(0 if row == 0 else 4, 0),
            )
        us_rows = 4 if compact_charts else 2
        us_columns = 1 if compact_charts else 2
        for row in range(us_rows):
            self.us_chart_grid.rowconfigure(row, weight=1, uniform="us_chart_rows")
        for column in range(us_columns):
            self.us_chart_grid.columnconfigure(column, weight=1, uniform="us_charts")

        self.queue_visible_charts()
        self.root.after_idle(self.position_responsive_panes)
        self.root.after_idle(self.refresh_page_scrollregions)

    def queue_visible_charts(self, _event=None):
        # Coalesce resize bursts from eight canvases into one visible-page draw.
        if self.resize_chart_job is None and not self.closed:
            self.resize_chart_job = self.root.after(32, self.draw_resized_page)

    def draw_resized_page(self):
        self.resize_chart_job = None
        (self.draw_us_charts if self.active_page == "us" else self.draw_chart)()

    def position_responsive_panes(self) -> None:
        stacked = self.current_layout[1] if self.current_layout else False
        for pane, leading_min, trailing_min in (
            (self.main_pane, 360, 360),
            (self.us_main_pane, 440, 380),
        ):
            divider = int(pane.cget("sashwidth")) + 4
            if stacked:
                available = pane.winfo_height()
                position = max(
                    leading_min,
                    min(
                        int(available * 0.55),
                        available - trailing_min - divider,
                    ),
                )
                pane.sash_place(0, 0, position)
            else:
                available = pane.winfo_width()
                position = max(
                    leading_min,
                    min(
                        int(available * 0.56),
                        available - trailing_min - divider,
                    ),
                )
                pane.sash_place(0, position, 0)

    def open_background_settings(self) -> None:
        if self.background_settings_window and self.background_settings_window.winfo_exists():
            self.background_settings_window.deiconify()
            self.background_settings_window.lift()
            self.background_settings_window.focus_force()
            return

        window = tk.Toplevel(self.root)
        self.background_settings_window = window
        window.title("Dashboard 背景設定")
        fit_window(window, (520, 315), (460, 295))
        window.transient(self.root)
        window.configure(bg=self.theme["bg"])
        window.protocol("WM_DELETE_WINDOW", self.close_background_settings)

        panel = ttk.Frame(window, style="Card.TFrame", padding=20)
        panel.pack(fill="both", expand=True, padx=16, pady=16)
        ttk.Label(
            panel,
            text="自訂 Dashboard 背景",
            style="CardTitle.TLabel",
            font=("Microsoft JhengHei UI", 13, "bold"),
        ).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(
            panel,
            textvariable=self.background_file_text,
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 9),
        ).grid(row=1, column=0, columnspan=3, sticky="ew", pady=(8, 14))

        ttk.Button(
            panel,
            text="載入圖片／動畫／影片",
            style="Flat.TButton",
            command=self.load_background_image,
        ).grid(row=2, column=0, sticky="w")
        ttk.Button(
            panel,
            text="清除背景",
            style="Flat.TButton",
            command=self.clear_background_image,
        ).grid(row=2, column=1, sticky="w", padx=(8, 0))

        ttk.Label(
            panel,
            textvariable=self.background_transparency_text,
            style="CardTitle.TLabel",
            font=("Microsoft JhengHei UI", 10, "bold"),
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=(18, 4))
        transparency_scale = ttk.Scale(
            panel,
            from_=0,
            to=100,
            variable=self.background_transparency,
            command=self.on_background_transparency_changed,
        )
        transparency_scale.grid(row=4, column=0, columnspan=3, sticky="ew")
        ttk.Label(
            panel,
            text="0% 完全顯示圖片；100% 完全隱藏圖片",
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 9),
        ).grid(row=5, column=0, columnspan=3, sticky="w", pady=(5, 0))
        ttk.Label(
            panel,
            text="背景配置",
            style="CardTitle.TLabel",
            font=("Microsoft JhengHei UI", 10, "bold"),
        ).grid(row=6, column=0, columnspan=3, sticky="w", pady=(16, 5))
        mode_picker = ttk.Combobox(
            panel,
            state="readonly",
            textvariable=self.background_mode_text,
            values=list(DASHBOARD_BACKGROUND_MODES),
            width=14,
        )
        mode_picker.grid(row=7, column=0, columnspan=2, sticky="w")
        mode_picker.bind("<<ComboboxSelected>>", self.on_background_mode_changed)
        panel.columnconfigure(2, weight=1)
        self.register_global_background(window)
        self.redraw_global_backgrounds()

    def close_background_settings(self) -> None:
        if self.background_settings_window:
            self.background_settings_window.destroy()
            self.background_settings_window = None

    def load_background_image(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.background_settings_window or self.root,
            title="選擇 Dashboard 背景媒體",
            filetypes=[
                ("支援的媒體", "*.png *.jpg *.jpeg *.bmp *.gif *.webp *.mp4"),
                ("GIF 動畫", "*.gif"),
                ("MP4 影片（靜音循環）", "*.mp4"),
                ("PNG", "*.png"),
                ("JPEG", "*.jpg *.jpeg"),
                ("所有檔案", "*.*"),
            ],
        )
        if not path:
            return
        if Path(path).suffix.lower() in {".gif", ".mp4"}:
            self.stop_background_playback()
            self.background_file_text.set(f"正在載入：{Path(path).name}")
            self.background_player = MediaPlayer(path, self.animation_specs())
            self.poll_background_frame(path)
            return
        try:
            with Image.open(path) as source_image:
                self.background_image = ImageOps.exif_transpose(source_image).convert("RGB").copy()
        except (OSError, ValueError) as exc:
            messagebox.showerror(
                "無法載入背景圖片",
                f"圖片格式無法讀取：\n{exc}",
                parent=self.background_settings_window or self.root,
            )
            return

        self.stop_background_playback()
        self.background_image_path = path
        self.background_file_text.set(f"已載入：{Path(path).name}")
        self.status_text.set(f"Dashboard 背景已更新：{Path(path).name}")
        self.background_render_cache.clear()
        self.redraw_background_charts()

    def stop_background_playback(self):
        self.wallpaper_ui_cost = self.wallpaper_poll_due = 0.0
        self.prepared_wallpaper.clear()
        self.wallpaper_layout_due = 0.0
        self.wallpaper_ready = frozenset()
        self.wallpaper_surfaces.clear()
        self.wallpaper_positions.clear()
        if self.background_player:
            self.background_player.stop.set()
            self.background_player = None
        if self.background_play_job:
            self.root.after_cancel(self.background_play_job)
            self.background_play_job = None

    def animation_specs(self):
        opacity = 100 - round(self.background_transparency.get())
        specs = set()
        for host in tuple(self.wallpaper_hosts):
            if not host.winfo_exists():
                self.wallpaper_hosts.discard(host)
            elif opacity and host.winfo_viewable():
                specs.add(((max(1, host.winfo_width()), max(1, host.winfo_height())),
                           self.background_mode(), opacity, self.theme["bg"]))
        return tuple(specs)

    def animation_visible(self, widget):
        hidden = self.us_page if self.active_page == "taiwan" else self.taiwan_page
        return not (widget == hidden or str(widget).startswith(str(hidden) + ".")) and widget.winfo_viewable()

    def poll_background_frame(self, path):
        started = time.monotonic()
        self.background_play_job = None
        player = self.background_player
        if self.closed or player is None:
            return
        player.specs = self.animation_specs()
        if started < self.wallpaper_pause_until:
            self.wallpaper_poll_due = 0.0
            self.background_play_job = self.root.after(32, self.poll_background_frame, path)
            return
        try:
            frame, prepared, error, done = player.latest.pop()
        except IndexError:
            pass
        else:
            if error:
                self.stop_background_playback()
                self.status_text.set("背景播放失敗：" + Path(path).name)
                messagebox.showerror("背景媒體無法播放", error,
                                     parent=self.background_settings_window or self.root)
                return
            first = self.background_image_path != path or not self.wallpaper_layout_due
            self.background_image_path = path
            if first:
                self.background_file_text.set(f"已載入：{Path(path).name}")
            if frame is not None:
                self.background_image = frame
            elif self.background_image is None and prepared:
                # The GUI may miss the entire warm-up loop while a dialog is
                # open. Cached surfaces are already ready to show.
                self.background_image = next(iter(prepared.values()))
            self.prepared_wallpaper = prepared
            self.background_render_cache.clear()
            ready = frozenset(prepared).intersection(player.specs)
            layout_changed = ready != self.wallpaper_ready
            self.wallpaper_ready = ready
            if ready:
                # One upload per visible window. Tk invalidates all existing
                # image items; there is no need to walk every widget per frame.
                for host in self.wallpaper_hosts:
                    if host.winfo_viewable():
                        rendered = self.build_host_background(host, self.theme)
                        if rendered is not None:
                            self.shared_wallpaper(host, rendered)
                if first or layout_changed or started >= self.wallpaper_layout_due:
                    self.redraw_global_backgrounds()
                    for canvas in list(self.background_photo_refs):
                        if not canvas.winfo_exists():
                            self.background_photo_refs.pop(canvas, None)
                        elif self.animation_visible(canvas):
                            self.draw_canvas_background(canvas, canvas.winfo_width(), canvas.winfo_height())
                    if first or layout_changed:
                        (self.draw_us_charts if self.active_page == "us" else self.draw_chart)()
                        if self.futures_window and not self.futures_window.closed:
                            self.futures_window.draw_charts()
                    self.wallpaper_layout_due = started + 0.25
            if done:
                self.stop_background_playback()
                self.redraw_background_charts()
                return
        # Check for GIF frames more frequently than the 40 ms interval used
        # by many animations. Yield to Tk between paints; never queue a backlog.
        cadence = 16 if path.lower().endswith(".gif") else 50
        now = time.monotonic()
        cost = (now - started) * 1000
        lag = max(0, started - self.wallpaper_poll_due) * 1000 if self.wallpaper_poll_due else 0
        self.wallpaper_ui_cost = .8 * self.wallpaper_ui_cost + .2 * min(100, cost + lag)
        # Reserve event-loop time for quotes and input on slow devices. This
        # changes only decorative frame presentation, never market polling.
        delay = max(8, cadence - int(cost), int(self.wallpaper_ui_cost * 1.5))
        self.wallpaper_poll_due = now + delay / 1000
        self.background_play_job = self.root.after(delay, self.poll_background_frame, path)

    def clear_background_image(self) -> None:
        self.stop_background_playback()
        self.background_image = None
        self.background_image_path = ""
        self.background_file_text.set("尚未載入背景媒體")
        self.background_photo_refs.clear()
        self.background_frame_photos.clear()
        self.background_render_cache.clear()
        self.status_text.set("Dashboard 背景已清除")
        self.redraw_background_charts()

    def on_background_transparency_changed(self, value: str) -> None:
        transparency = max(0, min(100, round(float(value))))
        self.background_transparency_text.set(f"背景透明度：{transparency}%")
        self.background_render_cache.clear()
        self.schedule_background_redraw()

    def on_background_mode_changed(self, _event: tk.Event | None = None) -> None:
        mode_label = self.background_mode_text.get()
        if mode_label not in DASHBOARD_BACKGROUND_MODES:
            self.background_mode_text.set("填滿")
            mode_label = "填滿"
        self.background_render_cache.clear()
        self.status_text.set(f"Dashboard 背景配置：{mode_label}")
        self.schedule_background_redraw()

    def schedule_background_redraw(self, delay_ms: int = 70) -> None:
        if self.background_redraw_job:
            try:
                self.root.after_cancel(self.background_redraw_job)
            except tk.TclError:
                pass
        self.background_redraw_job = self.root.after(delay_ms, self.redraw_background_charts)

    def redraw_background_charts(self) -> None:
        self.background_redraw_job = None
        self.redraw_global_backgrounds()
        self.draw_chart()
        self.draw_us_charts()
        if self.futures_window and not self.futures_window.closed:
            self.futures_window.draw_charts()

    def register_global_background(self, container: tk.Misc) -> None:
        """Place synchronized wallpaper slices behind every ttk frame."""
        children = list(container.winfo_children())
        for child in children:
            if isinstance(child, ttk.Frame) and child not in self.background_frame_labels:
                self.background_frame_labels[child] = tk.Canvas(
                    child,
                    bd=0,
                    highlightthickness=0,
                    width=1, height=1, bg=self.theme["bg"],
                )
            self.register_global_background(child)

        host = container.winfo_toplevel()
        self.wallpaper_hosts.add(host)
        host_key = str(host)
        if host_key not in self.background_bound_hosts:
            host.bind("<Configure>", self.on_background_host_resize, add="+")
            for sequence in ("<B1-Motion>", "<MouseWheel>", "<ButtonPress-1>", "<KeyPress>"):
                host.bind(sequence, self.defer_wallpaper_paint, add="+")
            self.background_bound_hosts.add(host_key)

    def defer_wallpaper_paint(self, _event=None):
        # Prefer input/scroll/resize over repainting decorative animation.
        if self.background_player:
            self.wallpaper_pause_until = time.monotonic() + .12

    def on_background_host_resize(self, event: tk.Event) -> None:
        if event.widget is event.widget.winfo_toplevel():
            self.defer_wallpaper_paint()
            self.background_render_cache.clear()
            self.schedule_background_redraw(90)

    def background_mode(self) -> str:
        return DASHBOARD_BACKGROUND_MODES.get(self.background_mode_text.get(), "fill")

    def build_host_background(
        self,
        host: tk.Misc,
        theme: dict[str, str],
    ) -> Image.Image | None:
        if self.background_image is None:
            return None
        image_visibility = 1.0 - (float(self.background_transparency.get()) / 100.0)
        if image_visibility <= 0:
            return None

        width = max(1, int(host.winfo_width()))
        height = max(1, int(host.winfo_height()))
        mode = self.background_mode()
        if self.background_player:
            # A resize/settings change may be one decoded frame ahead of us.
            # Never synchronously scale a large source as a fallback.
            return self.prepared_wallpaper.get(((width, height), mode,
                                                round(image_visibility * 100), theme["bg"]))
        cache_key = (
            str(host),
            width,
            height,
            mode,
            round(image_visibility, 3),
            id(self.background_image),
            theme["bg"],
        )
        cached = self.background_render_cache.get(cache_key)
        if cached is not None:
            return cached

        base_color = ImageColor.getrgb(theme["bg"])
        base = Image.new("RGB", (width, height), base_color)
        source = on_background(self.background_image, theme["bg"])
        resample = Image.Resampling.BILINEAR if self.background_player else Image.Resampling.LANCZOS
        if mode not in ("stretch", "fill"):
            layout = base.copy()
        if mode == "stretch":
            layout = source.resize((width, height), resample)
        elif mode == "fill":
            layout = ImageOps.fit(
                source,
                (width, height),
                method=resample,
            )
        elif mode == "fit":
            fitted = ImageOps.contain(
                source,
                (width, height),
                method=resample,
            )
            layout.paste(fitted, ((width - fitted.width) // 2, (height - fitted.height) // 2))
        elif mode == "tile":
            for x in range(0, width, source.width):
                for y in range(0, height, source.height):
                    layout.paste(source, (x, y))
        else:  # center
            layout.paste(source, ((width - source.width) // 2, (height - source.height) // 2))

        rendered = Image.blend(base, layout, image_visibility)
        self.background_render_cache = {
            key: value
            for key, value in self.background_render_cache.items()
            if key[0] != str(host)
        }
        self.background_render_cache[cache_key] = rendered
        return rendered

    @staticmethod
    def crop_widget_background(
        host_background: Image.Image,
        widget: tk.Misc,
        host: tk.Misc,
        width: int,
        height: int,
    ) -> Image.Image:
        x = widget.winfo_rootx() - host.winfo_rootx()
        y = widget.winfo_rooty() - host.winfo_rooty()
        return host_background.crop((x, y, x + width, y + height))

    def shared_wallpaper(self, host, rendered):
        previous = self.wallpaper_surfaces.get(host)
        if previous and previous[0] is rendered:
            return previous[1]
        if previous and previous[0].size == rendered.size:
            photo = previous[1]
            photo.paste(rendered)
        else:
            photo = ImageTk.PhotoImage(rendered, master=host)
        self.wallpaper_surfaces[host] = (rendered, photo)
        return photo

    def redraw_global_backgrounds(self) -> None:
        if self.background_image is None or self.background_transparency.get() >= 100:
            for label in self.background_frame_labels.values():
                try:
                    label.place_forget()
                except tk.TclError:
                    pass
            self.background_frame_photos.clear()
            self.wallpaper_positions.clear()
            return

        invalid_frames: list[ttk.Frame] = []
        for frame, label in list(self.background_frame_labels.items()):
            try:
                if not frame.winfo_exists():
                    invalid_frames.append(frame)
                    continue
                if self.background_player and (not self.animation_visible(frame)
                                               or not self.has_exposed_background(frame, label)):
                    if frame in self.wallpaper_positions:
                        label.delete("wallpaper")
                        label.place_forget()
                        self.wallpaper_positions.pop(frame, None)
                    continue
                host = frame.winfo_toplevel()
                frame_width = max(1, frame.winfo_width())
                frame_height = max(1, frame.winfo_height())
                host_background = self.build_host_background(host, self.theme)
                if host_background is None:
                    label.place_forget()
                    self.wallpaper_positions.pop(frame, None)
                    continue
                if self.background_player:
                    # A frame-sized canvas clips the shared texture at draw time.
                    photo = self.shared_wallpaper(host, host_background)
                    x = host.winfo_rootx() - frame.winfo_rootx()
                    y = host.winfo_rooty() - frame.winfo_rooty()
                    position = (photo, x, y, host_background.size)
                    if self.wallpaper_positions.get(frame) != position:
                        self.place_wallpaper_tile(label, photo, x, y)
                        self.wallpaper_positions[frame] = position
                    continue
                crop = self.crop_widget_background(
                    host_background,
                    frame,
                    host,
                    frame_width,
                    frame_height,
                )
                photo = ImageTk.PhotoImage(crop, master=label)
                self.background_frame_photos[frame] = photo
                self.place_wallpaper_tile(label, photo, 0, 0)
            except tk.TclError:
                invalid_frames.append(frame)
        for frame in invalid_frames:
            self.background_frame_labels.pop(frame, None)
            self.background_frame_photos.pop(frame, None)
            self.wallpaper_positions.pop(frame, None)
        for host in list(self.wallpaper_surfaces):
            if not host.winfo_exists():
                del self.wallpaper_surfaces[host]

    @staticmethod
    def has_exposed_background(frame, tile):
        # Container frames often sit entirely behind their children. A mapped
        # wallpaper canvas there still gets invalidated on every Tk photo paste.
        regions = [(0, 0, frame.winfo_width(), frame.winfo_height())]
        for child in frame.winfo_children():
            if child == tile or not child.winfo_ismapped() or isinstance(child, tk.Toplevel):
                continue
            x, y = child.winfo_x(), child.winfo_y()
            right, bottom = x + child.winfo_width(), y + child.winfo_height()
            visible = []
            for l,t,r,b in regions:
                a,c,d,e = max(l,x), max(t,y), min(r,right), min(b,bottom)
                if a >= d or c >= e:
                    visible.append((l,t,r,b))
                    continue
                if t < c: visible.append((l,t,r,c))
                if e < b: visible.append((l,e,r,b))
                if l < a: visible.append((l,c,a,e))
                if d < r: visible.append((d,c,r,e))
            if not visible:
                return False
            regions = visible
        return True

    @staticmethod
    def place_wallpaper_tile(tile, photo, x, y):
        if tile.find_withtag("wallpaper"):
            tile.itemconfigure("wallpaper", image=photo)
            tile.coords("wallpaper", x, y)
        else:
            tile.create_image(x, y, anchor="nw", image=photo, tags="wallpaper")
        if not tile.winfo_manager():
            # The texture offset is relative to the frame's outer origin.
            # ttk includes padding in its internal border; place's default
            # "inside" would shift and clip every slice on padded cards.
            tile.place(x=0, y=0, relwidth=1, relheight=1, bordermode="ignore")
            tile.tk.call("lower", tile._w)

    def draw_canvas_background(
        self,
        canvas: tk.Canvas,
        width: int,
        height: int,
        theme: dict[str, str] | None = None,
    ) -> bool:
        if self.background_image is None or (self.background_player and not self.animation_visible(canvas)):
            self.background_photo_refs.pop(canvas, None)
            return False

        target_width = max(1, int(width))
        target_height = max(1, int(height))
        active_theme = theme or self.theme
        host = canvas.winfo_toplevel()
        host_background = self.build_host_background(host, active_theme)
        if host_background is None:
            self.background_photo_refs.pop(canvas, None)
            return False
        x = y = 0
        if self.background_player:
            photo = self.shared_wallpaper(host, host_background)
            x = host.winfo_rootx() - canvas.winfo_rootx()
            y = host.winfo_rooty() - canvas.winfo_rooty()
        else:
            crop = self.crop_widget_background(host_background, canvas, host, target_width, target_height)
            photo = ImageTk.PhotoImage(crop, master=canvas)
        self.background_photo_refs[canvas] = photo
        if canvas.find_withtag("dashboard_background"):
            canvas.itemconfigure("dashboard_background", image=photo)
            canvas.coords("dashboard_background", x, y)
        else:
            canvas.create_image(x, y, image=photo, anchor="nw", tags=("dashboard_background",))
        return True

    def apply_theme(self) -> None:
        theme = self.theme
        self.root.configure(bg=theme["bg"])
        self.taiwan_scroll_canvas.configure(bg=theme["bg"])
        self.us_scroll_canvas.configure(bg=theme["bg"])

        self.style.configure("TFrame", background=theme["bg"])
        self.style.configure("Header.TFrame", background=theme["surface"])
        self.style.configure("Header.TLabel", background=theme["surface"], foreground=theme["text"])
        self.style.configure("Muted.TLabel", background=theme["surface"], foreground=theme["muted"])
        self.style.configure("PageMuted.TLabel", background=theme["bg"], foreground=theme["muted"])
        self.style.configure("Card.TFrame", background=theme["surface"], relief="flat")
        self.style.configure("CardTitle.TLabel", background=theme["surface"], foreground=theme["text"])
        self.style.configure("CardValue.TLabel", background=theme["surface"], foreground=theme["text"])
        self.style.configure("Up.TLabel", background=theme["surface"], foreground=theme["up"])
        self.style.configure("Down.TLabel", background=theme["surface"], foreground=theme["down"])
        self.style.configure("Neutral.TLabel", background=theme["surface"], foreground=theme["muted"])
        # clam's default bevels, scrollbars and white inputs otherwise stay light
        # even when their containing dashboard and detached windows are dark.
        self.style.configure("TButton", font=("Microsoft JhengHei UI", 9),
                             background=theme["surface_alt"], foreground=theme["text"],
                             bordercolor=theme["line"], lightcolor=theme["line"],
                             darkcolor=theme["line"], focuscolor=theme["accent"], relief="flat")
        self.style.map("TButton", background=[("pressed", theme["line"]), ("active", theme["selected"])],
                       bordercolor=[("focus", theme["accent"])], foreground=[("disabled", theme["muted"])])
        self.style.configure("Market.Flat.TButton", background=theme["selected"],
                             foreground=theme["text"], font=("Microsoft JhengHei UI", 9, "bold"))
        self.style.configure("TEntry", fieldbackground=theme["surface_alt"], foreground=theme["text"],
                             insertcolor=theme["text"], bordercolor=theme["line"], padding=(6, 4))
        self.style.map("TEntry", bordercolor=[("focus", theme["accent"])])
        self.style.configure("TScrollbar", background=theme["line"], troughcolor=theme["surface_alt"],
                             bordercolor=theme["surface_alt"], arrowcolor=theme["muted"],
                             lightcolor=theme["line"], darkcolor=theme["line"])
        self.style.map("TScrollbar", background=[("active", theme["selected"])])
        self.style.configure(
            "Treeview",
            rowheight=round(32 * display_scale(self.root)),
            background=theme["surface"],
            fieldbackground=theme["surface"],
            foreground=theme["text"],
            bordercolor=theme["line"],
        )
        self.style.configure(
            "Treeview.Heading",
            relief="flat", padding=(4, 5), bordercolor=theme["line"],
            lightcolor=theme["surface_alt"], darkcolor=theme["line"],
            background=theme["surface_alt"],
            foreground=theme["muted"],
            font=("Microsoft JhengHei UI", 9, "bold"),
        )
        self.style.map(
            "Treeview",
            background=[("selected", theme["selected"])],
            foreground=[("selected", theme["text"])],
        )
        self.style.map("Treeview.Heading", background=[("active", theme["selected"])])

        for pane in [
            self.main_pane,
            self.chart_pane,
            *self.chart_rows,
            self.taiwan_tables_pane,
            self.us_main_pane,
            self.us_tables_pane,
        ]:
            pane.configure(bg=theme["line"])
        for canvas in [
            *self.index_canvases.values(),
            *self.us_chart_canvases.values(),
        ]:
            canvas.configure(bg=theme["surface"])
        self.etf_tree.tag_configure("up", foreground=theme["up"])
        self.etf_tree.tag_configure("down", foreground=theme["down"])
        for tree in (self.tw_stock_tree, self.adr_tree, self.us_stock_tree):
            tree.tag_configure("up", foreground=theme["up"])
            tree.tag_configure("down", foreground=theme["down"])
        for name, labels in self.cards.items():
            labels["accent"].configure(bg=CHART_COLORS.get(name, theme["accent"]))
        for name, labels in self.us_cards.items():
            labels["accent"].configure(
                bg=CHART_COLORS.get(name, theme["accent"])
            )
        self.draw_chart()
        self.draw_us_charts()

    def switch_market_page(self) -> None:
        self.active_page = "us" if self.active_page == "taiwan" else "taiwan"
        self.page_title.set("美股行情" if self.active_page == "us" else "台股行情")
        if self.active_page == "us":
            self.us_page.tkraise()
            self.us_scroll_canvas.yview_moveto(0)
            self.market_page_button_text.set("返回台股")
            self.subtitle_text.set("美股四大指數、ADR 與美國個股")
            self.show_us_status()
        else:
            self.taiwan_page.tkraise()
            self.taiwan_scroll_canvas.yview_moveto(0)
            self.market_page_button_text.set("切換美股")
            self.subtitle_text.set("台股四大指數、ETF 與個股即時看板")
        self.current_layout = None
        self.layout_for_width(self.root.winfo_width() or 1240, force=True)
        self.schedule_refresh(0)

    def add_taiwan_stock_symbol(self) -> None:
        code = self.tw_stock_text.get().strip().upper()
        if not re.fullmatch(r"[0-9A-Z]{4,6}", code):
            self.status_text.set("台股代號格式錯誤，請輸入例如 2330、6488")
            return
        if code not in self.tw_stock_symbols:
            self.tw_stock_symbols[code] = code
            seed_watchlist(self.tw_stock_tree, {code: code})
        self.tw_stock_text.set("")
        self.status_text.set(f"已加入 {code}，正在更新台股個股行情...")
        self.schedule_refresh(0)

    def add_us_stock_symbol(self) -> None:
        symbol = self.us_symbol_text.get().strip().upper()
        if not re.fullmatch(r"[A-Z0-9.^=-]{1,15}", symbol):
            self.status_text.set("美股代號格式錯誤，請輸入例如 PLTR、BRK-B")
            return
        if symbol not in self.us_stock_symbols:
            self.us_stock_symbols[symbol] = symbol
            seed_watchlist(self.us_stock_tree, {symbol: symbol})
        self.us_symbol_text.set("")
        self.status_text.set(f"已加入 {symbol}，正在更新行情...")
        self.schedule_refresh(0)

    def open_market_overview(self) -> None:
        if self.market_window and not self.market_window.closed:
            self.market_window.window.deiconify()
            self.market_window.window.lift()
            self.market_window.window.focus_force()
            return
        self.market_window = MarketOverviewWindow(
            parent=self.root,
            timeout=self.timeout,
            verify_ssl=self.verify_ssl,
            refresh_interval=max(60, self.interval),
            theme_getter=lambda: self.theme,
        )
        self.register_global_background(self.market_window.window)
        self.redraw_global_backgrounds()

    def open_taiwan_futures(self) -> None:
        if self.futures_window and not self.futures_window.closed:
            self.futures_window.window.deiconify()
            self.futures_window.window.lift()
            self.futures_window.window.focus_force()
            self.futures_window.refresh()
            return
        self.futures_window = TaiwanFuturesWindow(
            parent=self.root,
            timeout=self.timeout,
            retries=self.retries,
            refresh_interval=self.interval,
            history_limit=self.history_limit,
            theme_getter=lambda: self.theme,
            background_renderer=self.draw_canvas_background,
        )
        self.register_global_background(self.futures_window.window)
        self.redraw_background_charts()

    def open_ai_market(self) -> None:
        if self.ai_market_window and not self.ai_market_window.closed:
            self.ai_market_window.window.deiconify()
            self.ai_market_window.window.lift()
            self.ai_market_window.window.focus_force()
            return
        self.ai_market_window = MarketAiWindow(
            parent=self.root,
            snapshot_loader=self.collect_ai_market_snapshot,
            theme_getter=lambda: self.theme,
        )
        self.register_global_background(self.ai_market_window.window)
        self.redraw_global_backgrounds()

    @staticmethod
    def current_market_session() -> str:
        now = datetime.now()
        if now.weekday() >= 5:
            return "休市日"
        current = now.time()
        if current < clock_time(8, 30):
            return "盤前"
        if current <= clock_time(13, 35):
            return "盤中"
        return "收盤後"

    @staticmethod
    def ai_quote_row(
        name: str,
        price: float | None,
        previous_close: float | None,
        market_time: str,
    ) -> dict[str, object]:
        change_percent = None
        if price is not None and previous_close:
            change_percent = (price - previous_close) / previous_close * 100
        return {
            "name": name,
            "price": price,
            "previous_close": previous_close,
            "change_percent": change_percent,
            "market_time": market_time,
        }

    def collect_ai_market_snapshot(self) -> dict[str, object]:
        """Collect a compact public-data snapshot outside Tk's UI thread."""
        def safe_items(mapping) -> list[tuple[object, object]]:
            for _attempt in range(3):
                try:
                    return list(mapping.items())
                except RuntimeError:
                    time.sleep(0.01)
            return []

        errors: list[str] = []
        institutions: InstitutionSnapshot | None = None
        breadth: MarketBreadth | None = None
        futures_payload = None
        us_market_quotes: list[SecurityQuote] | None = None
        requested_us_symbols = {
            **dict(safe_items(self.us_stock_symbols)),
            **TAIWAN_ADR_SYMBOLS,
            **{
                symbol: name
                for name, symbol in US_INDEX_SYMBOLS.items()
            },
        }
        with ThreadPoolExecutor(max_workers=4) as executor:
            institution_future = executor.submit(
                fetch_institution_trades, self.timeout, self.verify_ssl
            )
            breadth_future = executor.submit(
                fetch_dashboard_breadth, self.timeout, self.verify_ssl
            )
            futures_future = executor.submit(
                fetch_yahoo_tw_futures,
                YAHOO_TW_FUTURE_SYMBOLS,
                self.timeout,
                self.retries,
                self.history_limit,
            )
            us_market_future = executor.submit(
                fetch_yahoo_security_quotes,
                requested_us_symbols,
                self.timeout,
                self.retries,
            )
            try:
                institutions = institution_future.result()
            except Exception as exc:
                errors.append(f"三大法人資料：{exc}")
            try:
                breadth = breadth_future.result()
            except Exception as exc:
                errors.append(f"市場漲跌家數：{exc}")
            try:
                futures_payload = futures_future.result()
            except Exception as exc:
                errors.append(f"台指近月期貨：{exc}")
            try:
                us_market_quotes = us_market_future.result()
            except Exception as exc:
                errors.append(f"美股／ADR 行情：{exc}")

        candles = {name: list(rows) for name, rows in safe_items(self.candles)}
        previous_closes = dict(self.index_previous_close)
        grains = dict(self.candle_grains)
        indices = []
        for name in INDICES.values():
            rows = candles.get(name, [])
            latest = rows[-1] if rows else None
            item = self.ai_quote_row(
                name,
                latest.close if latest else None,
                previous_closes.get(name),
                latest.label if latest else "--",
            )
            item["grain"] = grains.get(name, "--")
            indices.append(item)

        def quote_row(name: str, quote) -> dict[str, object]:
            return self.ai_quote_row(
                name,
                quote.price,
                quote.previous_close,
                quote.market_time,
            )

        stocks = [
            quote_row(f"{code} {quote.name}", quote)
            for code, quote in safe_items(self.tw_stock_rows)
            if quote.price is not None
        ]
        stocks.sort(key=lambda row: abs(float(row["change_percent"] or 0)), reverse=True)
        etfs = [
            quote_row(f"{code} {quote.name}", quote)
            for code, quote in safe_items(self.etf_rows)
            if quote.price is not None
        ]
        etfs.sort(key=lambda row: abs(float(row["change_percent"] or 0)), reverse=True)

        fresh_us_by_symbol = {
            quote.symbol: quote
            for quote in (us_market_quotes or [])
        }
        cached_us_indices = dict(safe_items(self.us_index_rows))
        cached_adrs = dict(safe_items(self.adr_rows))
        cached_us_stocks = dict(safe_items(self.us_stock_rows))
        us_indices = []
        for name, symbol in US_INDEX_SYMBOLS.items():
            quote = fresh_us_by_symbol.get(symbol) or cached_us_indices.get(symbol)
            if quote and quote.price is not None:
                us_indices.append(quote_row(name, quote))
        adrs = []
        for symbol, name in TAIWAN_ADR_SYMBOLS.items():
            quote = fresh_us_by_symbol.get(symbol) or cached_adrs.get(symbol)
            if quote and quote.price is not None:
                adrs.append(quote_row(f"{symbol} {name}", quote))
        us_stocks = []
        for symbol, name in safe_items(self.us_stock_symbols):
            quote = fresh_us_by_symbol.get(symbol) or cached_us_stocks.get(symbol)
            if quote and quote.price is not None:
                us_stocks.append(quote_row(f"{symbol} {name}", quote))
        adrs.sort(key=lambda row: abs(float(row["change_percent"] or 0)), reverse=True)
        us_stocks.sort(key=lambda row: abs(float(row["change_percent"] or 0)), reverse=True)

        futures: list[dict[str, object]] = []
        if futures_payload:
            (
                future_histories,
                future_grains,
                future_previous_closes,
                _future_refreshed_times,
                future_errors,
            ) = futures_payload
            for name in TAIWAN_FUTURE_CHART_NAMES:
                rows = future_histories.get(name, [])
                latest = rows[-1] if rows else None
                if latest:
                    item = self.ai_quote_row(
                        name,
                        latest.close,
                        future_previous_closes.get(name),
                        latest.label,
                    )
                    item["grain"] = future_grains.get(name, "Yahoo 5 分 K")
                    futures.append(item)
            available_future_names = {
                str(item.get("name")) for item in futures
            }
            for name, contract in TAIFEX_FRONT_MONTHS.items():
                if name in available_future_names:
                    continue
                try:
                    rows, grain = fetch_taifex_front_month_candles(
                        contract,
                        self.timeout,
                        self.retries,
                        self.verify_ssl,
                        self.history_limit,
                    )
                except Exception as exc:
                    errors.append(f"台指近月期貨：{name} 備援失敗：{exc}")
                    continue
                latest = rows[-1] if rows else None
                if not latest:
                    continue
                previous_close = rows[-2].close if len(rows) >= 2 else None
                item = self.ai_quote_row(
                    name,
                    latest.close,
                    previous_close,
                    latest.label,
                )
                item["grain"] = f"TAIFEX {grain}（Yahoo 暫無成交備援）"
                futures.append(item)
                available_future_names.add(name)
            for error in future_errors:
                error_name = error.split("：", 1)[0]
                if error_name not in available_future_names:
                    errors.append(f"台指近月期貨：{error}")
        if not futures_payload:
            with ThreadPoolExecutor(max_workers=4) as executor:
                fallback_jobs = {
                    name: executor.submit(
                        fetch_taifex_front_month_candles,
                        contract,
                        self.timeout,
                        self.retries,
                        self.verify_ssl,
                        self.history_limit,
                    )
                    for name, contract in TAIFEX_FRONT_MONTHS.items()
                }
                for name, future in fallback_jobs.items():
                    try:
                        rows, grain = future.result()
                    except Exception as exc:
                        errors.append(
                            f"台指近月期貨：{name} TAIFEX 備援失敗：{exc}"
                        )
                        continue
                    latest = rows[-1] if rows else None
                    if not latest:
                        continue
                    previous_close = rows[-2].close if len(rows) >= 2 else None
                    item = self.ai_quote_row(
                        name,
                        latest.close,
                        previous_close,
                        latest.label,
                    )
                    item["grain"] = f"TAIFEX {grain}（Yahoo 連線備援）"
                    futures.append(item)
        futures_window = self.futures_window
        if not futures and futures_window and not futures_window.closed:
            future_candles = {
                name: list(rows)
                for name, rows in safe_items(futures_window.candles)
            }
            for name in TAIWAN_FUTURE_CHART_NAMES:
                rows = future_candles.get(name, [])
                latest = rows[-1] if rows else None
                if latest:
                    futures.append(
                        self.ai_quote_row(
                            name,
                            latest.close,
                            futures_window.previous_close.get(name),
                            latest.label,
                        )
                    )

        institution_rows = []
        if institutions:
            institution_rows = [
                {
                    "name": row.name,
                    "buy": row.buy_amount / 100_000_000,
                    "sell": row.sell_amount / 100_000_000,
                    "net": row.net_amount / 100_000_000,
                    "date": institutions.market_date or "--",
                }
                for row in institutions.rows
            ]
        breadth_row = None
        if breadth:
            up, flat, down = breadth.totals
            breadth_row = {
                "up": up,
                "flat": flat,
                "down": down,
                "limit_up": breadth.limit_totals[0],
                "limit_down": breadth.limit_totals[1],
                "twse_up": breadth.twse_up,
                "twse_limit_up": breadth.twse_limit_up,
                "twse_flat": breadth.twse_flat,
                "twse_down": breadth.twse_down,
                "twse_limit_down": breadth.twse_limit_down,
                "tpex_up": breadth.tpex_up,
                "tpex_limit_up": breadth.tpex_limit_up,
                "tpex_flat": breadth.tpex_flat,
                "tpex_down": breadth.tpex_down,
                "tpex_limit_down": breadth.tpex_limit_down,
                "twse_date": breadth.twse_date or "--",
                "tpex_date": breadth.tpex_date or "--",
                "dates_match": breadth.dates_match,
            }
        return {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "session": self.current_market_session(),
            "active_page": "美股" if self.active_page == "us" else "台股",
            "quote_source": self.last_quote_source,
            "quote_status": self.last_quote_status,
            "indices": indices,
            "breadth": breadth_row,
            "institutions": institution_rows,
            "stocks": stocks[:12],
            "etfs": etfs[:10],
            "futures": futures,
            "us_indices": us_indices,
            "adrs": adrs[:10],
            "us_stocks": us_stocks[:12],
            "errors": errors,
        }

    def close(self) -> None:
        self.closed = True
        self.size_stop.set()
        if self.resize_chart_job is not None:
            self.root.after_cancel(self.resize_chart_job)
        self.stop_background_playback()
        if self.background_redraw_job:
            try:
                self.root.after_cancel(self.background_redraw_job)
            except tk.TclError:
                pass
        if self.refresh_job:
            try:
                self.root.after_cancel(self.refresh_job)
            except tk.TclError:
                pass
        self.root.destroy()

    def schedule_refresh(self, delay_ms: int | None = None) -> None:
        if self.closed:
            return
        if self.refresh_job:
            try:
                self.root.after_cancel(self.refresh_job)
            except tk.TclError:
                pass
        delay = self.interval * 1000 if delay_ms is None else max(0, delay_ms)
        self.refresh_job = self.root.after(delay, self.run_scheduled_refresh)

    def run_scheduled_refresh(self) -> None:
        self.refresh_job = None
        self.refresh()

    def refresh_all(self) -> None:
        """Refresh the active dashboard and an open futures window together."""
        self.refresh()
        if self.futures_window and not self.futures_window.closed:
            self.futures_window.refresh()

    def refresh(self) -> None:
        if self.loading or self.closed:
            return
        if self.refresh_job:
            try:
                self.root.after_cancel(self.refresh_job)
            except tk.TclError:
                pass
            self.refresh_job = None
        visible = {self.active_page}
        visible.update(m for m,p in self.vix_panels.items() if p.window and p.window.winfo_exists())
        for market in visible:
            if time.monotonic() >= self.vix_history_due[market]:
                self.vix_history_due[market] = float("inf")
                threading.Thread(target=self.fetch_vix_history_worker,
                                 args=(market, self.vix_panels[market].today()), daemon=True).start()
        if "taiwan" in visible and time.monotonic() >= self.tw_vix_next:
            self.tw_vix_next = float("inf")
            threading.Thread(target=self.fetch_tw_vix_worker, daemon=True).start()
        if "us" in visible and time.monotonic() >= self.vix_next_fetch:
            self.vix_next_fetch = float("inf")
            threading.Thread(target=self.fetch_vix_worker, daemon=True).start()
        if self.active_page == "us":
            self.refresh_us_sections()
            self.schedule_refresh(self.interval * 1000)
            return
        jobs = {
            "指數": (fetch_market_data, (self.timeout, self.verify_ssl, self.retries, self.source, False)),
            "個股": (fetch_taiwan_security_quotes, (dict(self.tw_stock_symbols), self.timeout, self.retries)),
        }
        if self.include_etfs:
            jobs["ETF"] = (fetch_all_etf_quotes, (self.timeout, self.retries, self.verify_ssl))
        mode = chart_mode_for_market_time(self.tw_api_time)
        key = (datetime.now().date(), mode)
        if self.tw_history_key != key or time.monotonic() - self.tw_history_updated >= 300:
            jobs["K 線"] = (self.fetch_tw_histories, (key,))
        for section, (fn, args) in jobs.items():
            if section not in self.tw_pending:
                self.tw_pending.add(section)
                threading.Thread(target=self.run_section, args=(section, fn, args), daemon=True).start()
        self.schedule_refresh(self.interval * 1000)

    def run_section(self, section, fn, args, kind="tw_section"):
        try:
            payload = fn(*args)
            self.result_queue.put((kind, (section, payload, None)))
        except Exception as exc:
            self.result_queue.put((kind, (section, None, str(exc))))

    def fetch_tw_histories(self, key):
        intraday = key[1] == "intraday"
        if not intraday:
            def daily(symbol):
                if symbol != "^TWOII":
                    return fetch_yahoo_candles(symbol, self.timeout, self.retries, self.history_limit, False)[0]
                rows = fetch_json("https://www.tpex.org.tw/openapi/v1/tpex_index", self.timeout, self.verify_ssl)
                candles = []
                for row in rows:
                    day = datetime.strptime(row["Date"], "%Y%m%d")
                    candles.append(MarketCandle(int(day.timestamp()), day.strftime("%Y-%m-%d"),
                                   *(float(row[k].replace(",", "")) for k in ("Open", "High", "Low", "Close"))))
                return sorted(candles, key=lambda c: c.timestamp)[-self.history_limit:]
            histories = {}
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = {pool.submit(daily, symbol): name for symbol, name in YAHOO_INDICES.items()}
                for future in as_completed(futures):
                    try:
                        histories[futures[future]] = future.result()
                    except (RuntimeError, OSError, ValueError, KeyError, HTTPException):
                        histories[futures[future]] = []
            return key, histories
        items = fetch_yahoo_tw_chart_items(list(YAHOO_INDICES), self.timeout, self.retries,
                                           "5m", "1d")
        histories = {name: parse_yahoo_candles(items.get(symbol, {}).get("chart") or {},
                                                self.history_limit, intraday)
                     for symbol, name in YAHOO_INDICES.items()}
        return key, histories

    def apply_tw_section(self, section, data, error):
        self.tw_pending.discard(section)
        partial = False
        if error is None and section == "指數":
            quotes, stamp, source, _ = data
            good = [q for q in quotes if q.price is not None]
            partial = len(good) < len(INDICES)
            if good:
                self.tw_api_time = stamp
                self.update_market(good, stamp, source)
        elif error is None and section == "個股":
            good = {k:v for k,v in data.items() if v.price is not None}
            partial = len(good) < len(self.tw_stock_symbols)
            if good:
                self.update_taiwan_stocks({**self.tw_stock_rows, **good})
        elif error is None and section == "ETF":
            self.size_cache.set_catalog({r.code: r.name for r in data})
            universe = {r.code for r in data}
            rows = {c: r for c, r in self.etf_rows.items() if c in universe and r.source != "規模快取"}
            seen = set()
            for row in data:
                old = rows.get(row.code)
                if row.price is None or (old and old.source == "TWSE MIS" and row.source == "TWSE OpenAPI"
                                         and roc_date_to_iso(row.market_time) <= old.market_time[:8]):
                    partial = True
                    if old:
                        rows[row.code] = replace(old, market_value=row.market_value
                                                 if row.market_value is not None else old.market_value)
                        continue
                if row.market_value is None:
                    partial = True
                    if old:
                        row = replace(row, market_value=old.market_value)
                rows[row.code] = row
                seen.add(row.code)
            partial |= not seen or bool(rows.keys() - seen)
            if rows:
                self.update_etfs(sorted(rows.values(), key=etf_size_order))
                self.start_size_backfill()
        elif error is None and section == "K 線":
            key, histories = data
            partial = not all(histories.values())
            for name, candles in histories.items():
                if candles:
                    self.candles[name] = candles
                    self.candle_grains[name] = "5 分 K" if key[1] == "intraday" else "日 K"
            if not partial:
                self.tw_history_key = key
                self.tw_history_updated = time.monotonic()
            self.chart_mode = key[1]
            self.draw_chart()
        if error or partial:
            self.tw_errors[section] = error or "部分資料缺漏"
        else:
            self.tw_errors.pop(section, None)
        if self.active_page == "taiwan":
            suffix = "｜未更新：" + "、".join(self.tw_errors) if self.tw_errors else ""
            self.status_text.set(f"指數行情時間：{self.tw_api_time or '--'}{suffix}")

    def fetch_vix_history_worker(self, market, today):
        def read(url):
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=self.timeout, context=make_context(self.verify_ssl)) as response:
                return response.read()
        try:
            rows = daily_history(market, today, read)
        except (ValueError, KeyError, OSError, HTTPException, csv.Error):
            rows = []
        self.result_queue.put(("vix_history", (market, rows)))

    def fetch_tw_vix_worker(self) -> None:
        points = []
        try:
            result = fetch_taiwan_vix(self.timeout, self.verify_ssl, points)
        except (ValueError, OSError, HTTPException):
            result = ""
        self.result_queue.put(("tw_vix", (result, points)))

    def fetch_vix_worker(self) -> None:
        points = []
        try:
            url = "https://query1.finance.yahoo.com/v8/finance/chart/%5EVIX?interval=1m&range=1d"
            data = fetch_json(url, self.timeout, self.verify_ssl)
            chart = data["chart"]["result"][0]
            now = datetime.now(timezone.utc)
            meta = chart["meta"]
            result = vix_intraday(meta, now)
            tz = us_eastern_timezone(now)
            if meta["symbol"] == "^VIX":
                series = (chart.get("indicators", {}).get("quote") or [{}])[0]
                for stamp, value in zip(chart.get("timestamp") or [], series.get("close") or []):
                    if isinstance(value, (int, float)) and stamp <= now.timestamp():
                        points.append((datetime.fromtimestamp(stamp,tz), value))
            if result:
                points.append((datetime.fromtimestamp(meta["regularMarketTime"],tz), float(meta["regularMarketPrice"])))
        except (OSError, ValueError, KeyError, TypeError, IndexError, HTTPException):
            result = ""
        if not result:
            try:
                if time.monotonic() >= self.vix_close_expiry:
                    self.vix_last_close = "Cboe｜" + fetch_vix_close(self.timeout, self.verify_ssl)
                    self.vix_close_expiry = time.monotonic() + 300
                result = self.vix_last_close
            except (OSError, ValueError, csv.Error, EOFError, HTTPException):
                result = (self.vix_last_close or "暫無資料") + "（更新失敗）"
        self.result_queue.put(("vix_close", (result, points)))

    def refresh_us_sections(self):
        groups = {"指數": {symbol: name for name, symbol in US_INDEX_SYMBOLS.items()},
                  "ADR": TAIWAN_ADR_SYMBOLS, "美國個股": self.us_stock_symbols}
        jobs = {group: (fetch_yahoo_security_quotes, (dict(symbols), self.timeout, self.retries))
                for group, symbols in groups.items()}
        mode = chart_mode_for_us_quotes(list(self.us_index_rows.values()))
        for name, symbol in US_INDEX_SYMBOLS.items():
            old_mode, loaded = self.us_history_loaded.get(name, (None, 0))
            if old_mode != mode or time.monotonic() - loaded >= 300:
                jobs[name] = (self.fetch_us_history, (symbol, mode))
        for section, (fn, args) in jobs.items():
            if section not in self.us_pending:
                self.us_pending.add(section)
                threading.Thread(target=self.run_section,
                                 args=(section, fn, args, "us_section"), daemon=True).start()
        self.show_us_status()

    def fetch_us_history(self, symbol, mode):
        candles, grain = fetch_yahoo_candles(symbol, self.timeout, self.retries,
                                             self.history_limit, mode == "intraday")
        if not candles:
            raise ValueError("K 線暫無資料")
        return candles, grain, mode

    def show_us_status(self):
        if self.active_page != "us":
            return
        newest = max(self.us_index_rows.values(), key=lambda q: q.market_timestamp, default=None)
        self.last_quote_status = f"美股指數行情時間：{newest.market_time if newest else '--'}"
        self.last_quote_source = "Yahoo 股市批次報價／Yahoo Finance K 線"
        errors = "、".join(k + (" K 線" if k in US_INDEX_SYMBOLS else "") for k in self.us_errors)
        self.status_text.set(self.last_quote_status + ("｜未更新：" + errors if errors else ""))
        self.source_text.set(f"來源：{self.last_quote_source}｜更新頻率：{self.interval} 秒")

    def apply_us_section(self, section, payload, error):
        self.us_pending.discard(section)
        if not error:
            if section in US_INDEX_SYMBOLS:
                candles, grain, mode = payload
                self.us_candles[section] = candles[-self.history_limit:]
                self.us_candle_grains[section] = grain
                self.us_history_loaded[section] = mode, time.monotonic()
                self.us_chart_mode = mode
                latest = self.us_index_rows.get(US_INDEX_SYMBOLS[section])
                if latest and latest.market_timestamp >= candles[-1].timestamp:
                    self.update_us_live_candle(section, latest)
                self.draw_us_charts()
            else:
                cache, expected = {
                    "指數": (self.us_index_rows, US_INDEX_SYMBOLS.values()),
                    "ADR": (self.adr_rows, TAIWAN_ADR_SYMBOLS),
                    "美國個股": (self.us_stock_rows, self.us_stock_symbols),
                }[section]
                updated = []
                for q in payload:
                    old = cache.get(q.symbol)
                    if (q.symbol not in expected or q.price is None or not math.isfinite(q.price)
                            or not q.market_timestamp or (old and q.market_timestamp < old.market_timestamp)):
                        continue
                    cache[q.symbol] = q
                    updated.append(q)
                if set(expected) - {q.symbol for q in updated}:
                    error = "行情缺漏或過期"
                if section == "指數":
                    self.update_us_cards(updated)
                elif updated:
                    tree = self.adr_tree if section == "ADR" else self.us_stock_tree
                    self.update_security_tree(tree, [cache[s] for s in expected if s in cache])
        if error:
            self.us_errors[section] = error
        else:
            self.us_errors.pop(section, None)
        self.show_us_status()

    def process_results(self) -> None:
        deadline = time.monotonic() + 0.012
        try:
            while time.monotonic() < deadline:
                kind, payload = self.result_queue.get_nowait()
                if kind == "etf_sizes":
                    self.size_worker_active = False
                    results, limited = payload
                    if limited:
                        self.size_backoff_until = time.monotonic() + 1800
                    for code, entry in results:
                        self.size_before_batch.setdefault(code, self.size_cache.items.get(code))
                        self.size_cache.put(code, entry)
                    try:
                        self.size_cache.save()
                    except OSError:
                        pass  # Final table refresh retries and reports a write error.
                    if self.size_queue and not limited:
                        self.start_size_backfill()
                    else:
                        self.size_queue.clear()
                    if not self.size_worker_active and self.size_before_batch:
                        self.size_before_batch.clear()
                        self.update_etfs(list(self.etf_rows.values()))
                    continue
                if kind == "us_section":
                    self.apply_us_section(*payload)
                    continue
                if kind == "tw_section":
                    self.apply_tw_section(*payload)
                    continue
                if kind == "vix_history":
                    market, rows = payload
                    panel = self.vix_panels[market]
                    if rows:
                        panel.history = sorted(dict([*panel.history, *rows]).items())[-61:]
                    self.vix_history_due[market] = time.monotonic() + (1800 if len(rows) >= 60 else 120)
                    panel.redraw()
                    continue
                if kind in ("tw_vix", "vix_close"):
                    payload, points = payload
                    match = re.search(r"([\d.]+) 點｜收盤(?:資料)? (\d{4}-\d\d-\d\d)", payload)
                    close = (datetime.fromisoformat(match[2]).date(), float(match[1])) if match else None
                    if kind == "tw_vix" and close:
                        panel = self.vix_panels["taiwan"]
                        if panel.day and close[0] < panel.day:
                            payload, close = "", None
                    self.vix_panels["taiwan" if kind == "tw_vix" else "us"].update(points, close)
                if kind == "tw_vix":
                    self.tw_vix_next = time.monotonic() + (15 if "盤中" in payload else 60)
                    self.tw_vix_last = payload or self.tw_vix_last
                    note = "" if payload else "（更新失敗）"
                    self.tw_vix_text.set(f"臺指 VIX｜期交所｜{self.tw_vix_last or '暫無資料'}{note}")
                    continue
                if kind == "vix_close":
                    self.vix_next_fetch = time.monotonic() + 15
                    self.vix_text.set(f"VIX 波動率指數｜{payload}")
                    continue
        except queue.Empty:
            pass

        if not self.closed:
            self.root.after(50 if self.result_queue.empty() else 1, self.process_results)

    def update_market(
        self,
        quotes: list[IndexQuote],
        api_time: str,
        data_source: str,
    ) -> None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.last_quote_status = f"本機時間：{now}｜行情時間：{api_time or '--'}"
        self.last_quote_source = data_source
        if self.active_page == "taiwan":
            self.source_text.set(f"來源：{data_source}｜更新頻率：{self.interval} 秒")

        market_date = api_time[:8] if len(api_time) >= 8 and api_time[:8].isdigit() else ""
        for quote in quotes:
            self.index_previous_close[quote.name] = quote.previous_close
            if quote.price is not None:
                self.update_live_candle(quote, market_date)

            labels = self.cards.get(quote.name)
            if not labels:
                continue
            labels["value"].configure(text=fmt_number(quote.price))
            change_style = movement_tag(quote.change).title() + ".TLabel"
            labels["change"].configure(
                text=f"{fmt_signed(quote.change)} / {fmt_signed(quote.change_percent)}%",
                style=change_style,
            )
            labels["time"].configure(text=f"時間 {quote.market_time}")

        self.draw_chart()

    def update_us_cards(self, index_quotes):

        for quote in index_quotes:
            self.us_previous_close[quote.name] = quote.previous_close
            if self.us_history_loaded.get(quote.name):
                candles = self.us_candles[quote.name]
                if candles and quote.market_timestamp >= candles[-1].timestamp:
                    self.update_us_live_candle(quote.name, quote)
            labels = self.us_cards.get(quote.name)
            if not labels:
                continue
            labels["value"].configure(text=fmt_number(quote.price))
            labels["change"].configure(
                text=(
                    f"{fmt_signed(quote.change)} / "
                    f"{fmt_signed(quote.change_percent)}%"
                ),
                style=movement_tag(quote.change).title() + ".TLabel",
            )
            labels["time"].configure(text=f"時間 {quote.market_time}")

        self.draw_us_charts()

    def update_security_tree(
        self,
        tree: ttk.Treeview,
        quotes: list[SecurityQuote],
    ) -> None:
        for quote in quotes:
            update_quote_row(
                tree, quote.symbol,
                values=(
                    quote.symbol,
                    quote.name,
                    fmt_number(quote.price),
                    fmt_signed(quote.change),
                    format_percent_with_limit(quote.change_percent, quote.limit_status),
                    fmt_number(quote.volume, 0),
                    quote.market_time,
                ),
                tag=movement_tag(quote.change),
            )

    def update_us_live_candle(
        self,
        name: str,
        quote: SecurityQuote,
    ) -> None:
        if quote.price is None:
            return
        candles = self.us_candles[name]
        grain = self.us_candle_grains.get(name, "即時 K")
        moment = (
            datetime.fromtimestamp(quote.market_timestamp)
            if quote.market_timestamp
            else datetime.now()
        )
        if grain.startswith("日 K"):
            label = moment.strftime("%Y-%m-%d")
            open_value = quote.open_price or (
                candles[-1].close if candles else quote.price
            )
            live = MarketCandle(
                int(moment.timestamp()),
                label,
                open_value,
                max(quote.high or quote.price, open_value, quote.price),
                min(quote.low or quote.price, open_value, quote.price),
                quote.price,
            )
            if candles and candles[-1].label == label:
                candles[-1] = live
            else:
                candles.append(live)
        else:
            interval_match = re.search(r"(\d+)\s*分", grain)
            interval_minutes = int(interval_match.group(1)) if interval_match else 5
            minute = moment.minute - moment.minute % interval_minutes
            bucket = moment.replace(minute=minute, second=0, microsecond=0)
            label = bucket.strftime("%m/%d %H:%M")
            if candles and candles[-1].label == label:
                current = candles[-1]
                candles[-1] = MarketCandle(
                    current.timestamp,
                    current.label,
                    current.open,
                    max(current.high, quote.price),
                    min(current.low, quote.price),
                    quote.price,
                )
            else:
                open_value = (
                    candles[-1].close
                    if candles
                    else quote.open_price or quote.price
                )
                candles.append(
                    MarketCandle(
                        int(bucket.timestamp()),
                        label,
                        open_value,
                        max(open_value, quote.price),
                        min(open_value, quote.price),
                        quote.price,
                    )
                )
            self.us_candle_grains.setdefault(name, f"{interval_minutes} 分 K")
        del candles[:-self.history_limit]

    def update_live_candle(self, quote: IndexQuote, market_date: str) -> None:
        if quote.price is None:
            return
        try:
            moment = datetime.strptime(f"{market_date} {quote.market_time}", "%Y%m%d %H:%M:%S")
        except ValueError:
            return
        candles = self.candles[quote.name]
        grain = self.candle_grains.get(quote.name, "即時 K")
        if grain.startswith("日 K"):
            label = (
                f"{market_date[:4]}-{market_date[4:6]}-{market_date[6:8]}"
                if len(market_date) == 8
                else datetime.now().strftime("%Y-%m-%d")
            )
            open_value = quote.open_price or (candles[-1].close if candles else quote.price)
            high_value = quote.high or max(open_value, quote.price)
            low_value = quote.low or min(open_value, quote.price)
            live = MarketCandle(
                int(moment.timestamp()),
                label,
                open_value,
                max(high_value, open_value, quote.price),
                min(low_value, open_value, quote.price),
                quote.price,
            )
            if candles and candles[-1].label == label:
                candles[-1] = live
            else:
                candles.append(live)
        else:
            now = moment
            interval_match = re.search(r"(\d+)\s*分", grain)
            interval_minutes = int(interval_match.group(1)) if interval_match else 5
            minute = now.minute - now.minute % interval_minutes
            label = now.replace(minute=minute, second=0).strftime("%m/%d %H:%M")
            if candles and candles[-1].label == label:
                current = candles[-1]
                candles[-1] = MarketCandle(
                    current.timestamp,
                    current.label,
                    current.open,
                    max(current.high, quote.price),
                    min(current.low, quote.price),
                    quote.price,
                )
            else:
                open_value = candles[-1].close if candles else quote.open_price or quote.price
                candles.append(
                    MarketCandle(
                        int(now.timestamp()),
                        label,
                        open_value,
                        max(open_value, quote.price),
                        min(open_value, quote.price),
                        quote.price,
                    )
                )
            self.candle_grains.setdefault(quote.name, f"{interval_minutes} 分 K")
        del candles[:-self.history_limit]

    def update_taiwan_stocks(
        self,
        stocks: dict[str, SecurityQuote],
    ) -> None:
        trim_quote_rows(self.tw_stock_tree, self.tw_stock_symbols)
        self.tw_stock_rows = dict(stocks)
        for code in self.tw_stock_symbols:
            quote = stocks.get(code)
            if not quote:
                continue
            if self.tw_stock_symbols[code] == code and quote.name != code:
                self.tw_stock_symbols[code] = quote.name
            source = (
                quote.source
                if quote.price is not None
                else "Yahoo 股市（暫無資料）"
            )
            update_quote_row(
                self.tw_stock_tree, code,
                values=(
                    code,
                    quote.name,
                    fmt_number(quote.price),
                    fmt_signed(quote.change),
                    format_percent_with_limit(quote.change_percent, quote.limit_status),
                    fmt_number(quote.volume, 0),
                    quote.market_time,
                    source,
                ),
                tag=movement_tag(quote.change),
            )

    def open_selected_taiwan_stock(self, _event: tk.Event) -> None:
        selection = self.tw_stock_tree.selection()
        if not selection:
            return
        code = selection[0]
        quote = self.tw_stock_rows.get(code)
        if not quote:
            return
        TaiwanStockDetailWindow(
            parent=self.root,
            code=code,
            initial=quote,
            interval=self.interval,
            timeout=self.timeout,
            retries=self.retries,
            theme_getter=lambda: self.theme,
        )

    def cached_size_row(self, row):
        entry = self.size_before_batch.get(row.code, self.size_cache.items.get(row.code))
        return replace(row, market_value=entry.value, size_date=entry.day) if entry else row

    def start_size_backfill(self):
        if self.closed or self.size_worker_active or time.monotonic() < self.size_backoff_until:
            return
        today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        now = time.monotonic()
        if not self.size_queue:
            candidates = []
            for code in self.etf_rows:
                entry = self.size_cache.items.get(code)
                if (not entry or not entry.day or entry.checked != today) and self.size_retry.get(code, 0) <= now:
                    candidates.append((entry is not None, code))
            self.size_queue = [c for _, c in sorted(candidates)]
        codes = self.size_queue[:4]
        del self.size_queue[:4]
        if not codes:
            return
        self.size_worker_active = True
        self.size_retry.update({c: now + 1800 for c in codes})

        def worker():
            results = []
            limited = False
            try:
                for code in codes:
                    if self.size_stop.wait(0.35):
                        break
                    try:
                        req = urllib.request.Request(f"https://tw.stock.yahoo.com/quote/{code}.TW/profile",
                                                     headers={"User-Agent": "Mozilla/5.0"})
                        with urllib.request.urlopen(req, timeout=self.timeout, context=make_context(self.verify_ssl)) as r:
                            entry = profile_size(code, r.read().decode("utf-8"), today)
                        results.append((code, entry))
                    except urllib.error.HTTPError as exc:
                        if exc.code == 429:
                            limited = True
                            break
                    except (OSError, HTTPException, KeyError, ValueError, TypeError, AttributeError):
                        continue
            finally:
                self.result_queue.put(("etf_sizes", (results, limited)))
        threading.Thread(target=worker, daemon=True).start()

    def update_etfs(self, etfs: list[EtfMarketRow] | None) -> None:
        today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        for row in etfs or []:
            if row.market_value is not None and not row.size_date:
                self.size_cache.put(row.code, Size(row.market_value, "", today, row.name))
        etfs = sorted((self.cached_size_row(r) for r in etfs or []), key=etf_size_order)
        try:
            self.size_cache.save()
            note = ""
        except OSError:
            note = "｜快取未寫入"
        known = sum(row.market_value is not None for row in etfs or [])
        self.etf_heading.set(f"台灣上市 ETF｜依規模遞減（{known}/{len(etfs)} 檔有資料）{note}"
                             if known else "台灣上市 ETF｜暫無資產規模，依代號排列")
        previous = self.etf_rows.copy()
        order = tuple(row.code for row in etfs)
        trim_quote_rows(self.etf_tree, order)
        for etf in etfs:
            if previous.get(etf.code) != etf:
                self.paint_etf_row(etf)
        if self.etf_tree.get_children() != order:
            for position, etf in enumerate(etfs):
                self.etf_tree.move(etf.code, "", position)
        self.etf_rows = {row.code: row for row in etfs}

    def paint_etf_row(self, etf):
        self.etf_rows[etf.code] = etf
        update_quote_row(
                self.etf_tree, etf.code,
                values=(
                    etf.code,
                    etf.name,
                    fmt_number(etf.market_value),
                    fmt_number(etf.price),
                    fmt_signed(etf.change),
                    format_percent_with_limit(etf.change_percent, etf.limit_status),
                    fmt_number(etf.volume, 0),
                    etf.source,
                ),
                tag=movement_tag(etf.change),
            )

    def open_selected_etf(self, _event: tk.Event) -> None:
        selection = self.etf_tree.selection()
        if not selection:
            return
        code = selection[0]
        row = self.etf_rows.get(code)
        if not row:
            return
        EtfDetailWindow(
            parent=self.root,
            initial=row,
            interval=self.interval,
            timeout=self.timeout,
            retries=self.retries,
            verify_ssl=self.verify_ssl,
            theme_getter=lambda: self.theme,
        )

    def draw_chart(self) -> None:
        for name in INDICES.values():
            self.draw_one_index_chart(name)

    def draw_one_index_chart(self, name: str) -> None:
        canvas = self.index_canvases.get(name)
        if not canvas:
            return
        canvas.delete("all")
        width = max(canvas.winfo_width(), 220)
        height = max(canvas.winfo_height(), 160)
        has_background = self.draw_canvas_background(canvas, width, height)
        self.draw_index_panel(canvas, name, 0, 0, width, height, has_background)

    def draw_index_panel(
        self,
        canvas: tk.Canvas,
        name: str,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        has_background: bool = False,
    ) -> None:
        theme = self.theme
        margin = 4
        x0 += margin
        y0 += margin
        x1 -= margin
        y1 -= margin
        all_candles = self.candles.get(name, [])
        previous_close = self.index_previous_close.get(name)
        latest_value = all_candles[-1].close if all_candles else None
        color = trend_color(theme, latest_value, previous_close)
        canvas.create_rectangle(
            x0,
            y0,
            x1,
            y1,
            fill="" if has_background else theme["surface_alt"],
            outline=theme["line"],
        )
        canvas.create_text(
            x0 + 12,
            y0 + 18,
            text=name,
            fill=theme["text"],
            anchor="w",
            font=("Microsoft JhengHei UI", 10, "bold"),
        )
        canvas.create_text(
            x0 + 12,
            y0 + 36,
            text=(
                f"{pct_text(latest_value, previous_close)}  "
                f"{self.candle_grains.get(name, 'K 線')}"
            ),
            fill=color,
            anchor="w",
            font=("Segoe UI", 9, "bold"),
        )

        latest = fmt_number(latest_value) if latest_value is not None else "--"
        canvas.create_text(
            x1 - 12,
            y0 + 18,
            text=latest,
            fill=color,
            anchor="e",
            font=("Segoe UI", 12, "bold"),
        )
        canvas.create_text(
            x1 - 100,
            y0 + 36,
            text="MA5",
            fill=theme["ma5"],
            anchor="e",
            font=("Segoe UI", 8, "bold"),
        )
        canvas.create_text(
            x1 - 58,
            y0 + 36,
            text="MA10",
            fill=theme["ma10"],
            anchor="e",
            font=("Segoe UI", 8, "bold"),
        )
        canvas.create_text(
            x1 - 12,
            y0 + 36,
            text="MA20",
            fill=theme["ma20"],
            anchor="e",
            font=("Segoe UI", 8, "bold"),
        )

        plot_left = x0 + 10
        plot_right = x1 - 72
        plot_top = y0 + 54
        plot_bottom = y1 - 28
        plot_w = max(1, plot_right - plot_left)
        max_visible = max(12, min(self.history_limit, int(plot_w / 7)))
        candles = all_candles[-max_visible:]
        draw_candlestick_plot(
            canvas,
            theme,
            candles,
            previous_close,
            plot_left,
            plot_top,
            plot_right,
            plot_bottom,
        )

    def draw_us_charts(self) -> None:
        for name in US_CHART_NAMES:
            self.draw_one_us_chart(name)

    def draw_one_us_chart(self, name: str) -> None:
        canvas = self.us_chart_canvases.get(name)
        if not canvas:
            return
        canvas.delete("all")
        width = max(canvas.winfo_width(), 280)
        height = max(canvas.winfo_height(), 125)
        theme = self.theme
        has_background = self.draw_canvas_background(canvas, width, height, theme)
        x0, y0, x1, y1 = 4, 4, width - 4, height - 4
        all_candles = self.us_candles.get(name, [])
        previous_close = self.us_previous_close.get(name)
        latest_value = all_candles[-1].close if all_candles else None
        color = trend_color(theme, latest_value, previous_close)

        canvas.create_rectangle(
            x0,
            y0,
            x1,
            y1,
            fill="" if has_background else theme["surface_alt"],
            outline=theme["line"],
        )
        canvas.create_text(
            x0 + 10,
            y0 + 16,
            text=name,
            fill=theme["text"],
            anchor="w",
            font=("Microsoft JhengHei UI", 9, "bold"),
        )
        canvas.create_text(
            x0 + 10,
            y0 + 33,
            text=(
                f"{pct_text(latest_value, previous_close)}  "
                f"{self.us_candle_grains.get(name, 'K 線')}"
            ),
            fill=color,
            anchor="w",
            font=("Segoe UI", 8, "bold"),
        )
        canvas.create_text(
            x1 - 10,
            y0 + 16,
            text=fmt_number(latest_value),
            fill=color,
            anchor="e",
            font=("Segoe UI", 11, "bold"),
        )
        for x, period in (
            (x1 - 92, 5),
            (x1 - 52, 10),
            (x1 - 10, 20),
        ):
            canvas.create_text(
                x,
                y0 + 33,
                text=f"MA{period}",
                fill=theme[f"ma{period}"],
                anchor="e",
                font=("Segoe UI", 7, "bold"),
            )

        plot_left = x0 + 8
        plot_right = x1 - 68
        plot_top = y0 + 48
        plot_bottom = y1 - 24
        plot_width = max(1, plot_right - plot_left)
        max_visible = max(12, min(self.history_limit, int(plot_width / 7)))
        draw_candlestick_plot(
            canvas,
            theme,
            all_candles[-max_visible:],
            previous_close,
            plot_left,
            plot_top,
            plot_right,
            plot_bottom,
        )


class TaiwanFuturesWindow:
    """Yahoo-powered live view for four Taiwan near-month index futures."""

    def __init__(
        self,
        parent: tk.Tk,
        timeout: int,
        retries: int,
        refresh_interval: int,
        history_limit: int,
        theme_getter,
        background_renderer=None,
    ) -> None:
        self.timeout = timeout
        self.retries = retries
        self.refresh_interval = refresh_interval
        self.history_limit = history_limit
        self.theme_getter = theme_getter
        self.background_renderer = background_renderer
        self.candles: dict[str, list[MarketCandle]] = defaultdict(list)
        self.grains: dict[str, str] = {}
        self.previous_close: dict[str, float | None] = {}
        self.queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.loading = False
        self.closed = False
        self.refresh_job: str | None = None

        self.window = tk.Toplevel(parent)
        self.window.title("台指近月期貨｜四大指數")
        fit_window(self.window, (1040, 720), (640, 480))
        self.window.protocol("WM_DELETE_WINDOW", self.close)

        self.status_text = tk.StringVar(value="正在載入 Yahoo 台灣期貨行情...")
        self.build_ui()
        self.apply_theme()
        self.refresh()
        self.window.after(200, self.process_results)

    def build_ui(self) -> None:
        self.frame = ttk.Frame(self.window, style="TFrame", padding=16)
        self.frame.pack(fill="both", expand=True)

        header = ttk.Frame(self.frame, style="Header.TFrame", padding=(18, 14))
        header.pack(fill="x", pady=(0, 10))
        ttk.Label(
            header,
            text="台指近月期貨｜四大指數",
            style="Header.TLabel",
            font=("Microsoft JhengHei UI", 20, "bold"),
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            header,
            text=(
                "台指、小型台指、電子、金融近月 5 分 K｜"
                f"四圖同步更新：每 {self.refresh_interval} 秒｜來源：Yahoo 股市"
            ),
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 9),
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Label(
            header,
            textvariable=self.status_text,
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 9),
        ).grid(row=2, column=0, sticky="w", pady=(4, 0))
        ttk.Button(
            header,
            text="同步更新四圖",
            style="Flat.TButton",
            command=self.refresh,
        ).grid(row=0, column=1, rowspan=3, sticky="e")
        header.columnconfigure(0, weight=1)

        self.chart_panel = ttk.Frame(
            self.frame,
            style="Card.TFrame",
            padding=12,
        )
        self.chart_panel.pack(fill="both", expand=True)
        self.canvases: dict[str, tk.Canvas] = {}
        for index, name in enumerate(TAIWAN_FUTURE_CHART_NAMES):
            row, column = divmod(index, 2)
            canvas = tk.Canvas(
                self.chart_panel,
                highlightthickness=0,
                height=240,
                width=440,
            )
            canvas.grid(
                row=row,
                column=column,
                sticky="nsew",
                padx=(0 if column == 0 else 5, 5 if column == 0 else 0),
                pady=(0 if row == 0 else 5, 5 if row == 0 else 0),
            )
            canvas.bind(
                "<Configure>",
                lambda _event, chart_name=name: self.draw_one_chart(chart_name),
            )
            self.canvases[name] = canvas
        for index in range(2):
            self.chart_panel.columnconfigure(index, weight=1, uniform="futures")
            self.chart_panel.rowconfigure(index, weight=1, uniform="futures")

    def apply_theme(self) -> None:
        theme = self.theme_getter()
        self.window.configure(bg=theme["bg"])
        for canvas in self.canvases.values():
            canvas.configure(bg=theme["surface"])
        self.draw_charts()

    def close(self) -> None:
        self.closed = True
        if self.refresh_job:
            try:
                self.window.after_cancel(self.refresh_job)
            except tk.TclError:
                pass
        self.window.destroy()

    def schedule_refresh(self) -> None:
        if self.closed:
            return
        if self.refresh_job:
            try:
                self.window.after_cancel(self.refresh_job)
            except tk.TclError:
                pass
        self.refresh_job = self.window.after(
            self.refresh_interval * 1000,
            self.refresh,
        )

    def refresh(self) -> None:
        if self.closed or self.loading:
            return
        if self.refresh_job:
            try:
                self.window.after_cancel(self.refresh_job)
            except tk.TclError:
                pass
            self.refresh_job = None
        self.loading = True
        self.status_text.set("正在同步更新四張 Yahoo 台灣期貨 5 分 K...")
        threading.Thread(target=self.fetch_worker, daemon=True).start()

    def fetch_worker(self) -> None:
        try:
            payload = fetch_yahoo_tw_futures(
                YAHOO_TW_FUTURE_SYMBOLS,
                self.timeout,
                self.retries,
                self.history_limit,
            )
            self.queue.put(("data", payload))
        except Exception as exc:
            self.queue.put(("error", exc))

    def process_results(self) -> None:
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                self.loading = False
                if kind == "data":
                    self.update_data(*payload)
                else:
                    self.status_text.set(f"更新失敗：{payload}")
                    self.schedule_refresh()
        except queue.Empty:
            pass
        if not self.closed:
            self.window.after(200, self.process_results)

    def update_data(
        self,
        histories: dict[str, list[MarketCandle]],
        grains: dict[str, str],
        previous_closes: dict[str, float | None],
        refreshed_times: list[str],
        errors: list[str],
    ) -> None:
        for name in TAIWAN_FUTURE_CHART_NAMES:
            candles = histories.get(name, [])
            if candles:
                self.candles[name] = candles[-self.history_limit:]
            self.grains[name] = grains.get(name, "Yahoo 5 分 K")
            previous_close = previous_closes.get(name)
            if previous_close is not None:
                self.previous_close[name] = previous_close
            if candles:
                self.previous_close.setdefault(
                    name,
                    candles[-2].close if len(candles) >= 2 else candles[-1].open,
                )
        available_times = [
            candles[-1].label
            for candles in self.candles.values()
            if candles
        ]
        latest_candle = max(available_times) if available_times else "--"
        yahoo_time = "--"
        if refreshed_times:
            latest_refresh = max(refreshed_times)
            try:
                yahoo_time = datetime.fromisoformat(
                    latest_refresh.replace("Z", "+00:00")
                ).astimezone().strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                yahoo_time = latest_refresh
        suffix = f"｜{len(errors)} 項暫無資料" if errors else ""
        self.status_text.set(
            f"Yahoo 行情時間：{yahoo_time}｜最新 K 線：{latest_candle}｜"
            f"本機更新：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            f"｜下次自動更新：約 {self.refresh_interval} 秒後{suffix}"
        )
        self.draw_charts()
        self.schedule_refresh()

    def draw_charts(self) -> None:
        for name in TAIWAN_FUTURE_CHART_NAMES:
            self.draw_one_chart(name)

    def draw_one_chart(self, name: str) -> None:
        canvas = self.canvases.get(name)
        if not canvas:
            return
        canvas.delete("all")
        theme = self.theme_getter()
        width = max(canvas.winfo_width(), 320)
        height = max(canvas.winfo_height(), 220)
        has_background = bool(
            self.background_renderer
            and self.background_renderer(canvas, width, height, theme)
        )
        x0, y0, x1, y1 = 4, 4, width - 4, height - 4
        all_candles = self.candles.get(name, [])
        previous_close = self.previous_close.get(name)
        latest_value = all_candles[-1].close if all_candles else None
        color = trend_color(theme, latest_value, previous_close)

        canvas.create_rectangle(
            x0,
            y0,
            x1,
            y1,
            fill="" if has_background else theme["surface_alt"],
            outline=theme["line"],
        )
        canvas.create_text(
            x0 + 12,
            y0 + 18,
            text=name,
            fill=theme["text"],
            anchor="w",
            font=("Microsoft JhengHei UI", 10, "bold"),
        )
        canvas.create_text(
            x0 + 12,
            y0 + 38,
            text=(
                f"{pct_text(latest_value, previous_close)}  "
                f"{self.grains.get(name, '日 K')}"
            ),
            fill=color,
            anchor="w",
            font=("Segoe UI", 9, "bold"),
        )
        canvas.create_text(
            x1 - 12,
            y0 + 18,
            text=fmt_number(latest_value),
            fill=color,
            anchor="e",
            font=("Segoe UI", 12, "bold"),
        )
        for x, period in (
            (x1 - 102, 5),
            (x1 - 58, 10),
            (x1 - 12, 20),
        ):
            canvas.create_text(
                x,
                y0 + 38,
                text=f"MA{period}",
                fill=theme[f"ma{period}"],
                anchor="e",
                font=("Segoe UI", 8, "bold"),
            )

        plot_left = x0 + 10
        plot_right = x1 - 72
        plot_top = y0 + 54
        plot_bottom = y1 - 28
        if not all_candles:
            canvas.create_text(
                (plot_left + plot_right) / 2,
                (plot_top + plot_bottom) / 2,
                text=self.grains.get(name, "正在載入 Yahoo 期貨行情…"),
                fill=theme["muted"],
                font=("Microsoft JhengHei UI", 10),
            )
            return
        plot_width = max(1, plot_right - plot_left)
        max_visible = max(12, min(self.history_limit, int(plot_width / 7)))
        draw_candlestick_plot(
            canvas,
            theme,
            all_candles[-max_visible:],
            previous_close,
            plot_left,
            plot_top,
            plot_right,
            plot_bottom,
        )


@shared_report(900)
def fetch_margin_history(timeout, verify_ssl):
    today = datetime.now(timezone(timedelta(hours=8))).date()
    return listed_margin_history(today, lambda url: fetch_json(url, timeout, verify_ssl))


class MarketOverviewWindow:
    def __init__(
        self,
        parent: tk.Tk,
        timeout: int,
        verify_ssl: bool,
        refresh_interval: int,
        theme_getter,
    ) -> None:
        self.timeout = timeout
        self.verify_ssl = verify_ssl
        self.refresh_interval = refresh_interval
        self.theme_getter = theme_getter
        self.queue: queue.Queue[tuple[str, object, Exception | None]] = queue.Queue()
        self.closed = False
        self.pending_sections = set()
        self.section_timers = {}
        self.section_status = {}
        self.breadth: MarketBreadth | None = None
        self.institutions: InstitutionSnapshot | None = None
        self.margin_rows = []
        self.margin_text = tk.StringVar(master=parent, value="正在載入收盤後日報…")

        self.window = tk.Toplevel(parent)
        self.window.title("市場籌碼 Dashboard｜上市、上櫃與三大法人")
        fit_window(self.window, (1280, 900), (560, 440))
        try:
            self.window.state("zoomed")
        except tk.TclError:
            pass
        self.window.protocol("WM_DELETE_WINDOW", self.close)

        self.status_text = tk.StringVar(value="正在載入最新資料...")
        self.institution_date_text = tk.StringVar(value="三大法人：載入中")
        self.breadth_date_text = tk.StringVar(value="市場漲跌：載入中")
        self.twse_up_text = tk.StringVar(value="--")
        self.tpex_up_text = tk.StringVar(value="--")
        self.limit_up_text = tk.StringVar(value="--")
        self.limit_down_text = tk.StringVar(value="--")
        self.institution_net_text = tk.StringVar(value="--")
        self.market_layout_width = 0
        self.build_ui()
        self.window.after_idle(self.set_initial_dashboard_split)
        self.apply_theme()
        self.refresh()
        self.window.after(200, self.process_results)

    def build_ui(self) -> None:
        self.scroll_canvas = tk.Canvas(self.window, highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(
            self.window,
            orient="vertical",
            command=self.scroll_canvas.yview,
        )
        self.scroll_canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side="right", fill="y")
        self.scroll_canvas.pack(side="left", fill="both", expand=True)
        self.frame = ttk.Frame(self.scroll_canvas, style="TFrame", padding=14)
        self.frame_window = self.scroll_canvas.create_window(
            0,
            0,
            window=self.frame,
            anchor="nw",
        )
        self.frame.bind("<Configure>", self.on_dashboard_content_resize)
        self.scroll_canvas.bind("<Configure>", self.on_dashboard_viewport_resize)
        self.window.bind("<MouseWheel>", self.on_dashboard_mousewheel)

        header = ttk.Frame(self.frame, style="Header.TFrame", padding=(18, 14))
        header.pack(fill="x", pady=(0, 10))
        ttk.Label(
            header,
            text="市場籌碼 Dashboard",
            style="Header.TLabel",
            font=("Microsoft JhengHei UI", 20, "bold"),
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            header,
            textvariable=self.status_text,
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 9),
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Button(
            header,
            text="立即更新",
            style="Flat.TButton",
            command=self.refresh,
        ).grid(row=0, column=1, rowspan=2, sticky="e")
        header.columnconfigure(0, weight=1)

        self.kpi_frame = ttk.Frame(self.frame, style="TFrame")
        self.kpi_frame.pack(fill="x", pady=(0, 10))
        self.kpi_cards: list[ttk.Frame] = []
        kpis = (
            ("上市上漲占比", self.twse_up_text, "上漲 ÷（漲＋平＋跌）"),
            ("上櫃上漲占比", self.tpex_up_text, "上漲 ÷（漲＋平＋跌）"),
            ("漲停家數", self.limit_up_text, "上市＋上櫃"),
            ("跌停家數", self.limit_down_text, "上市＋上櫃"),
            ("法人合計", self.institution_net_text, "買賣超（億元）"),
        )
        for index, (title, variable, note) in enumerate(kpis):
            card = ttk.Frame(self.kpi_frame, style="Card.TFrame", padding=(14, 10))
            self.kpi_cards.append(card)
            card.grid(row=0, column=index, sticky="nsew", padx=(0 if index == 0 else 5, 0))
            ttk.Label(
                card,
                text=title,
                style="Muted.TLabel",
                font=("Microsoft JhengHei UI", 9, "bold"),
            ).pack(anchor="w")
            ttk.Label(
                card,
                textvariable=variable,
                style="CardValue.TLabel",
                font=("Segoe UI", 20, "bold"),
            ).pack(anchor="w", pady=(2, 0))
            ttk.Label(
                card,
                text=note,
                style="Muted.TLabel",
                font=("Microsoft JhengHei UI", 8),
            ).pack(anchor="w")
            self.kpi_frame.columnconfigure(index, weight=1, uniform="market_kpi")

        margin_panel = ttk.Frame(self.frame, style="Card.TFrame", padding=12)
        margin_panel.pack(fill="x", pady=(0, 10))
        ttk.Label(margin_panel, text="上市融資餘額｜近 60 個交易日（億元）",
                  style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(margin_panel, textvariable=self.margin_text, style="Muted.TLabel",
                  wraplength=500).pack(anchor="w")
        self.margin_canvas = tk.Canvas(margin_panel, height=140, highlightthickness=0,
                                       bg=self.theme_getter()["surface"])
        self.margin_canvas.pack(fill="x")
        bind_margin_inspector(self.margin_canvas, self.theme_getter)
        self.margin_canvas.bind("<Configure>", lambda _: draw_margin(self.margin_canvas, self.margin_rows, self.theme_getter()))

        self.dashboard_pane = tk.PanedWindow(
            self.frame,
            orient="vertical",
            height=680,
            sashwidth=7,
            sashrelief="raised",
            showhandle=True,
            bd=0,
            opaqueresize=True,
        )
        self.dashboard_pane.pack(fill="both", expand=True)

        self.breadth_panel = ttk.Frame(self.dashboard_pane, style="Card.TFrame", padding=14)
        self.dashboard_pane.add(self.breadth_panel, stretch="always", minsize=245)
        breadth_header = ttk.Frame(self.breadth_panel, style="Card.TFrame")
        breadth_header.pack(fill="x")
        ttk.Label(
            breadth_header,
            text="市場廣度｜上市與上櫃",
            style="CardTitle.TLabel",
            font=("Microsoft JhengHei UI", 13, "bold"),
        ).pack(side="left")
        ttk.Label(
            breadth_header,
            textvariable=self.breadth_date_text,
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 9),
        ).pack(side="right")
        self.breadth_charts = ttk.Frame(self.breadth_panel, style="Card.TFrame")
        self.breadth_charts.pack(fill="both", expand=True, pady=(8, 0))
        self.breadth_charts.rowconfigure(0, weight=1)
        for column in range(2):
            self.breadth_charts.columnconfigure(column, weight=1, uniform="breadth")
        self.twse_breadth_canvas = tk.Canvas(self.breadth_charts, height=245, highlightthickness=0)
        self.tpex_breadth_canvas = tk.Canvas(self.breadth_charts, height=245, highlightthickness=0)
        self.twse_breadth_canvas.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        self.tpex_breadth_canvas.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self.twse_breadth_canvas.bind("<Configure>", lambda _event: self.draw_breadth_charts())
        self.tpex_breadth_canvas.bind("<Configure>", lambda _event: self.draw_breadth_charts())

        self.institution_panel = ttk.Frame(self.dashboard_pane, style="Card.TFrame", padding=14)
        self.dashboard_pane.add(self.institution_panel, stretch="always", minsize=380)
        institution_header = ttk.Frame(self.institution_panel, style="Card.TFrame")
        institution_header.pack(fill="x")
        ttk.Label(
            institution_header,
            text="三大法人買賣金額",
            style="CardTitle.TLabel",
            font=("Microsoft JhengHei UI", 13, "bold"),
        ).pack(side="left")
        ttk.Label(
            institution_header,
            textvariable=self.institution_date_text,
            style="Muted.TLabel",
            font=("Microsoft JhengHei UI", 9),
        ).pack(side="right")

        self.institution_charts = ttk.Frame(self.institution_panel, style="Card.TFrame")
        self.institution_charts.pack(fill="both", expand=True, pady=(8, 8))
        self.institution_charts.rowconfigure(0, weight=1)
        self.institution_charts.columnconfigure(0, weight=3, uniform="institution")
        self.institution_charts.columnconfigure(1, weight=2, uniform="institution")
        self.institution_flow_canvas = tk.Canvas(
            self.institution_charts,
            height=190,
            highlightthickness=0,
        )
        self.institution_net_canvas = tk.Canvas(
            self.institution_charts,
            height=190,
            highlightthickness=0,
        )
        self.institution_flow_canvas.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        self.institution_net_canvas.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self.institution_flow_canvas.bind(
            "<Configure>", lambda _event: self.draw_institution_charts()
        )
        self.institution_net_canvas.bind(
            "<Configure>", lambda _event: self.draw_institution_charts()
        )

        columns = ("institution", "buy", "sell", "net")
        self.institution_tree = ttk.Treeview(
            self.institution_panel,
            columns=columns,
            show="headings",
            height=3,
        )
        headings = {
            "institution": "法人",
            "buy": "買進金額（億）",
            "sell": "賣出金額（億）",
            "net": "買賣超（億）",
        }
        widths = {"institution": 150, "buy": 170, "sell": 170, "net": 170}
        for column in columns:
            self.institution_tree.heading(column, text=headings[column])
            self.institution_tree.column(column, width=widths[column], anchor="e")
        self.institution_tree.column("institution", anchor="w")
        self.institution_tree.pack(fill="x")
        self.institution_xscrollbar = ttk.Scrollbar(
            self.institution_panel,
            orient="horizontal",
            command=self.institution_tree.xview,
        )
        self.institution_tree.configure(
            xscrollcommand=self.institution_xscrollbar.set
        )
        self.institution_xscrollbar.pack(fill="x")

    def on_dashboard_content_resize(self, _event: tk.Event) -> None:
        self.scroll_canvas.configure(scrollregion=self.scroll_canvas.bbox("all"))

    def on_dashboard_viewport_resize(self, event: tk.Event) -> None:
        self.scroll_canvas.itemconfigure(self.frame_window, width=event.width)
        self.layout_dashboard_for_width(event.width)

    def on_dashboard_mousewheel(self, event: tk.Event) -> None:
        self.scroll_canvas.yview_scroll(-int(event.delta / 120), "units")

    def layout_dashboard_for_width(self, width: int) -> None:
        width = round(width / display_scale(self.window))
        layout_width = 680 if width < 760 else 800 if width < 850 else 1000 if width < 1100 else 1280
        if self.market_layout_width == layout_width:
            return
        self.market_layout_width = layout_width

        kpi_columns = 2 if width < 760 else 3 if width < 1100 else 5
        for row in range(3):
            self.kpi_frame.rowconfigure(row, weight=0)
        for column in range(5):
            self.kpi_frame.columnconfigure(column, weight=0, uniform="")
        for index, card in enumerate(self.kpi_cards):
            card.grid_forget()
            row, column = divmod(index, kpi_columns)
            card.grid(
                row=row,
                column=column,
                sticky="nsew",
                padx=(0 if column == 0 else 5, 0),
                pady=(0 if row == 0 else 5, 0),
            )
        for column in range(kpi_columns):
            self.kpi_frame.columnconfigure(
                column, weight=1, uniform="market_kpi"
            )

        stacked = width < 850
        for frame in (self.breadth_charts, self.institution_charts):
            for row in range(2):
                frame.rowconfigure(row, weight=0)
            for column in range(2):
                frame.columnconfigure(column, weight=0, uniform="")

        self.twse_breadth_canvas.grid_forget()
        self.tpex_breadth_canvas.grid_forget()
        self.institution_flow_canvas.grid_forget()
        self.institution_net_canvas.grid_forget()
        if stacked:
            self.twse_breadth_canvas.grid(
                row=0, column=0, sticky="nsew", pady=(0, 5)
            )
            self.tpex_breadth_canvas.grid(
                row=1, column=0, sticky="nsew", pady=(5, 0)
            )
            self.institution_flow_canvas.grid(
                row=0, column=0, sticky="nsew", pady=(0, 5)
            )
            self.institution_net_canvas.grid(
                row=1, column=0, sticky="nsew", pady=(5, 0)
            )
            for frame in (self.breadth_charts, self.institution_charts):
                frame.columnconfigure(0, weight=1)
                frame.rowconfigure(0, weight=1)
                frame.rowconfigure(1, weight=1)
            self.dashboard_pane.configure(height=1180)
            self.dashboard_pane.paneconfigure(self.breadth_panel, minsize=520)
            self.dashboard_pane.paneconfigure(self.institution_panel, minsize=620)
        else:
            self.twse_breadth_canvas.grid(
                row=0, column=0, sticky="nsew", padx=(0, 5)
            )
            self.tpex_breadth_canvas.grid(
                row=0, column=1, sticky="nsew", padx=(5, 0)
            )
            self.institution_flow_canvas.grid(
                row=0, column=0, sticky="nsew", padx=(0, 5)
            )
            self.institution_net_canvas.grid(
                row=0, column=1, sticky="nsew", padx=(5, 0)
            )
            self.breadth_charts.rowconfigure(0, weight=1)
            self.breadth_charts.columnconfigure(0, weight=1, uniform="breadth")
            self.breadth_charts.columnconfigure(1, weight=1, uniform="breadth")
            self.institution_charts.rowconfigure(0, weight=1)
            self.institution_charts.columnconfigure(
                0, weight=3, uniform="institution"
            )
            self.institution_charts.columnconfigure(
                1, weight=2, uniform="institution"
            )
            self.dashboard_pane.configure(height=680)
            self.dashboard_pane.paneconfigure(self.breadth_panel, minsize=245)
            self.dashboard_pane.paneconfigure(self.institution_panel, minsize=380)
        self.window.after_idle(self.set_initial_dashboard_split)
        self.window.after_idle(
            lambda: self.scroll_canvas.configure(
                scrollregion=self.scroll_canvas.bbox("all")
            )
        )

    def set_initial_dashboard_split(self) -> None:
        if self.closed:
            return
        self.window.update_idletasks()
        available = self.dashboard_pane.winfo_height()
        stacked = self.scroll_canvas.winfo_width() / display_scale(self.window) < 850
        breadth_min = 520 if stacked else 245
        institution_min = 620 if stacked else 380
        breadth_height = max(
            breadth_min,
            min(int(available * 0.45), available - institution_min),
        )
        self.dashboard_pane.sash_place(0, 0, breadth_height)

    def apply_theme(self) -> None:
        theme = self.theme_getter()
        self.window.configure(bg=theme["bg"])
        self.scroll_canvas.configure(bg=theme["bg"])
        self.dashboard_pane.configure(bg=theme["line"])
        self.institution_tree.tag_configure("up", foreground=theme["up"])
        self.institution_tree.tag_configure("down", foreground=theme["down"])
        for canvas in (
            self.twse_breadth_canvas,
            self.tpex_breadth_canvas,
            self.institution_flow_canvas,
            self.institution_net_canvas,
        ):
            canvas.configure(bg=theme["surface"])
        self.draw_breadth_charts()
        self.draw_institution_charts()

    def close(self) -> None:
        self.closed = True
        for timer in self.section_timers.values():
            self.window.after_cancel(timer)
        self.window.destroy()

    def refresh(self) -> None:
        for section in ("市場漲跌", "三大法人", "上市融資"):
            self.refresh_section(section)

    def refresh_section(self, section):
        if self.closed or section in self.pending_sections:
            return
        timer = self.section_timers.pop(section, None)
        if timer is not None:
            self.window.after_cancel(timer)
        self.pending_sections.add(section)
        self.set_section_status(section, "更新中")
        threading.Thread(target=self.fetch_worker, args=(section,), daemon=True).start()

    def set_section_status(self, section, message):
        self.section_status[section] = message
        self.status_text.set("｜".join(f"{k}：{v}" for k, v in self.section_status.items()))

    def fetch_worker(self, section) -> None:
        fetch = {"市場漲跌": fetch_dashboard_breadth, "三大法人": fetch_institution_trades,
                 "上市融資": fetch_margin_history}[section]
        try:
            self.queue.put((section, fetch(self.timeout, self.verify_ssl), None))
        except Exception as exc:
            self.queue.put((section, None, exc))

    def process_results(self) -> None:
        try:
            while True:
                section, payload, error = self.queue.get_nowait()
                self.pending_sections.discard(section)
                if error is not None:
                    message = f"更新失敗：{error}"
                    if section == "上市融資" and not self.margin_rows:
                        self.margin_text.set("融資日報暫無資料，將自動重試")
                    if section == "三大法人":
                        previous = (f"保留 {self.format_date(self.institutions.market_date)} {self.institutions.source} 收盤資料"
                                    if self.institutions else "暫無資料")
                        self.institution_date_text.set(f"{previous}｜更新失敗，將自動重試")
                        self.draw_institution_charts()
                elif section == "市場漲跌" and self.breadth and any(
                    (date, clock or "24") < (old_date, old_clock or "24")
                    for date, clock, old_date, old_clock in (
                        (payload.twse_date, payload.twse_clock, self.breadth.twse_date, self.breadth.twse_clock),
                        (payload.tpex_date, payload.tpex_clock, self.breadth.tpex_date, self.breadth.tpex_clock),
                    )
                ):
                    message = "來源較舊，保留上次資料"
                elif section == "三大法人" and self.institutions and payload.market_date < self.institutions.market_date:
                    message = "來源較舊，保留上次資料"
                else:
                    if section == "市場漲跌":
                        self.update_breadth(payload)
                    elif section == "上市融資":
                        days = {r[0]: r for r in (*self.margin_rows, *payload)}
                        self.margin_rows = [days[d] for d in sorted(days)[-60:]]
                        day, balance, change = self.margin_rows[-1]
                        self.margin_text.set(f"{day}｜餘額 {balance / 1e8:,.2f} 億元｜較前日 {change / 1e8:+,.2f} 億元"
                                             f"｜{len(self.margin_rows)} 筆日報｜FinMind（上市）")
                        draw_margin(self.margin_canvas, self.margin_rows, self.theme_getter())
                    else:
                        self.update_institutions(payload)
                    message = f"已查詢 {datetime.now():%H:%M:%S}"
                self.set_section_status(section, message)
                self.section_timers[section] = self.window.after(
                    self.refresh_interval * 1000, self.refresh_section, section)
        except queue.Empty:
            pass
        if not self.closed:
            self.window.after(200, self.process_results)

    @staticmethod
    def format_date(value: str) -> str:
        return f"{value[:4]}-{value[4:6]}-{value[6:8]}" if len(value) == 8 else value or "--"

    def update_institutions(self, institutions: InstitutionSnapshot) -> None:
        self.institution_date_text.set(
            f"收盤資料：{self.format_date(institutions.market_date)}｜{institutions.source}｜單位：億元"
        )
        self.institutions = institutions
        for item in self.institution_tree.get_children():
            self.institution_tree.delete(item)
        for row in institutions.rows:
            tag = "up" if row.net_amount >= 0 else "down"
            self.institution_tree.insert(
                "",
                "end",
                values=(
                    row.name,
                    fmt_number(row.buy_amount / 100_000_000),
                    fmt_number(row.sell_amount / 100_000_000),
                    fmt_signed(row.net_amount / 100_000_000),
                ),
                tags=(tag,),
            )

        institution_net = sum(row.net_amount for row in institutions.rows) / 100_000_000
        self.institution_net_text.set(fmt_signed(institution_net) if institutions.rows else "--")
        self.draw_institution_charts()

    def update_breadth(self, breadth: MarketBreadth) -> None:
        self.breadth = breadth
        self.twse_up_text.set(advance_share(breadth.twse_up, breadth.twse_flat, breadth.twse_down))
        self.tpex_up_text.set(advance_share(breadth.tpex_up, breadth.tpex_flat, breadth.tpex_down))
        if breadth.dates_match:
            self.limit_up_text.set(f"{breadth.limit_totals[0]:,}")
            self.limit_down_text.set(f"{breadth.limit_totals[1]:,}")
        else:
            self.limit_up_text.set(
                f"{breadth.twse_limit_up:,} / {breadth.tpex_limit_up:,}"
            )
            self.limit_down_text.set(
                f"{breadth.twse_limit_down:,} / {breadth.tpex_limit_down:,}"
            )
        twse_date = self.format_date(breadth.twse_date)
        tpex_date = self.format_date(breadth.tpex_date)
        if twse_date == tpex_date:
            self.breadth_date_text.set(f"{breadth.source_label}：{twse_date}" + (
                "｜盤中採 Yahoo 漲跌統計，涵蓋標的可能與官方收盤家數不同" if breadth.twse_clock else ""))
        else:
            self.breadth_date_text.set(f"收盤資料｜上市：{twse_date}｜上櫃：{tpex_date}")
        self.draw_breadth_charts()

    @staticmethod
    def short_institution_name(value: str) -> str:
        if "外資" in value:
            return "外資"
        if "投信" in value:
            return "投信"
        if "自營商" in value:
            return "自營商"
        return value[:8]

    def draw_breadth_charts(self) -> None:
        breadth = self.breadth
        markets = (
            (
                self.twse_breadth_canvas,
                "上市",
                breadth.twse_date if breadth else "",
                breadth.twse_up if breadth else 0,
                breadth.twse_limit_up if breadth else 0,
                breadth.twse_flat if breadth else 0,
                breadth.twse_down if breadth else 0,
                breadth.twse_limit_down if breadth else 0,
            ),
            (
                self.tpex_breadth_canvas,
                "上櫃",
                breadth.tpex_date if breadth else "",
                breadth.tpex_up if breadth else 0,
                breadth.tpex_limit_up if breadth else 0,
                breadth.tpex_flat if breadth else 0,
                breadth.tpex_down if breadth else 0,
                breadth.tpex_limit_down if breadth else 0,
            ),
        )
        for values in markets:
            self.draw_market_breadth_chart(*values)

    def draw_market_breadth_chart(
        self,
        canvas: tk.Canvas,
        market: str,
        market_date: str,
        up: int,
        limit_up: int,
        flat: int,
        down: int,
        limit_down: int,
    ) -> None:
        canvas.delete("all")
        theme = self.theme_getter()
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if min(width, height) <= 1:
            return
        canvas.create_rectangle(
            1,
            1,
            width - 2,
            height - 2,
            fill=theme["surface_alt"],
            outline=theme["line"],
        )
        canvas.create_text(
            14,
            16,
            text=f"{market}市場",
            fill=theme["text"],
            anchor="w",
            font=("Microsoft JhengHei UI", 12, "bold"),
        )
        canvas.create_text(
            width - 14,
            16,
            text=(f"{self.breadth.source_label} {self.format_date(market_date)} "
                  f"{self.breadth.twse_clock if market == '上市' else self.breadth.tpex_clock}"
                  if self.breadth and market_date else "等待資料"),
            fill=theme["muted"],
            anchor="e",
            font=("Microsoft JhengHei UI", 8),
        )
        total = up + flat + down
        if not market_date or total == 0:
            canvas.create_text(
                width / 2,
                height / 2,
                text=f"正在載入{market}市場資料...",
                fill=theme["muted"],
                font=("Microsoft JhengHei UI", 10),
            )
            return

        value_font = ("Segoe UI", 12, "bold")
        line = tkfont.Font(root=canvas, font=value_font).metrics("linespace")
        left, right, top, bottom = 18, 18, 22 + 2 * line, max(55, 2 * line + 8)
        plot_width = width - left - right
        plot_height = max(0, height - top - bottom)
        totals = (up, flat, down)
        labels = ("上漲", "持平", "下跌")
        colors = (theme["up"], theme["muted"], theme["down"])
        limit_counts = (limit_up, 0, limit_down)
        maximum = max(totals) or 1
        group_width = plot_width / 3
        bar_width = min(82, group_width * 0.50)
        for grid_index in range(4):
            y = top + plot_height * grid_index / 3
            canvas.create_line(left, y, width - right, y, fill=theme["grid"])
        for index, (label, count, color, limit_count) in enumerate(
            zip(labels, totals, colors, limit_counts)
        ):
            center_x = left + group_width * (index + 0.5)
            bar_height = plot_height * count / maximum
            y0 = top + plot_height - bar_height
            canvas.create_rectangle(
                center_x - bar_width / 2,
                y0,
                center_x + bar_width / 2,
                top + plot_height,
                fill=color,
                outline="",
            )
            canvas.create_text(
                center_x,
                y0 - 3, anchor="s",
                text=f"{count:,}",
                fill=color,
                font=value_font,
            )
            canvas.create_text(
                center_x,
                height - bottom + 17,
                text=label,
                fill=theme["text"],
                font=("Microsoft JhengHei UI", 10, "bold"),
            )
            detail = (
                f"漲停 {limit_count:,}"
                if index == 0
                else f"跌停 {limit_count:,}"
                if index == 2
                else f"占 {count / total * 100:.1f}%"
            )
            canvas.create_text(
                center_x,
                height - bottom + 37,
                text=detail,
                fill=color if index != 1 else theme["muted"],
                font=("Microsoft JhengHei UI", 8, "bold"),
            )

    def draw_institution_charts(self) -> None:
        self.draw_institution_flow_chart()
        self.draw_institution_net_chart()

    def draw_institution_flow_chart(self) -> None:
        canvas = self.institution_flow_canvas
        canvas.delete("all")
        theme = self.theme_getter()
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if min(width, height) <= 1:
            return
        canvas.create_rectangle(
            1, 1, width - 2, height - 2,
            fill=theme["surface_alt"], outline=theme["line"],
        )
        canvas.create_text(
            14, 16, text="買進／賣出金額", fill=theme["text"], anchor="w",
            font=("Microsoft JhengHei UI", 11, "bold"),
        )
        canvas.create_text(
            width - 118, 16, text="■ 買進", fill=theme["up"], anchor="w",
            font=("Microsoft JhengHei UI", 8, "bold"),
        )
        canvas.create_text(
            width - 62, 16, text="■ 賣出", fill=theme["down"], anchor="w",
            font=("Microsoft JhengHei UI", 8, "bold"),
        )
        rows = self.institutions.rows if self.institutions else []
        if not rows:
            canvas.create_text(
                width / 2, height / 2, text=self.institution_date_text.get(),
                fill=theme["muted"], font=("Microsoft JhengHei UI", 10),
            )
            return
        values = [
            amount / 100_000_000
            for row in rows
            for amount in (row.buy_amount, row.sell_amount)
        ]
        maximum = max(values) or 1
        value_font = ("Segoe UI", 8, "bold")
        line = tkfont.Font(root=canvas, font=value_font).metrics("linespace")
        left, right, top, bottom = 12, 12, 26 + 2 * line, max(32, line + 12)
        plot_height = max(0, height - top - bottom)
        group_width = (width - left - right) / len(rows)
        bar_width = min(34, group_width * 0.25)
        for grid_index in range(4):
            y = top + plot_height * grid_index / 3
            canvas.create_line(left, y, width - right, y, fill=theme["grid"])
        for index, row in enumerate(rows):
            center = left + group_width * (index + 0.5)
            series = (
                (-bar_width / 2, row.buy_amount / 100_000_000, theme["up"]),
                (bar_width / 2, row.sell_amount / 100_000_000, theme["down"]),
            )
            for offset, value, color in series:
                bar_height = plot_height * value / maximum
                x0 = center + offset - bar_width / 2
                y0 = top + plot_height - bar_height
                canvas.create_rectangle(
                    x0, y0, x0 + bar_width, top + plot_height,
                    fill=color, outline="",
                )
                canvas.create_text(
                    center + (-2 if offset < 0 else 2),
                    y0 - 3, anchor="se" if offset < 0 else "sw",
                    text=f"{value:,.0f}",
                    fill=color,
                    font=value_font,
                )
            canvas.create_text(
                center, height - 18,
                text=self.short_institution_name(row.name),
                fill=theme["text"],
                font=("Microsoft JhengHei UI", 9, "bold"),
            )

    def draw_institution_net_chart(self) -> None:
        canvas = self.institution_net_canvas
        canvas.delete("all")
        theme = self.theme_getter()
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if min(width, height) <= 1:
            return
        canvas.create_rectangle(
            1, 1, width - 2, height - 2,
            fill=theme["surface_alt"], outline=theme["line"],
        )
        rows = self.institutions.rows if self.institutions else []
        total_net = sum(row.net_amount for row in rows) / 100_000_000 if rows else 0
        canvas.create_text(
            14, 16, text="法人買賣超", fill=theme["text"], anchor="w",
            font=("Microsoft JhengHei UI", 11, "bold"),
        )
        canvas.create_text(
            width - 14, 16, text=f"合計 {fmt_signed(total_net)} 億" if rows else "合計 --",
            fill=theme["up"] if total_net >= 0 else theme["down"], anchor="e",
            font=("Microsoft JhengHei UI", 9, "bold"),
        )
        if not rows:
            canvas.create_text(
                width / 2, height / 2, text=self.institution_date_text.get(),
                fill=theme["muted"], font=("Microsoft JhengHei UI", 10),
            )
            return
        value_font = ("Segoe UI", 8, "bold")
        measure = tkfont.Font(root=canvas, font=value_font).measure
        right = 20 + max(measure(fmt_signed(row.net_amount / 100_000_000)) for row in rows)
        left, top, bottom = 82, 42, 18
        center = left + (width - left - right) / 2
        half_width = (width - left - right) / 2
        maximum = max(abs(row.net_amount / 100_000_000) for row in rows) or 1
        row_height = (height - top - bottom) / len(rows)
        canvas.create_line(
            center, top - 4, center, height - bottom,
            fill=theme["line"], width=2,
        )
        for index, row in enumerate(rows):
            value = row.net_amount / 100_000_000
            y = top + row_height * (index + 0.5)
            extent = half_width * abs(value) / maximum
            color = theme["up"] if value >= 0 else theme["down"]
            x0, x1 = (
                (center, center + extent)
                if value >= 0
                else (center - extent, center)
            )
            canvas.create_text(
                12, y, text=self.short_institution_name(row.name),
                fill=theme["text"], anchor="w",
                font=("Microsoft JhengHei UI", 8, "bold"),
            )
            canvas.create_rectangle(x0, y - 8, x1, y + 8, fill=color, outline="")
            canvas.create_text(
                width - 8, y, text=fmt_signed(value), fill=color,
                anchor="e", font=value_font,
            )

    def draw_breadth_chart(self) -> None:
        """Backward-compatible redraw entry point for older callers/tests."""
        self.draw_breadth_charts()

class EtfDetailWindow:
    def __init__(
        self,
        parent: tk.Tk,
        initial: EtfMarketRow,
        interval: int,
        timeout: int,
        retries: int,
        verify_ssl: bool,
        theme_getter,
    ) -> None:
        self.code = initial.code
        self.interval = interval
        self.timeout = timeout
        self.retries = retries
        self.verify_ssl = verify_ssl
        self.theme_getter = theme_getter
        self.history_limit = 80
        self.candles: list[MarketCandle] = []
        self.candle_grain = (
            "5 分 K（即時建立）"
            if is_taiwan_market_open()
            else "日 K（即時建立）"
        )
        self.chart_mode = ""
        self.previous_close: float | None = initial.previous_close
        self.queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.loading = False
        self.closed = False
        self.detail_layout_stacked: bool | None = None

        self.window = tk.Toplevel(parent)
        self.window.title(f"{initial.code} {initial.name}")
        fit_window(self.window, (760, 560), (520, 420))
        self.window.protocol("WM_DELETE_WINDOW", self.close)

        self.title_text = tk.StringVar(value=f"{initial.code}  {initial.name}")
        self.price_text = tk.StringVar(value="--")
        self.change_text = tk.StringVar(value="--")
        self.detail_text = tk.StringVar(value="正在載入 ETF 詳細資訊...")
        self.source_text = tk.StringVar(value="")

        self.build_ui()
        self.apply_theme()
        self.window.bind("<Configure>", self.on_resize)
        self.update_quote(initial)
        self.refresh()
        self.window.after(200, self.process_results)

    def build_ui(self) -> None:
        self.frame = tk.Frame(self.window, padx=18, pady=16)
        self.frame.pack(fill="both", expand=True)

        self.top_frame = tk.Frame(self.frame)
        self.top_frame.pack(fill="x")
        self.left_frame = tk.Frame(self.top_frame)
        self.left_frame.grid(row=0, column=0, sticky="nsew")
        self.title_label = tk.Label(self.left_frame, textvariable=self.title_text, font=("Microsoft JhengHei UI", 17, "bold"), anchor="w")
        self.title_label.pack(anchor="w")
        self.source_label = tk.Label(self.left_frame, textvariable=self.source_text, font=("Microsoft JhengHei UI", 10), anchor="w")
        self.source_label.pack(anchor="w", pady=(4, 0))

        self.right_frame = tk.Frame(self.top_frame)
        self.right_frame.grid(row=0, column=1, sticky="ne")
        self.price_label = tk.Label(self.right_frame, textvariable=self.price_text, font=("Segoe UI", 28, "bold"), anchor="e")
        self.price_label.pack(anchor="e")
        self.change_label = tk.Label(self.right_frame, textvariable=self.change_text, font=("Segoe UI", 12, "bold"), anchor="e")
        self.change_label.pack(anchor="e")

        self.detail_label = tk.Label(
            self.frame,
            textvariable=self.detail_text,
            font=("Microsoft JhengHei UI", 10),
            anchor="w",
            justify="left",
        )
        self.detail_label.pack(fill="x", pady=(14, 10))

        self.canvas = tk.Canvas(self.frame, height=310, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _event: self.draw_chart())
        self.top_frame.columnconfigure(0, weight=1)

    def on_resize(self, event: tk.Event) -> None:
        if event.widget is self.window:
            self.layout_for_width(event.width)

    def layout_for_width(self, width: int) -> None:
        width = round(width / display_scale(self.window))
        stacked = width < 620
        if self.detail_layout_stacked == stacked:
            return
        self.detail_layout_stacked = stacked
        self.left_frame.grid_forget()
        self.right_frame.grid_forget()
        if stacked:
            self.left_frame.grid(row=0, column=0, sticky="ew")
            self.right_frame.grid(row=1, column=0, sticky="w", pady=(10, 0))
            self.price_label.configure(anchor="w")
            self.change_label.configure(anchor="w")
        else:
            self.left_frame.grid(row=0, column=0, sticky="nsew")
            self.right_frame.grid(row=0, column=1, sticky="ne")
            self.price_label.configure(anchor="e")
            self.change_label.configure(anchor="e")
        self.top_frame.columnconfigure(0, weight=1)
        self.draw_chart()

    def apply_theme(self) -> None:
        theme = self.theme_getter()
        self.window.configure(bg=theme["bg"])
        for widget in [
            self.frame,
            self.top_frame,
            self.left_frame,
            self.right_frame,
            self.title_label,
            self.source_label,
            self.price_label,
            self.change_label,
            self.detail_label,
        ]:
            widget.configure(bg=theme["surface"])
        self.frame.configure(bg=theme["surface"])
        self.title_label.configure(fg=theme["text"])
        self.source_label.configure(fg=theme["muted"])
        self.price_label.configure(fg=theme["text"])
        self.detail_label.configure(fg=theme["muted"])
        self.canvas.configure(bg=theme["surface"])
        self.draw_chart()

    def close(self) -> None:
        self.closed = True
        self.window.destroy()

    def refresh(self) -> None:
        if self.closed or self.loading:
            return
        self.loading = True
        threading.Thread(target=self.fetch_worker, daemon=True).start()

    def fetch_worker(self) -> None:
        try:
            quote = fetch_one_etf_quote(
                self.code,
                self.timeout,
                self.retries,
                self.verify_ssl,
            )
            desired_mode = chart_mode_for_time()
            candles: list[MarketCandle] | None = None
            grain: str | None = None
            if desired_mode != self.chart_mode:
                for symbol in (f"{self.code}.TW", f"{self.code}.TWO"):
                    try:
                        candles, grain = fetch_yahoo_candles(
                            symbol,
                            self.timeout,
                            self.retries,
                            self.history_limit,
                            prefer_intraday=desired_mode == "intraday",
                        )
                        break
                    except RuntimeError:
                        continue
                if candles is None:
                    candles = []
                    grain = (
                        "5 分 K（即時建立）"
                        if desired_mode == "intraday"
                        else "日 K（即時建立）"
                    )
            self.queue.put(
                ("data", (quote, candles, grain, desired_mode))
            )
        except Exception as exc:
            self.queue.put(("error", exc))

    def process_results(self) -> None:
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                self.loading = False
                if kind == "data":
                    quote, candles, grain, desired_mode = payload
                    self.update_quote(quote, candles, grain, desired_mode)
                else:
                    self.detail_text.set(f"更新失敗：{payload}")
        except queue.Empty:
            pass

        if not self.closed:
            self.window.after(200, self.process_results)

    def update_quote(
        self,
        quote: EtfMarketRow,
        candles: list[MarketCandle] | None = None,
        grain: str | None = None,
        desired_mode: str | None = None,
    ) -> None:
        theme = self.theme_getter()
        previous_date = getattr(self, "last_size_date", "")
        if quote.market_value is None or previous_date > quote.size_date:
            quote = replace(quote, market_value=getattr(self, "last_market_value", None), size_date=previous_date)
        self.last_size_date = quote.size_date
        self.last_market_value = quote.market_value
        self.previous_close = quote.previous_close
        if candles is not None:
            self.candles = candles[-self.history_limit:]
        if grain:
            self.candle_grain = grain
        if desired_mode:
            self.chart_mode = desired_mode
        if quote.price is not None:
            self.update_live_candle(quote)

        self.title_text.set(f"{quote.code}  {quote.name}")
        self.price_text.set(fmt_number(quote.price))
        self.change_text.set(
            f"{fmt_signed(quote.change)} / "
            f"{format_percent_with_limit(quote.change_percent, quote.limit_status)}"
        )
        self.change_label.configure(fg=theme.get(movement_tag(quote.change), theme["muted"]))
        self.source_text.set(
            f"來源：{quote.source}｜{self.candle_grain}"
        )
        self.detail_text.set(
            "｜".join(
                [
                    f"資產規模 {fmt_number(quote.market_value)} 億元",
                    f"開盤 {fmt_number(quote.open_price)}",
                    f"最高 {fmt_number(quote.high)}",
                    f"最低 {fmt_number(quote.low)}",
                    f"成交量 {fmt_number(quote.volume, 0)}",
                    f"成交值 {fmt_number(quote.trade_value, 0)}",
                    f"成交筆數 {fmt_number(quote.transaction, 0)}",
                    f"受益人 {fmt_number(quote.holders, 0)}",
                    f"發行人 {quote.issuer or '--'}",
                    f"標的 {quote.index_name or '--'}",
                ]
            )
        )
        self.apply_theme()
        self.window.after(self.interval * 1000, self.refresh)

    def update_live_candle(self, quote: EtfMarketRow) -> None:
        if quote.price is None:
            return
        now = datetime.now()
        if self.candle_grain.startswith("日 K"):
            label = now.strftime("%Y-%m-%d")
            open_value = quote.open_price or (
                self.candles[-1].close if self.candles else quote.price
            )
            live = MarketCandle(
                int(now.timestamp()),
                label,
                open_value,
                max(quote.high or quote.price, open_value, quote.price),
                min(quote.low or quote.price, open_value, quote.price),
                quote.price,
            )
            if self.candles and self.candles[-1].label == label:
                self.candles[-1] = live
            else:
                self.candles.append(live)
        else:
            interval_match = re.search(r"(\d+)\s*分", self.candle_grain)
            interval_minutes = int(interval_match.group(1)) if interval_match else 5
            minute = now.minute - now.minute % interval_minutes
            label = now.replace(minute=minute, second=0).strftime("%m/%d %H:%M")
            if self.candles and self.candles[-1].label == label:
                current = self.candles[-1]
                self.candles[-1] = MarketCandle(
                    current.timestamp,
                    current.label,
                    current.open,
                    max(current.high, quote.price),
                    min(current.low, quote.price),
                    quote.price,
                )
            else:
                open_value = (
                    self.candles[-1].close
                    if self.candles
                    else quote.open_price or quote.price
                )
                self.candles.append(
                    MarketCandle(
                        int(now.timestamp()),
                        label,
                        open_value,
                        max(open_value, quote.price),
                        min(open_value, quote.price),
                        quote.price,
                    )
                )
        del self.candles[:-self.history_limit]

    def draw_chart(self) -> None:
        theme = self.theme_getter()
        canvas = self.canvas
        canvas.delete("all")
        width = max(canvas.winfo_width(), 420)
        height = max(canvas.winfo_height(), 260)
        left, plot_right, top, bottom = 10, width - 76, 34, height - 32
        canvas.create_rectangle(
            left,
            top,
            plot_right,
            bottom,
            fill=theme["surface_alt"],
            outline=theme["line"],
        )
        canvas.create_text(
            left,
            16,
            text=self.candle_grain,
            fill=theme["muted"],
            anchor="w",
            font=("Microsoft JhengHei UI", 9, "bold"),
        )
        for x, period in [
            (plot_right - 104, 5),
            (plot_right - 58, 10),
            (plot_right - 8, 20),
        ]:
            canvas.create_text(
                x,
                16,
                text=f"MA{period}",
                fill=theme[f"ma{period}"],
                anchor="e",
                font=("Segoe UI", 9, "bold"),
            )
        plot_w = max(1, plot_right - left)
        max_visible = max(20, min(self.history_limit, int(plot_w / 8)))
        draw_candlestick_plot(
            canvas,
            theme,
            self.candles[-max_visible:],
            self.previous_close,
            left,
            top,
            plot_right,
            bottom,
        )


class TaiwanStockDetailWindow(EtfDetailWindow):
    def __init__(
        self,
        parent: tk.Tk,
        code: str,
        initial: SecurityQuote,
        interval: int,
        timeout: int,
        retries: int,
        theme_getter,
    ) -> None:
        self.security_symbol = initial.symbol
        super().__init__(
            parent=parent,
            initial=security_quote_to_market_row(code, initial),
            interval=interval,
            timeout=timeout,
            retries=retries,
            verify_ssl=False,
            theme_getter=theme_getter,
        )

    def fetch_worker(self) -> None:
        try:
            quote = fetch_taiwan_security_quote(
                self.code,
                "",
                self.timeout,
                self.retries,
            )
            self.security_symbol = quote.symbol
            desired_mode = chart_mode_for_time()
            candles: list[MarketCandle] | None = None
            grain: str | None = None
            if desired_mode != self.chart_mode:
                try:
                    candles, grain = fetch_yahoo_candles(
                        self.security_symbol,
                        self.timeout,
                        self.retries,
                        self.history_limit,
                        prefer_intraday=desired_mode == "intraday",
                    )
                except RuntimeError:
                    candles = []
                    grain = (
                        "5 分 K（即時建立）"
                        if desired_mode == "intraday"
                        else "日 K（即時建立）"
                    )
            self.queue.put(
                (
                    "data",
                    (
                        security_quote_to_market_row(self.code, quote),
                        candles,
                        grain,
                        desired_mode,
                    ),
                )
            )
        except Exception as exc:
            self.queue.put(("error", exc))

    def update_quote(
        self,
        quote: EtfMarketRow,
        candles: list[MarketCandle] | None = None,
        grain: str | None = None,
        desired_mode: str | None = None,
    ) -> None:
        super().update_quote(quote, candles, grain, desired_mode)
        self.detail_text.set(
            "｜".join(
                [
                    f"開盤 {fmt_number(quote.open_price)}",
                    f"最高 {fmt_number(quote.high)}",
                    f"最低 {fmt_number(quote.low)}",
                    f"昨收 {fmt_number(quote.previous_close)}",
                    f"成交量 {fmt_number(quote.volume, 0)}",
                ]
            )
        )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="啟動股票動態視窗介面。")
    parser.add_argument("-i", "--interval", type=int, default=10, help="更新間隔秒數，預設 10。")
    parser.add_argument("--source", choices=["auto", "twse", "yahoo"], default="auto", help="資料來源。")
    parser.add_argument("--timeout", type=positive_int, default=15, help="網路逾時秒數，預設 15。")
    parser.add_argument("--retries", type=int, default=2, help="連線失敗時重試次數，預設 2。")
    parser.add_argument("--history", type=int, default=80, help="K 線圖保留資料點數，預設 80。")
    parser.add_argument("--no-etf", action="store_true", help="不顯示 ETF 資料。")
    parser.add_argument("--verify-ssl", action="store_true", help="強制驗證 TWSE SSL 憑證。")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")

    args = parse_args(argv)
    root = tk.Tk()
    StockDynamicApp(
        root=root,
        interval=max(1, args.interval),
        source=args.source,
        timeout=args.timeout,
        retries=max(0, args.retries),
        include_etfs=not args.no_etf,
        verify_ssl=args.verify_ssl,
        history_limit=max(2, args.history),
    )
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
