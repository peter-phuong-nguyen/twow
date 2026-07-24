import logging
import argparse
from datetime import datetime, time
from zoneinfo import ZoneInfo

import httpx
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from pymongo import MongoClient

from .settings import get_settings

LOGGER = logging.getLogger("options-raw-cron")
EDT_TZ = ZoneInfo("America/New_York")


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

    symbols = symbols_override or _parse_symbols(settings.options_cron_symbols)
    if not symbols:
        LOGGER.error("No symbols configured in options_cron_symbols. Skipping run.")
        return

    collection_name = _collection_name_for_now()

    mongo_client = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)
    database = mongo_client[settings.mongodb_database]
    collection = database[collection_name]

    headers = {
        "APCA-API-KEY-ID": settings.apca_api_key_id,
        "APCA-API-SECRET-KEY": settings.apca_api_secret_key,
        "Accept": "application/json",
    }

    inserted_total = 0

    with httpx.Client(
        base_url=settings.alpaca_data_base_url,
        timeout=20.0,
        headers=headers,
    ) as client:
        for symbol in symbols:
            try:
                response = client.get(f"/v1beta1/options/snapshots/{symbol}")
                if response.status_code >= 400:
                    LOGGER.error(
                        "Alpaca options snapshot request failed for %s (%s): %s",
                        symbol,
                        response.status_code,
                        response.text,
                    )
                    continue

                payload = response.json()
                records = _extract_snapshot_records(symbol, payload)

                if not records:
                    LOGGER.info("No option snapshot records returned for %s", symbol)
                    continue

                fetched_at = datetime.now(EDT_TZ)
                for record in records:
                    record["fetched_at"] = fetched_at
                    record["source"] = "alpaca"

                result = collection.insert_many(records, ordered=False)
                inserted = len(result.inserted_ids)
                inserted_total += inserted
                LOGGER.info(
                    "Inserted %s records for %s into %s",
                    inserted,
                    symbol,
                    collection_name,
                )
            except Exception as error:
                LOGGER.exception("Failed processing symbol %s: %s", symbol, error)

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
        "MongoDB: %s / DB: %s / Symbols: %s",
        settings.mongodb_uri,
        settings.mongodb_database,
        settings.options_cron_symbols,
    )

    scheduler.start()


if __name__ == "__main__":
    main()
