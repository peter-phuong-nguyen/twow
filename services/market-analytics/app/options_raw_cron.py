import logging
import argparse
import asyncio
import json
import re
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
import msgpack
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from pymongo import MongoClient
from pymongo.errors import BulkWriteError, CollectionInvalid

import websockets
from websockets.client import WebSocketClientProtocol

from .settings import get_settings

LOGGER = logging.getLogger("options-raw-cron")
EDT_TZ = ZoneInfo("America/New_York")
OCC_SYMBOL_RE = re.compile(r"^([A-Z0-9]+)(\d{6})([CP])(\d{8})$")


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


def _collection_name_for_now() -> str:
    now_edt = datetime.now(EDT_TZ)
    return f"raw_options_{now_edt.strftime('%Y_%m_%d')}"


def _is_within_market_window(now_edt: datetime) -> bool:
    start = time(hour=8, minute=0)
    end = time(hour=17, minute=0)
    current = now_edt.time().replace(second=0, microsecond=0)
    return start <= current <= end


def _parse_symbols(raw_symbols: str) -> list[str]:
    symbols = [symbol.strip().upper() for symbol in raw_symbols.split(",")]
    return [symbol for symbol in symbols if symbol]


def _normalize_underlying_symbols(symbols: list[str]) -> list[str]:
    normalized: set[str] = set()
    for raw_symbol in symbols:
        value = str(raw_symbol or "").strip().upper()
        if not value:
            continue

        if _is_occ_symbol(value):
            underlying = _underlying_from_occ_symbol(value)
            if underlying:
                normalized.add(underlying)
            continue

        normalized.add(value)

    return sorted(normalized)


def _is_occ_symbol(symbol: str) -> bool:
    return bool(OCC_SYMBOL_RE.match(symbol.strip().upper()))


def _underlying_from_occ_symbol(symbol: str) -> str:
    match = OCC_SYMBOL_RE.match(symbol)
    if not match:
        return ""
    return match.group(1)


def _cleanup_old_collections(database, retention_days: int) -> int:
    if retention_days < 0:
        return 0

    cutoff_date = datetime.now(EDT_TZ).date() - timedelta(days=retention_days)
    dropped = 0
    for name in database.list_collection_names():
        if not name.startswith("raw_options_"):
            continue

        suffix = name.replace("raw_options_", "", 1)
        try:
            date_value = datetime.strptime(suffix, "%Y_%m_%d").date()
        except ValueError:
            continue

        if date_value < cutoff_date:
            database.drop_collection(name)
            dropped += 1
            LOGGER.info("Dropped old raw options collection: %s", name)

    return dropped


def _insert_records_ignore_duplicates(collection, records: list[dict]) -> int:
    try:
        result = collection.insert_many(records, ordered=False)
        return len(result.inserted_ids)
    except BulkWriteError as error:
        details = error.details or {}
        write_errors = details.get("writeErrors") or []
        non_duplicate = [entry for entry in write_errors if int(entry.get("code", 0)) != 11000]

        if non_duplicate:
            raise

        duplicate_count = len(write_errors)
        inserted_count = int(details.get("nInserted", 0))
        LOGGER.info(
            "Skipped %s duplicate raw option records in this batch; inserted %s new records.",
            duplicate_count,
            inserted_count,
        )
        return inserted_count


def _extract_snapshot_records(underlying_symbol: str, payload: dict) -> list[dict]:
    records: list[dict] = []
    snapshots = payload.get("snapshots") if isinstance(payload, dict) else None

    # Some providers return snapshots under a top-level "snapshots" key,
    # others return a direct symbol->snapshot map.
    if not isinstance(snapshots, dict) and isinstance(payload, dict):
        snapshots = payload

    if isinstance(snapshots, dict):
        for option_symbol, option_snapshot in snapshots.items():
            if not _is_occ_symbol(str(option_symbol)):
                continue

            if isinstance(option_snapshot, dict):
                record = dict(option_snapshot)
            else:
                record = {"value": option_snapshot}

            normalized_symbol = str(option_symbol).upper()
            record["underlying_symbol"] = underlying_symbol or _underlying_from_occ_symbol(normalized_symbol)
            record["option_symbol"] = normalized_symbol
            records.append(record)

    return records


