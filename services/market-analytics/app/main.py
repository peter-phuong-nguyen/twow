import asyncio
import math
import random
import re
import statistics
from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

import httpx
import yfinance as yf
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pymongo import MongoClient

from .models import (
    LatestQuote,
    MarketFundamentalsResponse,
    MarketSeriesResponse,
    MetricGroup,
    MetricItem,
    RawOptionItem,
    RawOptionSymbolsResponse,
    RawOptionsListResponse,
    OptionsFlowItem,
    OptionsFlowPoint,
    OptionsFlowResponse,
    OptionsFlowSummary,
    SeriesPoint,
)
from .settings import get_settings

app = FastAPI(title="market-analytics", version="0.1.0")
settings = get_settings()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_FUNDAMENTALS_CACHE: dict[str, tuple[datetime, list[MetricGroup]]] = {}
_FUNDAMENTALS_CACHE_TTL_SECONDS = 300
_EDT_TZ = ZoneInfo("America/New_York")
_OCC_SYMBOL_RE = re.compile(r"^([A-Z0-9]+)(\d{6})([CP])(\d{8})$")


def _has_alpaca_credentials() -> bool:
    return bool(settings.apca_api_key_id and settings.apca_api_secret_key)


def _alpaca_headers() -> dict[str, str]:
    if not _has_alpaca_credentials():
        raise HTTPException(status_code=500, detail="Alpaca credentials are not configured.")

    return {
        "APCA-API-KEY-ID": settings.apca_api_key_id,
        "APCA-API-SECRET-KEY": settings.apca_api_secret_key,
        "Accept": "application/json",
    }


def _build_paths(asset_type: str) -> tuple[str, str]:
    if asset_type == "stock":
        return "/v2/stocks/bars", "/v2/stocks/quotes/latest"

    return "/v1beta1/options/bars", "/v1beta1/options/quotes/latest"


def _extract_bars(payload: dict, symbol: str) -> list[SeriesPoint]:
    bars = payload.get("bars", {}).get(symbol, [])
    return [
        SeriesPoint(
            time=bar["t"],
            open=bar["o"],
            high=bar["h"],
            low=bar["l"],
            close=bar["c"],
            volume=bar.get("v", 0),
            trades=bar.get("n", 0),
            vwap=bar.get("vw", bar["c"]),
        )
        for bar in bars
    ]


def _extract_quote(payload: dict, symbol: str) -> LatestQuote | None:
    quote = payload.get("quotes", {}).get(symbol)
    if not quote:
        return None

    return LatestQuote(
        bid_price=quote["bp"],
        bid_size=quote["bs"],
        bid_exchange=quote["bx"],
        ask_price=quote["ap"],
        ask_size=quote["as"],
        ask_exchange=quote["ax"],
        timestamp=quote["t"],
    )


def _extract_snapshot(payload: dict, symbol: str) -> dict | None:
    snapshot = payload.get(symbol)
    if not snapshot:
        return None

    return snapshot


def _extract_error_detail(response: httpx.Response) -> str:
    if response.headers.get("content-type", "").startswith("application/json"):
        payload = response.json()
        return payload.get("message") or payload.get("detail") or "Alpaca request failed."

    return response.text or "Alpaca request failed."


def _safe_div(numerator: float, denominator: float) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator


def _format_number(value: float, decimals: int = 2) -> str:
    return f"{value:,.{decimals}f}"


def _format_signed(value: float, decimals: int = 2, suffix: str = "") -> str:
    sign = "+" if value >= 0 else ""
    return f"{sign}{value:.{decimals}f}{suffix}"


