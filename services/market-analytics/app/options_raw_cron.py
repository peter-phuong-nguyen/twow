import logging
import argparse
import re
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from pymongo import MongoClient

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


def _extract_snapshot_records(underlying_symbol: str, payload: dict) -> list[dict]:
    records: list[dict] = []
    snapshots = payload.get("snapshots")

    if isinstance(snapshots, dict):
        for option_symbol, option_snapshot in snapshots.items():
            if isinstance(option_snapshot, dict):
                record = dict(option_snapshot)
            else:
                record = {"value": option_snapshot}

            record["underlying_symbol"] = underlying_symbol
            record["option_symbol"] = option_symbol
            records.append(record)

    return records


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
    collection = database[collection_name]

    dropped_count = _cleanup_old_collections(database, int(settings.options_cron_cleanup_retention_days))
    if dropped_count:
        LOGGER.info("Cleanup complete. Dropped %s old raw_options collections.", dropped_count)

    symbols = symbols_override or _parse_symbols(settings.options_cron_symbols)
    occ_symbols = [symbol for symbol in symbols if _is_occ_symbol(symbol)]
    non_occ_symbols = [symbol for symbol in symbols if symbol not in occ_symbols]

    if non_occ_symbols:
        LOGGER.warning(
            "Skipping non-OCC symbols for time-and-sales API: %s",
            ",".join(non_occ_symbols),
        )

    if not occ_symbols:
        LOGGER.error("No OCC symbols configured. Use options_cron_symbols with OCC values. Skipping run.")
        mongo_client.close()
        return

    headers = {
        "APCA-API-KEY-ID": settings.apca_api_key_id,
        "APCA-API-SECRET-KEY": settings.apca_api_secret_key,
        "Accept": "application/json",
    }

    inserted_total = 0
    interval_minutes = max(1, int(settings.options_cron_interval_minutes))
    end_edt = now_edt.replace(second=0, microsecond=0)
    start_edt = end_edt - timedelta(minutes=interval_minutes)
    start_utc = start_edt.astimezone(UTC).isoformat().replace("+00:00", "Z")
    end_utc = end_edt.astimezone(UTC).isoformat().replace("+00:00", "Z")

    with httpx.Client(
        base_url=settings.options_time_sales_base_url,
        timeout=20.0,
        headers=headers,
    ) as client:
        page_token: str | None = None
        page_count = 0
        max_pages = max(1, int(settings.options_cron_max_pages))

        while True:
            page_count += 1
            params = {
                "symbols": ",".join(occ_symbols),
                "start": start_utc,
                "end": end_utc,
                "limit": max(1, int(settings.options_cron_trade_limit)),
            }
            if page_token:
                params["page_token"] = page_token

            try:
                response = client.get(settings.options_time_sales_path, params=params)
                if response.status_code >= 400:
                    LOGGER.error(
                        "Alpaca options time-and-sales request failed (%s): %s",
                        response.status_code,
                        response.text,
                    )
                    break

                try:
                    payload = response.json()
                except ValueError:
                    fallback_url = f"{settings.alpaca_data_base_url.rstrip('/')}{settings.options_time_sales_path}"
                    LOGGER.warning(
                        "Time-and-sales response was not JSON from %s; retrying via %s",
                        settings.options_time_sales_base_url,
                        settings.alpaca_data_base_url,
                    )
                    fallback_response = client.get(fallback_url, params=params)
                    if fallback_response.status_code >= 400:
                        LOGGER.error(
                            "Fallback Alpaca data request failed (%s): %s",
                            fallback_response.status_code,
                            fallback_response.text,
                        )
                        break
                    try:
                        payload = fallback_response.json()
                    except ValueError:
                        LOGGER.error(
                            "Fallback response was not JSON. Body prefix: %s",
                            fallback_response.text[:300],
                        )
                        break

                trades_by_symbol = payload.get("trades") or {}
                records: list[dict] = []
                fetched_at = datetime.now(EDT_TZ)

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
                    result = collection.insert_many(records, ordered=False)
                    inserted = len(result.inserted_ids)
                    inserted_total += inserted
                    LOGGER.info(
                        "Inserted %s time-and-sales records into %s (page %s)",
                        inserted,
                        collection_name,
                        page_count,
                    )
                else:
                    LOGGER.info("No time-and-sales records returned for current minute window.")

                page_token = payload.get("next_page_token")
                if not page_token:
                    break
                if page_count >= max_pages:
                    LOGGER.warning("Reached max page limit (%s); stopping pagination.", max_pages)
                    break
            except Exception as error:
                LOGGER.exception("Failed processing time-and-sales page %s: %s", page_count, error)
                break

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
        "MongoDB: %s / DB: %s / OCC Symbols: %s / Time-and-sales URL: %s%s",
        settings.mongodb_uri,
        settings.mongodb_database,
        settings.options_cron_symbols,
        settings.options_time_sales_base_url,
        settings.options_time_sales_path,
    )

    scheduler.start()


if __name__ == "__main__":
    main()