def _build_raw_option_record(
    *,
    option_symbol: str,
    underlying_symbol: str,
    latest_quote: dict,
    latest_trade: dict,
    fetched_at: datetime,
    source: str,
) -> dict:
    quote_ts = str(latest_quote.get("t") or "")
    trade_ts = str(latest_trade.get("t") or "")
    dedupe_id = f"{option_symbol}|{quote_ts}|{trade_ts}|{fetched_at.strftime('%Y%m%d%H%M')}"
    return {
        "_id": dedupe_id,
        "underlying_symbol": underlying_symbol,
        "option_symbol": option_symbol,
        "latestQuote": latest_quote,
        "latestTrade": latest_trade,
        "minuteBar": {},
        "dailyBar": {},
        "fetched_at": fetched_at,
        "source": source,
    }


def _normalize_pull_mode(mode: str) -> str:
    value = str(mode or "").strip().lower()
    if value in {"websocket", "snapshot"}:
        return value
    if value in {"rest", "poll", "pull"}:
        return "snapshot"
    return "websocket"


def _normalize_stream_feed(feed: str) -> str:
    value = str(feed or "").strip().lower()
    if value in {"indicative", "opra"}:
        return value
    return "indicative"


def _should_use_websocket(mode: str) -> bool:
    return _normalize_pull_mode(mode) == "websocket"


def _decode_stream_payload(raw_payload: object) -> object:
    if isinstance(raw_payload, bytes):
        try:
            return msgpack.unpackb(raw_payload, raw=False)
        except Exception:
            try:
                return json.loads(raw_payload.decode("utf-8"))
            except Exception:
                return None

    if isinstance(raw_payload, str):
        try:
            return json.loads(raw_payload)
        except json.JSONDecodeError:
            return None

    return raw_payload


def _iter_stream_events(raw_payload: object) -> list[dict]:
    decoded = _decode_stream_payload(raw_payload)
    if isinstance(decoded, dict):
        return [decoded]
    if isinstance(decoded, list):
        return [item for item in decoded if isinstance(item, dict)]
    return []


async def _ws_send_msgpack(ws: WebSocketClientProtocol, payload: dict) -> None:
    await ws.send(msgpack.packb(payload, use_bin_type=True))


async def _capture_options_stream_records(
    *,
    stream_url: str,
    key_id: str,
    secret_key: str,
    stream_feed: str,
    symbols: list[str],
    underlying_symbols: list[str],
    capture_seconds: int,
) -> list[dict]:
    occ_symbols = [symbol for symbol in symbols if _is_occ_symbol(symbol)]
    occ_filter = set(occ_symbols)
    underlying_filter = set(underlying_symbols)

    if not occ_symbols:
        occ_symbols = _discover_stream_symbols_via_snapshot_chain(
            headers={
                "APCA-API-KEY-ID": key_id,
                "APCA-API-SECRET-KEY": secret_key,
                "Accept": "application/json",
            },
            symbols=symbols,
            underlying_symbols=underlying_symbols,
            options_time_sales_base_url="https://data.alpaca.markets",
            options_time_sales_path="/v1beta1/options/snapshots",
            options_cron_max_pages=10,
            options_cron_trade_limit=1000,
        )
        occ_filter = set(occ_symbols)
        if not occ_symbols:
            LOGGER.warning(
                "WebSocket mode could not resolve option contracts; using snapshot pull for this run instead."
            )
            return []

    subscribe_payload = {
        "action": "subscribe",
        "quotes": occ_symbols,
        "trades": occ_symbols,
    }

    option_state: dict[str, dict[str, dict]] = {}
    run_until = datetime.now(UTC) + timedelta(seconds=max(5, capture_seconds))

    async with websockets.connect(
        stream_url,
        extra_headers={
            "Content-Type": "application/msgpack",
            "APCA-API-KEY-ID": key_id,
            "APCA-API-SECRET-KEY": secret_key,
        },
        ping_interval=20,
        ping_timeout=20,
        close_timeout=5,
        max_queue=10000,
    ) as ws:
        await _ws_send_msgpack(
            ws,
            {
                "action": "auth",
                "key": key_id,
                "secret": secret_key,
            },
        )
        await _ws_send_msgpack(ws, subscribe_payload)

        while datetime.now(UTC) < run_until:
            seconds_left = max(0.1, (run_until - datetime.now(UTC)).total_seconds())
            try:
                raw_message = await asyncio.wait_for(ws.recv(), timeout=seconds_left)
            except TimeoutError:
                break

            for event in _iter_stream_events(str(raw_message)):
                event_type = str(event.get("T") or "").strip().lower()
                if event_type not in {"q", "t"}:
                    continue

                option_symbol = str(event.get("S") or "").strip().upper()
                if not _is_occ_symbol(option_symbol):
                    continue

                if occ_filter and option_symbol not in occ_filter:
                    continue

                underlying = _underlying_from_occ_symbol(option_symbol)
                if not occ_filter and underlying_filter and underlying not in underlying_filter:
                    continue

                per_symbol = option_state.setdefault(option_symbol, {"latestQuote": {}, "latestTrade": {}})
                if event_type == "q":
                    per_symbol["latestQuote"] = {
                        "t": event.get("t"),
                        "bp": event.get("bp"),
                        "ap": event.get("ap"),
                        "bx": event.get("bx"),
                        "ax": event.get("ax"),
                    }
                else:
                    per_symbol["latestTrade"] = {
                        "t": event.get("t"),
                        "p": event.get("p"),
                        "s": event.get("s"),
                        "x": event.get("x"),
                        "c": event.get("c"),
                    }

    fetched_at = datetime.now(EDT_TZ)
    records: list[dict] = []
    for option_symbol, state in option_state.items():
        latest_quote = state.get("latestQuote") if isinstance(state.get("latestQuote"), dict) else {}
        latest_trade = state.get("latestTrade") if isinstance(state.get("latestTrade"), dict) else {}
        if not latest_quote and not latest_trade:
            continue

        records.append(
            _build_raw_option_record(
                option_symbol=option_symbol,
                underlying_symbol=_underlying_from_occ_symbol(option_symbol),
                latest_quote=latest_quote,
                latest_trade=latest_trade,
                fetched_at=fetched_at,
                source="alpaca_stream",
            )
        )

    return records


