import os
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=os.path.join(os.path.dirname(__file__), "../../../.env"),
        extra="ignore"
    )

    apca_api_key_id: str = ""
    apca_api_secret_key: str = ""
    alpaca_data_base_url: str = "https://data.alpaca.markets"
    options_time_sales_base_url: str = "https://data.alpaca.markets"
    options_time_sales_path: str = "/v1beta1/options/snapshots"
    options_data_pull_mode: str = "websocket"
    options_stream_feed: str = "indicative"
    options_stream_url: str = "wss://stream.data.alpaca.markets/v1beta1/indicative"
    options_stream_capture_seconds: int = 50
    market_service_port: int = 8000
    default_timeframe: str = "1Min"
    default_limit: int = 120
    demo_mode: bool = True

    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_database: str = "market_analytics"
    options_cron_symbols: str = "SPX"
    options_cron_interval_minutes: int = 1
    options_cron_trade_limit: int = 10000
    options_cron_max_pages: int = 5
    options_cron_cleanup_retention_days: int = 7
    bulk_worker_jobs_collection: str = "queued_jobs"
    bulk_worker_runs_collection: str = "queued_job_runs"
    bulk_worker_sync_seconds: int = 30
    bulk_worker_bootstrap_options_job: bool = True
    bulk_worker_bootstrap_cleanup_job: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