def _format_compact(value: float | int | None, decimals: int = 2) -> str | None:
    if value is None:
        return None

    abs_value = abs(float(value))
    units = [(1_000_000_000_000, "T"), (1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")]
    for divisor, suffix in units:
        if abs_value >= divisor:
            return f"{value / divisor:.{decimals}f}{suffix}"

    if abs_value >= 1:
        return f"{value:.{decimals}f}"

    return f"{value:.4f}"


def _format_pct_from_ratio(value: float | None, decimals: int = 2) -> str | None:
    if value is None:
        return None
    return f"{value * 100:.{decimals}f}%"


def _format_date_from_unix(value: int | float | None) -> str | None:
    if not value:
        return None
    try:
        dt = datetime.fromtimestamp(float(value), tz=UTC)
    except (TypeError, ValueError, OSError):
        return None
    return dt.strftime("%b %d, %Y")


def _raw_collection_name_for_date(date_value: str | None) -> str:
    if date_value:
        try:
            parsed = datetime.strptime(date_value, "%Y-%m-%d")
        except ValueError as error:
            raise HTTPException(status_code=400, detail="date must use YYYY-MM-DD format") from error
    else:
        parsed = datetime.now(_EDT_TZ)

    return f"raw_options_{parsed.strftime('%Y_%m_%d')}"


def _raw_underlying_from_symbol(value: str) -> str:
    text = str(value or "").strip().upper()
    if not text:
        return ""

    match = _OCC_SYMBOL_RE.match(text)
    if match:
        return str(match.group(1) or "")

    return text


def _serialize_raw_option_item(doc: dict) -> RawOptionItem:
    latest_quote = doc.get("latestQuote") or {}
    latest_trade = doc.get("latestTrade") or {}
    minute_bar = doc.get("minuteBar") or {}
    daily_bar = doc.get("dailyBar") or {}
    fetched_at = doc.get("fetched_at")
    if isinstance(fetched_at, datetime):
        fetched_at_text = fetched_at.isoformat()
    else:
        fetched_at_text = str(fetched_at or "")

    return RawOptionItem(
        option_symbol=str(doc.get("option_symbol") or ""),
        underlying_symbol=str(doc.get("underlying_symbol") or ""),
        fetched_at=fetched_at_text,
        quote_timestamp=latest_quote.get("t"),
        trade_timestamp=latest_trade.get("t"),
        bid_price=_to_float(latest_quote.get("bp")),
        ask_price=_to_float(latest_quote.get("ap")),
        last_price=_to_float(latest_trade.get("p")),
        trade_size=int(latest_trade.get("s")) if latest_trade.get("s") is not None else None,
        minute_close=_to_float(minute_bar.get("c")),
        day_close=_to_float(daily_bar.get("c")),
        minute_timestamp=minute_bar.get("t"),
        day_timestamp=daily_bar.get("t"),
    )


def _to_float(value: object) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator in (None, 0):
        return None
    return numerator / denominator


def _statement_quarter_pair(statement: object, row_candidates: list[str]) -> tuple[float | None, float | None]:
    if statement is None:
        return (None, None)

    empty = getattr(statement, "empty", True)
    if empty:
        return (None, None)

    index = getattr(statement, "index", None)
    columns = list(getattr(statement, "columns", []))
    if index is None or len(columns) < 1:
        return (None, None)

    sorted_columns = sorted(columns, reverse=True)
    current_col = sorted_columns[0]
    prev_col = sorted_columns[1] if len(sorted_columns) > 1 else None

    for row in row_candidates:
        if row not in index:
            continue
        current_val = _to_float(statement.at[row, current_col])
        prev_val = _to_float(statement.at[row, prev_col]) if prev_col is not None else None
        return (current_val, prev_val)

    return (None, None)


def _metric_with_compare(label: str, value_text: str | None, current: float | None, previous: float | None) -> MetricItem:
    trend: Literal["up", "down"] | None = None
    diff_text: str | None = None
    if current is not None and previous is not None and current != previous:
        trend = "up" if current > previous else "down"
        pct = _pct_change(current, previous)
        if pct is not None:
            diff_text = f"({_format_signed(pct)}%)"

    return _metric(label, value_text or "-", trend, diff_text)


def _days_until_text(target: datetime | None) -> str | None:
    if not target:
        return None
    days = (target.date() - datetime.now(UTC).date()).days
    if days > 0:
        return f"{days} days"
    if days < 0:
        return f"{abs(days)} days ago"
    return "Today"


def _groups_have_real_values(groups: list[MetricGroup]) -> bool:
    for group in groups:
        for item in group.items:
            if item.value and item.value != "-":
                return True
    return False


def _option_expiration_bucket(dte: int) -> Literal["0dte", "short", "long"]:
    if dte <= 0:
        return "0dte"
    if dte <= 30:
        return "short"
    return "long"


def _premium_bucket(notional: float) -> Literal["100k", "500k", "1m"]:
    if notional >= 1_000_000:
        return "1m"
    if notional >= 500_000:
        return "500k"
    return "100k"


def _premium_bucket_label(bucket: Literal["100k", "500k", "1m"]) -> str:
    labels = {
        "100k": "$100K+",
        "500k": "$500K+",
        "1m": "$1M+",
    }
    return labels[bucket]


def _format_notional_text(value: float) -> str:
    if value >= 1_000_000:
        return f"${value / 1_000_000:.2f}M"
    if value >= 1_000:
        return f"${value / 1_000:.2f}K"
    return f"${value:.2f}"


def _flow_window_minutes(window: str) -> int:
    mapping = {"1D": 390, "1W": 1_950, "1M": 8_580}
    return mapping.get(window.upper(), 390)


def _passes_flow_filters(
    item: OptionsFlowItem,
    expiration_filter: Literal["all", "0dte", "short", "long"],
    premium_filter: Literal["all", "100k", "500k", "1m"],
    flow_filter: Literal["all", "block", "sweep"],
) -> bool:
    if expiration_filter != "all" and _option_expiration_bucket(item.dte) != expiration_filter:
        return False

    if premium_filter != "all":
        minimums = {"100k": 100_000, "500k": 500_000, "1m": 1_000_000}
        if item.notional < minimums[premium_filter]:
            return False

    if flow_filter != "all" and item.trade_type != flow_filter:
        return False

    return True


def _generate_options_flow_items(symbol: str, spot: float, window: str) -> list[OptionsFlowItem]:
    rng = random.Random(f"{symbol}:{window}:{int(spot * 100)}")
    window_minutes = _flow_window_minutes(window)
    now = datetime.now(UTC)
    strike_step = 5 if spot < 250 else 10
    base_strike = round(spot / strike_step) * strike_step
    cadence = max(6, window_minutes // 24)
    items: list[OptionsFlowItem] = []

    for index in range(24):
        minutes_ago = min(window_minutes - 1, index * cadence + rng.randint(0, max(2, cadence // 2)))
        timestamp = now - timedelta(minutes=minutes_ago)
        dte = rng.choices([0, 3, 7, 14, 21, 30, 45, 60, 90], weights=[3, 4, 4, 4, 3, 3, 2, 2, 1], k=1)[0]
        side = rng.choices(["call", "put"], weights=[0.62, 0.38], k=1)[0]
        strike = max(1.0, base_strike + rng.choice([-3, -2, -1, 0, 1, 2, 3]) * strike_step)
        expiration_date = (now + timedelta(days=dte)).strftime("%b %d, %Y")

        intrinsic = max(0.25, abs(spot - strike) * 0.08)
        time_value = max(0.65, spot * 0.0045 + dte * 0.025)
        premium = round((intrinsic + time_value) * rng.uniform(0.75, 1.25), 2)
        size = rng.choices([10, 25, 50, 75, 100, 150, 200, 300], weights=[1, 2, 3, 2, 3, 2, 2, 1], k=1)[0]
        notional = round(premium * size * 100, 2)

        trade_type = "block" if notional >= 500_000 or size >= 150 else "sweep"
        if trade_type == "sweep" and rng.random() > 0.45:
            trade_type = "block"

        if side == "call":
            if rng.random() < 0.58:
                aggression = "buying"
                bid = round(max(0.1, premium * rng.uniform(0.89, 0.96)), 2)
                ask = round(max(bid + 0.05, premium * rng.uniform(1.03, 1.16)), 2)
                price = round(ask * rng.uniform(1.00, 1.06), 2)
            elif rng.random() < 0.85:
                aggression = "selling"
                ask = round(max(0.1, premium * rng.uniform(1.02, 1.10)), 2)
                bid = round(max(0.05, premium * rng.uniform(0.84, 0.93)), 2)
                price = round(max(0.05, bid * rng.uniform(0.92, 0.99)), 2)
            else:
                aggression = "mixed"
                bid = round(max(0.1, premium * rng.uniform(0.90, 0.97)), 2)
                ask = round(max(bid + 0.05, premium * rng.uniform(1.02, 1.11)), 2)
                price = round((bid + ask) / 2, 2)
        else:
            if rng.random() < 0.52:
                aggression = "buying"
                bid = round(max(0.1, premium * rng.uniform(0.86, 0.94)), 2)
                ask = round(max(bid + 0.05, premium * rng.uniform(1.03, 1.15)), 2)
                price = round(ask * rng.uniform(0.99, 1.05), 2)
            elif rng.random() < 0.84:
                aggression = "selling"
                ask = round(max(0.1, premium * rng.uniform(1.03, 1.11)), 2)
                bid = round(max(0.05, premium * rng.uniform(0.82, 0.92)), 2)
                price = round(max(0.05, bid * rng.uniform(0.90, 0.98)), 2)
            else:
                aggression = "mixed"
                bid = round(max(0.1, premium * rng.uniform(0.89, 0.96)), 2)
                ask = round(max(bid + 0.05, premium * rng.uniform(1.02, 1.12)), 2)
                price = round((bid + ask) / 2, 2)

        sentiment = "neutral"
        if side == "call" and aggression == "buying":
            sentiment = "bullish"
        elif side == "put" and aggression == "selling":
            sentiment = "bullish"
        elif side == "call" and aggression == "selling":
            sentiment = "bearish"
        elif side == "put" and aggression == "buying":
            sentiment = "bearish"

        items.append(
            OptionsFlowItem(
                time=timestamp.isoformat(),
                contract=f"{symbol.upper()} {expiration_date} {strike:.0f}{'C' if side == 'call' else 'P'}",
                side=side,
                trade_type=trade_type,
                aggression=aggression,
                expiration=expiration_date,
                dte=dte,
                strike=strike,
                premium=premium,
                premium_text=_format_notional_text(premium),
                notional=notional,
                notional_text=_format_notional_text(notional),
                size=size,
                price=price,
                bid=bid,
                ask=ask,
                spot=spot,
                sentiment=sentiment,
                premium_bucket=_premium_bucket(notional),
            )
        )

    items.sort(key=lambda item: item.time)
    return items


def _build_options_flow_response(
    symbol: str,
    spot: float,
    window: str,
    expiration_filter: Literal["all", "0dte", "short", "long"],
    premium_filter: Literal["all", "100k", "500k", "1m"],
    flow_filter: Literal["all", "block", "sweep"],
) -> OptionsFlowResponse:
    generated_items = _generate_options_flow_items(symbol, spot, window)
    filtered_items = [
        item
        for item in generated_items
        if _passes_flow_filters(item, expiration_filter, premium_filter, flow_filter)
    ]

    chart_buckets: dict[str, dict[str, float]] = {}
    total_notional = 0.0
    bullish_notional = 0.0
    bearish_notional = 0.0
    call_notional = 0.0
    put_notional = 0.0
    block_trades = 0
    sweep_trades = 0

    for item in filtered_items:
        total_notional += item.notional
        if item.sentiment == "bullish":
            bullish_notional += item.notional
        elif item.sentiment == "bearish":
            bearish_notional += item.notional

        if item.side == "call":
            call_notional += item.notional
        else:
            put_notional += item.notional

        if item.trade_type == "block":
            block_trades += 1
        else:
            sweep_trades += 1

        bucket_time = datetime.fromisoformat(item.time).strftime("%H:%M")
        bucket = chart_buckets.setdefault(bucket_time, {"notional": 0.0, "block_notional": 0.0, "sweep_notional": 0.0})
        bucket["notional"] += item.notional
        bucket[f"{item.trade_type}_notional"] += item.notional

    chart_points = [
        OptionsFlowPoint(
            time=time_label,
            notional=values["notional"],
            block_notional=values["block_notional"],
            sweep_notional=values["sweep_notional"],
        )
        for time_label, values in sorted(chart_buckets.items())
    ]

    summary = OptionsFlowSummary(
        total_trades=len(filtered_items),
        block_trades=block_trades,
        sweep_trades=sweep_trades,
        total_notional=round(total_notional, 2),
        bullish_notional=round(bullish_notional, 2),
        bearish_notional=round(bearish_notional, 2),
        call_notional=round(call_notional, 2),
        put_notional=round(put_notional, 2),
    )

    return OptionsFlowResponse(
        symbol=symbol,
        underlying_price=round(spot, 2),
        window=window,
        expiration_filter=expiration_filter,
        premium_filter=premium_filter,
        flow_filter=flow_filter,
        updated_at=datetime.now(UTC).isoformat(),
        summary=summary,
        items=filtered_items,
        chart_points=chart_points,
    )


def _build_yfinance_fundamental_groups(symbol: str, mode: Literal["basic", "advanced"]) -> list[MetricGroup] | None:
    try:
        ticker = yf.Ticker(symbol)
        info = ticker.info or {}
    except Exception:
        ticker = yf.Ticker(symbol)
        info = {}

    try:
        income_q = ticker.quarterly_income_stmt
    except Exception:
        income_q = None

    try:
        balance_q = ticker.quarterly_balance_sheet
    except Exception:
        balance_q = None

    try:
        cashflow_q = ticker.quarterly_cashflow
    except Exception:
        cashflow_q = None

    overview_items: list[MetricItem] = []
    valuation_items: list[MetricItem] = []
    earnings_items: list[MetricItem] = []

    shares_outstanding = _to_float(info.get("sharesOutstanding"))
    price = _to_float(info.get("currentPrice") or info.get("regularMarketPrice"))
    market_cap = _to_float(info.get("marketCap"))

    revenue_q_cur, revenue_q_prev = _statement_quarter_pair(income_q, ["Total Revenue"])
    income_q_cur, income_q_prev = _statement_quarter_pair(income_q, ["Net Income", "Net Income Common Stockholders"])
    eps_q_cur, eps_q_prev = _statement_quarter_pair(income_q, ["Diluted EPS", "Basic EPS"])
    ebitda_q_cur, ebitda_q_prev = _statement_quarter_pair(income_q, ["EBITDA"])
    equity_q_cur, equity_q_prev = _statement_quarter_pair(balance_q, ["Stockholders Equity", "Common Stock Equity"])
    cash_q_cur, cash_q_prev = _statement_quarter_pair(balance_q, ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"])
    total_debt_q_cur, total_debt_q_prev = _statement_quarter_pair(balance_q, ["Total Debt"])
    lt_debt_q_cur, lt_debt_q_prev = _statement_quarter_pair(balance_q, ["Long Term Debt"])
    current_assets_cur, current_assets_prev = _statement_quarter_pair(balance_q, ["Current Assets"])
    current_liab_cur, current_liab_prev = _statement_quarter_pair(balance_q, ["Current Liabilities"])
    fcf_q_cur, fcf_q_prev = _statement_quarter_pair(cashflow_q, ["Free Cash Flow"])

    book_per_share_cur = _safe_ratio(equity_q_cur, shares_outstanding)
    book_per_share_prev = _safe_ratio(equity_q_prev, shares_outstanding)
    cash_per_share_cur = _safe_ratio(cash_q_cur, shares_outstanding)
    cash_per_share_prev = _safe_ratio(cash_q_prev, shares_outstanding)

    quick_ratio_cur = _safe_ratio(cash_q_cur, current_liab_cur)
    quick_ratio_prev = _safe_ratio(cash_q_prev, current_liab_prev)
    current_ratio_cur = _safe_ratio(current_assets_cur, current_liab_cur)
    current_ratio_prev = _safe_ratio(current_assets_prev, current_liab_prev)
    debt_to_equity_cur = _safe_ratio(total_debt_q_cur, equity_q_cur)
    debt_to_equity_prev = _safe_ratio(total_debt_q_prev, equity_q_prev)
    lt_debt_to_equity_cur = _safe_ratio(lt_debt_q_cur, equity_q_cur)
    lt_debt_to_equity_prev = _safe_ratio(lt_debt_q_prev, equity_q_prev)

    revenue_ttm = _to_float(info.get("totalRevenue"))
    price_to_sales = _safe_ratio(market_cap, revenue_ttm)
    price_to_book = _safe_ratio(price, _to_float(info.get("bookValue")))
    price_to_cash = _safe_ratio(price, cash_per_share_cur)
    price_to_fcf = _safe_ratio(market_cap, _to_float(info.get("freeCashflow")))
    ev_to_ebitda = _safe_ratio(_to_float(info.get("enterpriseValue")), _to_float(info.get("ebitda")))
    ev_to_sales = _safe_ratio(_to_float(info.get("enterpriseValue")), revenue_ttm)

    earnings_timestamp = _to_float(info.get("earningsTimestamp") or info.get("earningsTimestampStart"))
    next_earnings_dt = datetime.fromtimestamp(earnings_timestamp, tz=UTC) if earnings_timestamp else None

    dividend_rate = _to_float(info.get("dividendRate"))
    dividend_yield = _to_float(info.get("dividendYield"))
    if dividend_yield is not None and dividend_yield > 1:
        dividend_yield = dividend_yield / 100.0
    dividend_text = None
    if dividend_rate is not None and dividend_yield is not None:
        dividend_text = f"{dividend_rate:.2f} ({dividend_yield * 100:.2f}%)"
    elif dividend_rate is not None:
        dividend_text = f"{dividend_rate:.2f}"

    overview_items.extend([
        _metric_with_compare("Market Cap", _format_compact(market_cap, 2), market_cap, None),
        _metric_with_compare("Enterprise Value", _format_compact(_to_float(info.get("enterpriseValue")), 2), _to_float(info.get("enterpriseValue")), None),
        _metric_with_compare("Income", _format_compact(income_q_cur, 2), income_q_cur, income_q_prev),
        _metric_with_compare("Sales", _format_compact(revenue_q_cur, 2), revenue_q_cur, revenue_q_prev),
        _metric_with_compare("Book/Share", _format_number(book_per_share_cur) if book_per_share_cur is not None else None, book_per_share_cur, book_per_share_prev),
        _metric_with_compare("Cash/Share", _format_number(cash_per_share_cur) if cash_per_share_cur is not None else None, cash_per_share_cur, cash_per_share_prev),
        _metric_with_compare("Dividend Est.", dividend_text, dividend_rate, None),
        _metric_with_compare("Dividend TTM", f"{_to_float(info.get('trailingAnnualDividendRate')):.2f} ({(_to_float(info.get('trailingAnnualDividendYield')) or 0) * 100:.2f}%)" if _to_float(info.get("trailingAnnualDividendRate")) is not None else None, _to_float(info.get("trailingAnnualDividendRate")), None),
        _metric_with_compare("Ex-Dividend Date", _format_date_from_unix(_to_float(info.get("exDividendDate"))), None, None),
        _metric_with_compare("Dividend Gr. 3/5Y", f"{(_to_float(info.get('dividendRate')) or 0) * 100:.2f}% {(_to_float(info.get('fiveYearAvgDividendYield')) or 0):.2f}%" if _to_float(info.get("dividendRate")) is not None else None, _to_float(info.get("dividendRate")), None),
        _metric_with_compare("Payout Ratio", _format_pct_from_ratio(_to_float(info.get("payoutRatio"))), _to_float(info.get("payoutRatio")), None),
        _metric_with_compare("Employees", f"{int(info.get('fullTimeEmployees'))}" if info.get("fullTimeEmployees") is not None else None, _to_float(info.get("fullTimeEmployees")), None),
        _metric_with_compare("IPO Date", _format_date_from_unix(_to_float(info.get("firstTradeDateEpochUtc"))), None, None),
    ])

    valuation_items.extend([
        _metric_with_compare("P/E Ratio", _format_number(_to_float(info.get("trailingPE"))) if _to_float(info.get("trailingPE")) is not None else None, _to_float(info.get("trailingPE")), None),
        _metric_with_compare("Forward P/E", _format_number(_to_float(info.get("forwardPE"))) if _to_float(info.get("forwardPE")) is not None else None, _to_float(info.get("forwardPE")), _to_float(info.get("trailingPE"))),
        _metric_with_compare("PEG Ratio", _format_number(_to_float(info.get("pegRatio"))) if _to_float(info.get("pegRatio")) is not None else None, _to_float(info.get("pegRatio")), None),
        _metric_with_compare("Price/Sales", _format_number(price_to_sales) if price_to_sales is not None else None, price_to_sales, None),
        _metric_with_compare("Price/Book", _format_number(price_to_book) if price_to_book is not None else None, price_to_book, None),
        _metric_with_compare("Price/Cash", _format_number(price_to_cash) if price_to_cash is not None else None, price_to_cash, None),
        _metric_with_compare("Price/FCF", _format_number(price_to_fcf) if price_to_fcf is not None else None, fcf_q_cur, fcf_q_prev),
        _metric_with_compare("EV/EBITDA", _format_number(ev_to_ebitda) if ev_to_ebitda is not None else None, ev_to_ebitda, None),
        _metric_with_compare("EV/Sales", _format_number(ev_to_sales) if ev_to_sales is not None else None, ev_to_sales, None),
        _metric_with_compare("Quick Ratio", _format_number(quick_ratio_cur) if quick_ratio_cur is not None else None, quick_ratio_cur, quick_ratio_prev),
        _metric_with_compare("Current Ratio", _format_number(current_ratio_cur) if current_ratio_cur is not None else None, current_ratio_cur, current_ratio_prev),
        _metric_with_compare("Debt/Equity", _format_number(debt_to_equity_cur) if debt_to_equity_cur is not None else None, debt_to_equity_cur, debt_to_equity_prev),
        _metric_with_compare("LT Debt/Equity", _format_number(lt_debt_to_equity_cur) if lt_debt_to_equity_cur is not None else None, lt_debt_to_equity_cur, lt_debt_to_equity_prev),
    ])

    eps_this_year = _to_float(info.get("epsCurrentYear"))
    eps_next_year = _to_float(info.get("forwardEps"))
    earnings_growth = _to_float(info.get("earningsGrowth"))
    revenue_growth = _to_float(info.get("revenueGrowth"))
    q_eps_growth = _pct_change(eps_q_cur, eps_q_prev) if eps_q_cur is not None and eps_q_prev is not None else None
    q_sales_growth = _pct_change(revenue_q_cur, revenue_q_prev) if revenue_q_cur is not None and revenue_q_prev is not None else None

    earnings_items.extend([
        _metric_with_compare("EPS (TTM)", _format_number(_to_float(info.get("trailingEps"))) if _to_float(info.get("trailingEps")) is not None else None, _to_float(info.get("trailingEps")), None),
        _metric_with_compare("EPS Next Year", _format_number(eps_next_year) if eps_next_year is not None else None, eps_next_year, eps_this_year),
        _metric_with_compare("EPS Next Quarter", _format_number(eps_q_cur) if eps_q_cur is not None else None, eps_q_cur, eps_q_prev),
        _metric_with_compare("EPS This Year", _format_number(eps_this_year) if eps_this_year is not None else None, eps_this_year, _to_float(info.get("trailingEps"))),
        _metric_with_compare("EPS Next 5Y", _format_pct_from_ratio(earnings_growth), earnings_growth, None),
        _metric_with_compare("EPS Past 5Y", _format_pct_from_ratio(_to_float(info.get("earningsQuarterlyGrowth"))), _to_float(info.get("earningsQuarterlyGrowth")), None),
        _metric_with_compare("Sales Past 5Y", _format_pct_from_ratio(_to_float(info.get("revenueQuarterlyGrowth"))), _to_float(info.get("revenueQuarterlyGrowth")), None),
        _metric_with_compare("EPS Y/Y TTM", _format_pct_from_ratio(earnings_growth), earnings_growth, None),
        _metric_with_compare("Sales Y/Y TTM", _format_pct_from_ratio(revenue_growth), revenue_growth, None),
        _metric_with_compare("EPS Q/Q", _format_number(q_eps_growth) + "%" if q_eps_growth is not None else None, eps_q_cur, eps_q_prev),
        _metric_with_compare("Sales Q/Q", _format_number(q_sales_growth) + "%" if q_sales_growth is not None else None, revenue_q_cur, revenue_q_prev),
        _metric_with_compare("Next Earnings", next_earnings_dt.strftime("%b %d %H:%M UTC") if next_earnings_dt else None, None, None),
        _metric_with_compare("Earning In", _days_until_text(next_earnings_dt), None, None),
    ])

    if mode == "basic":
        overview_labels = {"Market Cap", "Income", "Free Cash Flow", "Sales", "Cash/Share", "Dividend Est.", "Ex-Dividend Date", "Employees", "Next Earnings"}
        valuation_labels = {"P/E Ratio", "Forward P/E", "PEG Ratio", "Price/Sales", "Price/Cash", "Price/FCF", "Quick Ratio", "Current Ratio", "Debt/Equity", "LT Debt/Equity"}
        earnings_labels = {"EPS Y/Y TTM", "Sales Y/Y TTM", "EPS Q/Q", "Sales Q/Q", "Earning In"}
        overview_items = [item for item in overview_items if item.label in overview_labels]
        valuation_items = [item for item in valuation_items if item.label in valuation_labels]
        earnings_items = [item for item in earnings_items if item.label in earnings_labels]

    return [
        MetricGroup(title="Overview", tone="blue", items=overview_items),
        MetricGroup(title="Valuation", tone="green", items=valuation_items),
        MetricGroup(title="Earnings", tone="amber", items=earnings_items),
    ]


def _pct_change(current: float, baseline: float) -> float | None:
    ratio = _safe_div(current - baseline, baseline)
    if ratio is None:
        return None
    return ratio * 100


def _simple_moving_average(values: list[float], period: int) -> float | None:
    if len(values) < period:
        return None
    window = values[-period:]
    return sum(window) / period


def _daily_returns(values: list[float]) -> list[float]:
    returns: list[float] = []
    for index in range(1, len(values)):
        prev = values[index - 1]
        cur = values[index]
        if prev == 0:
            continue
        returns.append((cur - prev) / prev)
    return returns


def _annualized_volatility(values: list[float], period: int) -> float | None:
    if len(values) < period + 1:
        return None
    recent = values[-(period + 1):]
    returns = _daily_returns(recent)
    if len(returns) < 2:
        return None
    return statistics.pstdev(returns) * math.sqrt(252) * 100


def _rsi(values: list[float], period: int = 14) -> float | None:
    if len(values) < period + 1:
        return None

    gains = 0.0
    losses = 0.0
    for index in range(-period, 0):
        change = values[index] - values[index - 1]
        if change >= 0:
            gains += change
        else:
            losses += abs(change)

    avg_gain = gains / period
    avg_loss = losses / period

    if avg_loss == 0:
        return 100.0

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def _atr(points: list[SeriesPoint], period: int = 14) -> float | None:
    if len(points) < period + 1:
        return None

    true_ranges: list[float] = []
    for index in range(1, len(points)):
        point = points[index]
        prev_close = points[index - 1].close
        tr = max(
            point.high - point.low,
            abs(point.high - prev_close),
            abs(point.low - prev_close),
        )
        true_ranges.append(tr)

    if len(true_ranges) < period:
        return None

    recent = true_ranges[-period:]
    return sum(recent) / period


def _max_drawdown(values: list[float]) -> float | None:
    if not values:
        return None

    peak = values[0]
    worst = 0.0
    for value in values:
        peak = max(peak, value)
        drawdown = _safe_div(value - peak, peak)
        if drawdown is None:
            continue
        worst = min(worst, drawdown)

    return worst * 100


def _return_pct(values: list[float], periods_back: int) -> float | None:
    if len(values) <= periods_back:
        return None
    baseline = values[-periods_back - 1]
    current = values[-1]
    return _pct_change(current, baseline)


def _metric(label: str, value: str, trend: Literal["up", "down"] | None = None, diff_text: str | None = None) -> MetricItem:
    return MetricItem(label=label, value=value, trend=trend, diff_text=diff_text)


def _build_demo_series(asset_type: str, symbol: str, timeframe: str, limit: int, currency: str | None) -> MarketSeriesResponse:
    end_time = datetime.now(UTC).replace(second=0, microsecond=0)
    base_price = 214.25 if asset_type == "stock" else 12.4
    points: list[SeriesPoint] = []

    for index in range(limit):
        timestamp = end_time - timedelta(minutes=limit - index - 1)
        drift = index * (0.08 if asset_type == "stock" else 0.03)
        swing = ((index % 6) - 2) * (0.17 if asset_type == "stock" else 0.09)
        open_price = round(base_price + drift + swing, 2)
        close_price = round(open_price + (0.11 if index % 2 == 0 else -0.06), 2)
        high_price = round(max(open_price, close_price) + 0.22, 2)
        low_price = round(min(open_price, close_price) - 0.18, 2)
        volume = 1800 + index * 37 if asset_type == "stock" else 120 + index * 4
        trades = 95 + index if asset_type == "stock" else 16 + (index % 8)
        vwap = round((open_price + close_price + high_price + low_price) / 4, 2)

        points.append(
            SeriesPoint(
                time=timestamp.isoformat().replace("+00:00", "Z"),
                open=open_price,
                high=high_price,
                low=low_price,
                close=close_price,
                volume=volume,
                trades=trades,
                vwap=vwap,
            )
        )

    latest_close = points[-1].close if points else base_price
    latest_quote = LatestQuote(
        bid_price=round(latest_close - 0.04, 2),
        bid_size=10 if asset_type == "stock" else 4,
        bid_exchange="D",
        ask_price=round(latest_close + 0.04, 2),
        ask_size=12 if asset_type == "stock" else 5,
        ask_exchange="D",
        timestamp=end_time.isoformat().replace("+00:00", "Z"),
    )

    return MarketSeriesResponse(
        asset_type=asset_type,
        symbol=symbol,
        timeframe=timeframe,
        currency=currency,
        latest_quote=latest_quote,
        points=points,
    )


@app.get("/health")
async def health() -> dict[str, str]:
    return {
        "service": "market-analytics",
        "status": "ok",
    }


@app.get("/v1/market/series", response_model=MarketSeriesResponse)
async def market_series(
    asset_type: Literal["stock", "option"] = Query(default="stock"),
    symbol: str = Query(min_length=1),
    timeframe: str = Query(default=settings.default_timeframe),
    limit: int = Query(default=settings.default_limit, ge=1, le=1000),
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    feed: str | None = Query(default=None),
    currency: str | None = Query(default="USD"),
) -> MarketSeriesResponse:
    if settings.demo_mode and not _has_alpaca_credentials():
        return _build_demo_series(asset_type, symbol, timeframe, limit, currency)

    bars_path, quotes_path = _build_paths(asset_type)

    bars_params = {
        "symbols": symbol,
        "timeframe": timeframe,
        "limit": str(limit),
        "sort": "asc",
    }

    if start:
        bars_params["start"] = start
    if end:
        bars_params["end"] = end
    if currency and asset_type == "stock":
        bars_params["currency"] = currency
    if feed and asset_type == "stock":
        bars_params["feed"] = feed

    quote_params = {"symbols": symbol}
    if feed:
        quote_params["feed"] = feed
    if currency and asset_type == "stock":
        quote_params["currency"] = currency

    async with httpx.AsyncClient(
        base_url=settings.alpaca_data_base_url,
        timeout=10.0,
        headers=_alpaca_headers(),
    ) as client:
        bars_payload, quote_payload = await asyncio.gather(
            client.get(bars_path, params=bars_params),
            client.get(quotes_path, params=quote_params),
        )

    if bars_payload.status_code >= 400:
        raise HTTPException(status_code=bars_payload.status_code, detail=_extract_error_detail(bars_payload))
    if quote_payload.status_code >= 400:
        raise HTTPException(status_code=quote_payload.status_code, detail=_extract_error_detail(quote_payload))

    bars_json = bars_payload.json()
    quote_json = quote_payload.json()

    points = _extract_bars(bars_json, symbol)
    latest_quote = _extract_quote(quote_json, symbol)

    return MarketSeriesResponse(
        asset_type=asset_type,
        symbol=symbol,
        timeframe=timeframe,
        currency=bars_json.get("currency") or currency,
        latest_quote=latest_quote,
        points=points,
    )


@app.get("/v1/market/options-flow", response_model=OptionsFlowResponse)
async def market_options_flow(
    symbol: str = Query(min_length=1),
    window: Literal["1D", "1W", "1M"] = Query(default="1D"),
    expiration_filter: Literal["all", "0dte", "short", "long"] = Query(default="all"),
    premium_filter: Literal["all", "100k", "500k", "1m"] = Query(default="100k"),
    flow_filter: Literal["all", "block", "sweep"] = Query(default="all"),
    feed: str | None = Query(default=None),
    currency: str | None = Query(default="USD"),
) -> OptionsFlowResponse:
    upper_symbol = symbol.upper()
    spot = 100.0

    try:
        underlying = await market_series(
            asset_type="stock",
            symbol=upper_symbol,
            timeframe="1Day",
            limit=5,
            feed=feed,
            currency=currency,
        )
        if underlying.latest_quote:
            spot = underlying.latest_quote.ask_price or underlying.latest_quote.bid_price or spot
        elif underlying.points:
            spot = underlying.points[-1].close
    except Exception:
        pass

    return _build_options_flow_response(
        symbol=upper_symbol,
        spot=spot,
        window=window,
        expiration_filter=expiration_filter,
        premium_filter=premium_filter,
        flow_filter=flow_filter,
    )


@app.get("/v1/market/fundamentals", response_model=MarketFundamentalsResponse)
async def market_fundamentals(
    symbol: str = Query(min_length=1),
    feed: str | None = Query(default=None),
    currency: str | None = Query(default="USD"),
    mode: Literal["basic", "advanced"] = Query(default="advanced"),
) -> MarketFundamentalsResponse:
    upper_symbol = symbol.upper()
    cache_key = f"{upper_symbol}:{mode}"
    cached = _FUNDAMENTALS_CACHE.get(cache_key)
    now = datetime.now(UTC)

    if cached and (now - cached[0]).total_seconds() <= _FUNDAMENTALS_CACHE_TTL_SECONDS:
        groups = cached[1]
        return MarketFundamentalsResponse(
            symbol=upper_symbol,
            total_metrics=sum(len(group.items) for group in groups),
            groups=groups,
        )

    try:
        yf_groups = await asyncio.to_thread(_build_yfinance_fundamental_groups, upper_symbol, mode)
    except Exception:
        yf_groups = None

    if yf_groups and _groups_have_real_values(yf_groups):
        _FUNDAMENTALS_CACHE[cache_key] = (now, yf_groups)

    if not yf_groups and cached:
        groups = cached[1]
        return MarketFundamentalsResponse(
            symbol=upper_symbol,
            total_metrics=sum(len(group.items) for group in groups),
            groups=groups,
        )

    if not yf_groups or not _groups_have_real_values(yf_groups):
        raise HTTPException(status_code=503, detail=f"Fundamentals source unavailable for {upper_symbol}; yfinance returned no usable data.")

    return MarketFundamentalsResponse(
        symbol=upper_symbol,
        total_metrics=sum(len(group.items) for group in yf_groups),
        groups=yf_groups,
    )


@app.get("/v1/market/options-raw/symbols", response_model=RawOptionSymbolsResponse)
async def market_raw_option_symbols(
    date: str | None = Query(default=None),
) -> RawOptionSymbolsResponse:
    collection_name = _raw_collection_name_for_date(date)
    mongo = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)

    try:
        db = mongo[settings.mongodb_database]
        if collection_name not in db.list_collection_names():
            fallback = sorted(
                {
                    _raw_underlying_from_symbol(value)
                    for value in settings.options_cron_symbols.split(",")
                    if _raw_underlying_from_symbol(value)
                }
            )
            return RawOptionSymbolsResponse(collection=collection_name, symbols=fallback)

        symbols = db[collection_name].distinct("underlying_symbol")
        normalized = sorted({str(symbol).strip().upper() for symbol in symbols if str(symbol).strip()})

        if not normalized:
            option_symbols = db[collection_name].distinct("option_symbol")
            normalized = sorted(
                {
                    _raw_underlying_from_symbol(symbol)
                    for symbol in option_symbols
                    if _raw_underlying_from_symbol(symbol)
                }
            )

        return RawOptionSymbolsResponse(collection=collection_name, symbols=normalized)
    finally:
        mongo.close()


@app.get("/v1/market/options-raw", response_model=RawOptionsListResponse)
async def market_raw_options(
    symbol: str = Query(min_length=1),
    date: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> RawOptionsListResponse:
    upper_symbol = symbol.upper()
    collection_name = _raw_collection_name_for_date(date)
    mongo = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)

    try:
        db = mongo[settings.mongodb_database]
        if collection_name not in db.list_collection_names():
            return RawOptionsListResponse(
                symbol=upper_symbol,
                collection=collection_name,
                limit=limit,
                updated_at=datetime.now(UTC).isoformat(),
                items=[],
            )

        query = {
            "$or": [
                {"underlying_symbol": upper_symbol},
                {"option_symbol": {"$regex": f"^{re.escape(upper_symbol)}"}},
            ]
        }

        cursor = (
            db[collection_name]
            .find(
                query,
                {
                    "option_symbol": 1,
                    "underlying_symbol": 1,
                    "fetched_at": 1,
                    "latestQuote": 1,
                    "latestTrade": 1,
                    "minuteBar": 1,
                    "dailyBar": 1,
                },
            )
            .sort("fetched_at", -1)
            .limit(limit)
        )

        items = [_serialize_raw_option_item(document) for document in cursor]
        return RawOptionsListResponse(
            symbol=upper_symbol,
            collection=collection_name,
            limit=limit,
            updated_at=datetime.now(UTC).isoformat(),
            items=items,
        )
    finally:
        mongo.close()