def _fetch_and_store_options_raw_data_via_rest(
    *,
    collection,
    collection_name: str,
    headers: dict[str, str],
    symbols: list[str],
    underlying_symbols: list[str],
    now_edt: datetime,
    options_time_sales_base_url: str,
    options_time_sales_path: str,
    options_cron_max_pages: int,
    options_cron_trade_limit: int,
    options_cron_interval_minutes: int,
) -> int:
    inserted_total = 0
    interval_minutes = max(1, int(options_cron_interval_minutes))
    end_edt = now_edt.replace(second=0, microsecond=0)
    start_edt = end_edt - timedelta(minutes=interval_minutes)
    start_utc = start_edt.astimezone(UTC).isoformat().replace("+00:00", "Z")
    end_utc = end_edt.astimezone(UTC).isoformat().replace("+00:00", "Z")

    with httpx.Client(
        base_url=options_time_sales_base_url,
        timeout=20.0,
        headers=headers,
    ) as client:
        use_snapshots_endpoint = "snapshot" in options_time_sales_path.lower()
        max_pages = max(1, int(options_cron_max_pages))
        per_request_limit = max(1, min(1000, int(options_cron_trade_limit)))

        if use_snapshots_endpoint:
            for underlying_symbol in underlying_symbols:
                page_token: str | None = None
                page_count = 0

                while True:
                    page_count += 1
                    params: dict[str, str | int] = {
                        "limit": per_request_limit,
                    }
                    if page_token:
                        params["page_token"] = page_token

                    try:
                        response = client.get(f"{options_time_sales_path.rstrip('/')}/{underlying_symbol}", params=params)
                        if response.status_code >= 400:
                            LOGGER.error(
                                "Alpaca snapshot request failed for %s (%s): %s",
                                underlying_symbol,
                                response.status_code,
                                response.text,
                            )
                            break

                        payload = response.json()
                        records: list[dict] = []
                        fetched_at = datetime.now(EDT_TZ)

                        snapshot_records = _extract_snapshot_records(underlying_symbol, payload)
                        for snapshot in snapshot_records:
                            option_symbol = str(snapshot.get("option_symbol") or "").upper()
                            latest_quote = snapshot.get("latestQuote") if isinstance(snapshot.get("latestQuote"), dict) else {}
                            latest_trade = snapshot.get("latestTrade") if isinstance(snapshot.get("latestTrade"), dict) else {}
                            minute_bar = snapshot.get("minuteBar") if isinstance(snapshot.get("minuteBar"), dict) else {}
                            daily_bar = snapshot.get("dailyBar") if isinstance(snapshot.get("dailyBar"), dict) else {}
                            quote_ts = str(latest_quote.get("t") or "")
                            trade_ts = str(latest_trade.get("t") or "")
                            dedupe_id = f"{option_symbol}|{quote_ts}|{trade_ts}|{fetched_at.strftime('%Y%m%d%H%M')}"

                            records.append(
                                {
                                    "_id": dedupe_id,
                                    "underlying_symbol": str(snapshot.get("underlying_symbol") or underlying_symbol),
                                    "option_symbol": option_symbol,
                                    "latestQuote": latest_quote,
                                    "latestTrade": latest_trade,
                                    "minuteBar": minute_bar,
                                    "dailyBar": daily_bar,
                                    "fetched_at": fetched_at,
                                    "source": "alpaca_snapshot",
                                }
                            )

                        if records:
                            inserted = _insert_records_ignore_duplicates(collection, records)
                            inserted_total += inserted
                            LOGGER.info(
                                "Inserted %s raw option records into %s (%s page %s)",
                                inserted,
                                collection_name,
                                underlying_symbol,
                                page_count,
                            )
                        else:
                            LOGGER.info("No snapshot records returned for %s (page %s).", underlying_symbol, page_count)

                        page_token = payload.get("next_page_token") if isinstance(payload, dict) else None
                        if not page_token:
                            break
                        if page_count >= max_pages:
                            LOGGER.warning("Reached max page limit (%s) for %s; stopping pagination.", max_pages, underlying_symbol)
                            break
                    except Exception as error:
                        LOGGER.exception("Failed processing snapshot %s page %s: %s", underlying_symbol, page_count, error)
                        break
        else:
            occ_symbols = [symbol for symbol in symbols if _is_occ_symbol(symbol)]
            if not occ_symbols:
                LOGGER.error("No OCC symbols configured for trades endpoint. Set options_cron_symbols with OCC values or use snapshot pull mode.")
                return inserted_total

            page_token = None
            page_count = 0

            while True:
                page_count += 1
                params = {
                    "symbols": ",".join(occ_symbols),
                    "start": start_utc,
                    "end": end_utc,
                    "limit": per_request_limit,
                }
                if page_token:
                    params["page_token"] = page_token

                try:
                    response = client.get(options_time_sales_path, params=params)
                    if response.status_code >= 400:
                        LOGGER.error(
                            "Alpaca trades request failed (%s): %s",
                            response.status_code,
                            response.text,
                        )
                        break

                    payload = response.json()
                    records: list[dict] = []
                    fetched_at = datetime.now(EDT_TZ)
                    trades_by_symbol = payload.get("trades") or {}

                    if isinstance(trades_by_symbol, dict):
                        for option_symbol, trades in trades_by_symbol.items():
                            if not isinstance(trades, list):
                                continue
                            for trade in trades:
                                if not isinstance(trade, dict):
                                    continue

                                trade_timestamp = str(trade.get("t") or "")
                                trade_price = trade.get("p")
                                trade_size = trade.get("s")
                                trade_exchange = str(trade.get("x") or "")
                                dedupe_id = f"{option_symbol}|{trade_timestamp}|{trade_price}|{trade_size}|{trade_exchange}"

                                records.append(
                                    {
                                        "_id": dedupe_id,
                                        "underlying_symbol": _underlying_from_occ_symbol(str(option_symbol).upper()),
                                        "option_symbol": str(option_symbol).upper(),
                                        "latestTrade": trade,
                                        "fetched_at": fetched_at,
                                        "source": "alpaca_time_sales",
                                        "window_start": start_utc,
                                        "window_end": end_utc,
                                    }
                                )

                    if records:
                        inserted = _insert_records_ignore_duplicates(collection, records)
                        inserted_total += inserted
                        LOGGER.info(
                            "Inserted %s raw option records into %s (page %s)",
                            inserted,
                            collection_name,
                            page_count,
                        )

                    page_token = payload.get("next_page_token") if isinstance(payload, dict) else None
                    if not page_token:
                        break
                    if page_count >= max_pages:
                        LOGGER.warning("Reached max page limit (%s); stopping pagination.", max_pages)
                        break
                except Exception as error:
                    LOGGER.exception("Failed processing trades page %s: %s", page_count, error)
                    break

    return inserted_total


