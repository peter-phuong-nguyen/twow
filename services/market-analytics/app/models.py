from typing import Literal

from pydantic import BaseModel


class SeriesPoint(BaseModel):
    time: str
    open: float
    high: float
    low: float
    close: float
    volume: int
    trades: int
    vwap: float


class LatestQuote(BaseModel):
    bid_price: float
    bid_size: int
    bid_exchange: str
    ask_price: float
    ask_size: int
    ask_exchange: str
    timestamp: str


class MarketSeriesResponse(BaseModel):
    asset_type: Literal["stock", "option"]
    symbol: str
    timeframe: str
    currency: str | None = None
    latest_quote: LatestQuote | None = None
    points: list[SeriesPoint]


class MetricItem(BaseModel):
    label: str
    value: str
    trend: Literal["up", "down"] | None = None
    diff_text: str | None = None


class MetricGroup(BaseModel):
    title: str
    tone: str
    items: list[MetricItem]


class MarketFundamentalsResponse(BaseModel):
    symbol: str
    total_metrics: int
    groups: list[MetricGroup]


class OptionsFlowItem(BaseModel):
    time: str
    contract: str
    side: Literal["call", "put"]
    trade_type: Literal["block", "sweep"]
    aggression: Literal["buying", "selling", "mixed"]
    expiration: str
    dte: int
    strike: float
    premium: float
    premium_text: str
    notional: float
    notional_text: str
    size: int
    price: float
    bid: float
    ask: float
    spot: float
    sentiment: Literal["bullish", "bearish", "neutral"]
    premium_bucket: Literal["100k", "500k", "1m"]


class OptionsFlowSummary(BaseModel):
    total_trades: int
    block_trades: int
    sweep_trades: int
    total_notional: float
    bullish_notional: float
    bearish_notional: float
    call_notional: float
    put_notional: float


class OptionsFlowPoint(BaseModel):
    time: str
    notional: float
    block_notional: float
    sweep_notional: float


class OptionsFlowResponse(BaseModel):
    symbol: str
    underlying_price: float
    window: str
    expiration_filter: str
    premium_filter: str
    flow_filter: str
    updated_at: str
    summary: OptionsFlowSummary
    items: list[OptionsFlowItem]
    chart_points: list[OptionsFlowPoint]


class RawOptionItem(BaseModel):
    option_symbol: str
    underlying_symbol: str
    fetched_at: str
    quote_timestamp: str | None = None
    trade_timestamp: str | None = None
    bid_price: float | None = None
    ask_price: float | None = None
    last_price: float | None = None
    trade_size: int | None = None
    minute_close: float | None = None
    day_close: float | None = None
    minute_timestamp: str | None = None
    day_timestamp: str | None = None


class RawOptionsListResponse(BaseModel):
    symbol: str
    collection: str
    limit: int
    updated_at: str
    items: list[RawOptionItem]


class RawOptionSymbolsResponse(BaseModel):
    collection: str
    symbols: list[str]