def _discover_stream_symbols_via_snapshot_chain(
    *,
    headers: dict[str, str],
    symbols: list[str],
    underlying_symbols: list[str],
    options_time_sales_base_url: str,
    options_time_sales_path: str,
    options_cron_max_pages: int,
    options_cron_trade_limit: int,
) -> list[str]:
    discovered: set[str] = set()
    max_pages = max(1, int(options_cron_max_pages))
    per_request_limit = max(1, min(1000, int(options_cron_trade_limit)))

    with httpx.Client(
        base_url=options_time_sales_base_url,
        timeout=20.0,
        headers=headers,
    ) as client:
        use_snapshots_endpoint = "snapshot" in options_time_sales_path.lower()

        if use_snapshots_endpoint:
            for underlying_symbol in underlying_symbols:
                page_token: str | None = None
                page_count = 0

                while True:
                    page_count += 1
                    params: dict[str, str | int] = {
                        "limit": per_request_limit,
                    }
                    if page_token:
                        params["page_token"] = page_token

                    response = client.get(f"{options_time_sales_path.rstrip('/')}/{underlying_symbol}", params=params)
                    if response.status_code >= 400:
                        LOGGER.error(
                            "Option symbol discovery failed for %s (%s): %s",
                            underlying_symbol,
                            response.status_code,
                            response.text,
                        )
                        break

                    payload = response.json()
                    for snapshot in _extract_snapshot_records(underlying_symbol, payload):
                        option_symbol = str(snapshot.get("option_symbol") or "").upper()
                        if option_symbol:
                            discovered.add(option_symbol)

                    page_token = payload.get("next_page_token") if isinstance(payload, dict) else None
                    if not page_token or page_count >= max_pages:
                        break
        else:
            discovered.update(symbol for symbol in symbols if _is_occ_symbol(symbol))

    return sorted(discovered)


def fetch_and_store_options_raw_data(symbols_override: list[str] | None = None) -> None:
    settings = get_settings()

    now_edt = datetime.now(EDT_TZ)
    if not _is_within_market_window(now_edt):
        LOGGER.info("Skipping run outside of market window (8:00-17:00 EDT).")
        return

    if not settings.apca_api_key_id or not settings.apca_api_secret_key:
        LOGGER.error("Alpaca credentials missing. Skipping options raw data fetch.")
        return

    collection_name = _collection_name_for_now()

    mongo_client = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)
    database = mongo_client[settings.mongodb_database]

    try:
        if collection_name not in database.list_collection_names():
            database.create_collection(collection_name)
    except CollectionInvalid:
        pass

    collection = database[collection_name]

    dropped_count = _cleanup_old_collections(database, int(settings.options_cron_cleanup_retention_days))
    if dropped_count:
        LOGGER.info("Cleanup complete. Dropped %s old raw_options collections.", dropped_count)

    symbols = symbols_override or _parse_symbols(settings.options_cron_symbols)
    underlying_symbols = _normalize_underlying_symbols(symbols)

    if not underlying_symbols:
        LOGGER.error("No symbols configured. Set options_cron_symbols and try again.")
        mongo_client.close()
        return

    headers = {
        "APCA-API-KEY-ID": settings.apca_api_key_id,
        "APCA-API-SECRET-KEY": settings.apca_api_secret_key,
        "Accept": "application/json",
    }

    inserted_total = 0
    pull_mode = _normalize_pull_mode(settings.options_data_pull_mode)
    if pull_mode == "websocket":
        try:
            capture_seconds = max(5, int(settings.options_stream_capture_seconds))
            stream_feed = _normalize_stream_feed(settings.options_stream_feed)
            stream_url = str(settings.options_stream_url or "").strip() or f"wss://stream.data.alpaca.markets/v1beta1/{stream_feed}"
            records = asyncio.run(
                _capture_options_stream_records(
                    stream_url=stream_url,
                    key_id=settings.apca_api_key_id,
                    secret_key=settings.apca_api_secret_key,
                    stream_feed=stream_feed,
                    symbols=symbols,
                    underlying_symbols=underlying_symbols,
                    capture_seconds=capture_seconds,
                )
            )
            if records:
                inserted_total += _insert_records_ignore_duplicates(collection, records)
                LOGGER.info(
                    "Inserted %s raw option records into %s via websocket capture (%ss, feed=%s)",
                    len(records),
                    collection_name,
                    capture_seconds,
                    stream_feed,
                )
            else:
                LOGGER.warning("WebSocket capture returned no records; falling back to snapshot pull for this run.")
                inserted_total += _fetch_and_store_options_raw_data_via_rest(
                    collection=collection,
                    collection_name=collection_name,
                    headers=headers,
                    symbols=symbols,
                    underlying_symbols=underlying_symbols,
                    now_edt=now_edt,
                    options_time_sales_base_url=settings.options_time_sales_base_url,
                    options_time_sales_path=settings.options_time_sales_path,
                    options_cron_max_pages=settings.options_cron_max_pages,
                    options_cron_trade_limit=settings.options_cron_trade_limit,
                    options_cron_interval_minutes=settings.options_cron_interval_minutes,
                )
        except Exception as error:
            LOGGER.exception("WebSocket pull failed (%s). Falling back to snapshot pull.", error)
            inserted_total += _fetch_and_store_options_raw_data_via_rest(
                collection=collection,
                collection_name=collection_name,
                headers=headers,
                symbols=symbols,
                underlying_symbols=underlying_symbols,
                now_edt=now_edt,
                options_time_sales_base_url=settings.options_time_sales_base_url,
                options_time_sales_path=settings.options_time_sales_path,
                options_cron_max_pages=settings.options_cron_max_pages,
                options_cron_trade_limit=settings.options_cron_trade_limit,
                options_cron_interval_minutes=settings.options_cron_interval_minutes,
            )
    elif pull_mode == "snapshot":
        inserted_total += _fetch_and_store_options_raw_data_via_rest(
            collection=collection,
            collection_name=collection_name,
            headers=headers,
            symbols=symbols,
            underlying_symbols=underlying_symbols,
            now_edt=now_edt,
            options_time_sales_base_url=settings.options_time_sales_base_url,
            options_time_sales_path=settings.options_time_sales_path,
            options_cron_max_pages=settings.options_cron_max_pages,
            options_cron_trade_limit=settings.options_cron_trade_limit,
            options_cron_interval_minutes=settings.options_cron_interval_minutes,
        )
    else:
        LOGGER.warning("Unknown options_data_pull_mode=%s; defaulting to snapshot pull.", settings.options_data_pull_mode)
        inserted_total += _fetch_and_store_options_raw_data_via_rest(
            collection=collection,
            collection_name=collection_name,
            headers=headers,
            symbols=symbols,
            underlying_symbols=underlying_symbols,
            now_edt=now_edt,
            options_time_sales_base_url=settings.options_time_sales_base_url,
            options_time_sales_path=settings.options_time_sales_path,
            options_cron_max_pages=settings.options_cron_max_pages,
            options_cron_trade_limit=settings.options_cron_trade_limit,
            options_cron_interval_minutes=settings.options_cron_interval_minutes,
        )

    mongo_client.close()
    LOGGER.info("Run complete. Inserted %s records into %s", inserted_total, collection_name)


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch Alpaca options raw data and store in MongoDB.")
    parser.add_argument("--once", action="store_true", help="Run one fetch immediately and exit.")
    args = parser.parse_args()

    _setup_logging()
    settings = get_settings()

    if args.once:
        LOGGER.info("Running one-shot options raw fetch.")
        fetch_and_store_options_raw_data()
        return

    interval_minutes = max(1, int(settings.options_cron_interval_minutes))

    scheduler = BlockingScheduler(timezone=EDT_TZ)
    scheduler.add_job(
        fetch_and_store_options_raw_data,
        trigger=CronTrigger(minute=f"*/{interval_minutes}", timezone=EDT_TZ),
        id="options_raw_data_fetch",
        replace_existing=True,
    )

    LOGGER.info(
        "Options raw cron started. Running every %s minute(s); active window 8:00-17:00 EDT.",
        interval_minutes,
    )
    LOGGER.info(
        "MongoDB: %s / DB: %s / Symbols: %s / Raw options URL: %s%s",
        settings.mongodb_uri,
        settings.mongodb_database,
        settings.options_cron_symbols,
        settings.options_time_sales_base_url,
        settings.options_time_sales_path,
    )

    scheduler.start()


if __name__ == "__main__":
    main()
