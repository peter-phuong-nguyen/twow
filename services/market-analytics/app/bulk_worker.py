import argparse
import json
import logging
from datetime import datetime, time, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from bson import ObjectId
from pymongo import MongoClient, ReturnDocument

from .options_raw_cron import fetch_and_store_options_raw_data
from .settings import Settings, get_settings

LOGGER = logging.getLogger("bulk-worker")
JOB_TYPE_SCHEDULED = "scheduled"
JOB_TYPE_IMMEDIATE = "immediate"
IMMEDIATE_STATE_PENDING = "pending"
IMMEDIATE_STATE_RUNNING = "running"
IMMEDIATE_STATE_COMPLETED = "completed"
IMMEDIATE_STATE_FAILED = "failed"
def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _default_options_job(settings: Settings) -> dict[str, Any]:
    configured_symbols = [
        symbol.strip().upper()
        for symbol in settings.options_cron_symbols.split(",")
        if symbol.strip()
    ]

    return {
        "name": "options-raw-fetch-spx",
        "job_type": JOB_TYPE_SCHEDULED,
        "kind": "options_raw_fetch",
        "enabled": True,
        "run_on_startup": True,
        "timezone": "America/New_York",
        "trigger": {
            "type": "cron",
            "expression": "*/1 8-17 * * 1-5",
        },
        "payload": {
            "symbols": configured_symbols,
            "market_window_only": True,
            "market_window": {
                "timezone": "America/New_York",
                "start": "08:00",
                "end": "17:00",
                "weekdays": [1, 2, 3, 4, 5],
            },
            "startup_run_if_in_window": True,
        },
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
    }


def _default_cleanup_job(settings: Settings) -> dict[str, Any]:
    _ = settings
    return {
        "name": "cleanup-raw-options-older-than-7d",
        "job_type": JOB_TYPE_SCHEDULED,
        "kind": "delete_old_collections",
        "enabled": True,
        "run_on_startup": False,
        "timezone": "America/New_York",
        "trigger": {
            "type": "cron",
            "expression": "15 18 * * 1-5",
        },
        "payload": {
            "collection_prefix": "raw_options_",
            "retention_days": 7,
        },
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
    }


class BulkWorker:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.mongo_client = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)
        self.database = self.mongo_client[settings.mongodb_database]
        self.jobs_collection = self.database[settings.bulk_worker_jobs_collection]
        self.runs_collection = self.database[settings.bulk_worker_runs_collection]
        self.scheduler = BlockingScheduler(timezone=ZoneInfo("UTC"))
        self._job_fingerprints: dict[str, str] = {}
        self._run_on_startup_executed: set[str] = set()
        self._startup_window_run_executed: set[str] = set()

    def _parse_hhmm(self, value: str, fallback: time) -> time:
        parts = value.split(":")
        if len(parts) != 2:
            return fallback

        try:
            hour = int(parts[0])
            minute = int(parts[1])
            if hour < 0 or hour > 23 or minute < 0 or minute > 59:
                return fallback
            return time(hour=hour, minute=minute)
        except ValueError:
            return fallback

    def _is_in_market_window(self, payload: dict[str, Any]) -> bool:
        window_cfg = payload.get("market_window") if isinstance(payload.get("market_window"), dict) else {}

        timezone_name = str(window_cfg.get("timezone") or "America/New_York")
        local_now = datetime.now(ZoneInfo(timezone_name))

        weekdays_raw = window_cfg.get("weekdays")
        weekdays = weekdays_raw if isinstance(weekdays_raw, list) else [1, 2, 3, 4, 5]
        weekdays_set = {int(day) for day in weekdays if isinstance(day, int) or str(day).isdigit()}
        if local_now.isoweekday() not in weekdays_set:
            return False

        start_str = str(window_cfg.get("start") or "08:00")
        end_str = str(window_cfg.get("end") or "17:00")
        start_at = self._parse_hhmm(start_str, time(hour=8, minute=0))
        end_at = self._parse_hhmm(end_str, time(hour=17, minute=0))

        now_t = local_now.time().replace(second=0, microsecond=0)
        return start_at <= now_t <= end_at

    def _job_type(self, job_doc: dict[str, Any]) -> str:
        raw = str(job_doc.get("job_type") or JOB_TYPE_SCHEDULED).strip().lower()
        if raw not in {JOB_TYPE_SCHEDULED, JOB_TYPE_IMMEDIATE}:
            return JOB_TYPE_SCHEDULED
        return raw

    def _is_immediate_pending(self, job_doc: dict[str, Any]) -> bool:
        state = str(job_doc.get("immediate_state") or IMMEDIATE_STATE_PENDING).strip().lower()
        return state == IMMEDIATE_STATE_PENDING

    def ensure_bootstrap_jobs(self) -> None:
        default_jobs: list[dict[str, Any]] = []
        if self.settings.bulk_worker_bootstrap_options_job:
            default_jobs.append(_default_options_job(self.settings))
        if self.settings.bulk_worker_bootstrap_cleanup_job:
            default_jobs.append(_default_cleanup_job(self.settings))

        for default_job in default_jobs:
            self.jobs_collection.update_one(
                {"name": default_job["name"]},
                {
                    "$setOnInsert": {
                        "created_at": default_job["created_at"],
                    },
                    "$set": {
                        "name": default_job["name"],
                        "job_type": default_job["job_type"],
                        "kind": default_job["kind"],
                        "enabled": default_job["enabled"],
                        "timezone": default_job["timezone"],
                        "trigger": default_job["trigger"],
                        "payload": default_job["payload"],
                        "updated_at": _utc_now(),
                    },
                },
                upsert=True,
            )

    def _build_trigger(self, job_doc: dict[str, Any]):
        trigger = job_doc.get("trigger") or {}
        timezone_name = str(job_doc.get("timezone") or "America/New_York")
        tz = ZoneInfo(timezone_name)

        trigger_type = str(trigger.get("type") or "interval").lower()
        if trigger_type == "cron":
            expression = str(trigger.get("expression") or "").strip()
            if expression:
                return CronTrigger.from_crontab(expression, timezone=tz)

            # Field-based cron config in the collection.
            return CronTrigger(
                minute=trigger.get("minute", "*"),
                hour=trigger.get("hour", "*"),
                day=trigger.get("day", "*"),
                month=trigger.get("month", "*"),
                day_of_week=trigger.get("day_of_week", "*"),
                timezone=tz,
            )

        minutes = max(1, int(trigger.get("minutes", self.settings.options_cron_interval_minutes)))
        return IntervalTrigger(minutes=minutes, timezone=tz)

    def _job_fingerprint(self, job_doc: dict[str, Any]) -> str:
        relevant = {
            "job_type": self._job_type(job_doc),
            "enabled": bool(job_doc.get("enabled", True)),
            "kind": str(job_doc.get("kind") or ""),
            "timezone": str(job_doc.get("timezone") or "America/New_York"),
            "run_on_startup": bool(job_doc.get("run_on_startup", False)),
            "trigger": job_doc.get("trigger") or {},
            "payload": job_doc.get("payload") or {},
        }
        return json.dumps(relevant, sort_keys=True, default=str)

    def _run_market_window_startup_jobs(self, docs: list[dict[str, Any]]) -> None:
        for doc in docs:
            if self._job_type(doc) != JOB_TYPE_SCHEDULED:
                continue

            payload = doc.get("payload") if isinstance(doc.get("payload"), dict) else {}
            if not bool(payload.get("market_window_only", False)):
                continue

            if not bool(payload.get("startup_run_if_in_window", False)):
                continue

            job_id = str(doc["_id"])
            if job_id in self._startup_window_run_executed:
                continue

            self._startup_window_run_executed.add(job_id)
            if self._is_in_market_window(payload):
                LOGGER.info(
                    "Startup catch-up: running scheduled job '%s' because current time is in market window.",
                    doc.get("name"),
                )
                self.run_job(job_id)

    def _handle_options_raw_fetch(self, payload: dict[str, Any]) -> None:
        symbols = payload.get("symbols") if isinstance(payload.get("symbols"), list) else None
        normalized_symbols = [str(symbol).strip().upper() for symbol in (symbols or []) if str(symbol).strip()]
        fetch_and_store_options_raw_data(symbols_override=normalized_symbols or None)

    def _handle_delete_old_collections(self, payload: dict[str, Any]) -> None:
        prefix = str(payload.get("collection_prefix") or "raw_options_")
        retention_days = max(1, int(payload.get("retention_days", 7)))
        timezone_name = str(payload.get("timezone") or "America/New_York")
        now_local = datetime.now(ZoneInfo(timezone_name)).date()

        deleted: list[str] = []
        for collection_name in self.database.list_collection_names():
            if not collection_name.startswith(prefix):
                continue

            date_fragment = collection_name.removeprefix(prefix)
            try:
                collection_date = datetime.strptime(date_fragment, "%Y_%m_%d").date()
            except ValueError:
                continue

            age_days = (now_local - collection_date).days
            if age_days > retention_days:
                self.database.drop_collection(collection_name)
                deleted.append(collection_name)

        LOGGER.info(
            "Cleanup complete. Deleted %s collection(s) older than %s day(s) with prefix '%s'.",
            len(deleted),
            retention_days,
            prefix,
        )

    def _handle_noop(self, payload: dict[str, Any]) -> None:
        LOGGER.info("NOOP job payload: %s", payload)

    def _handler_for_kind(self, kind: str) -> Callable[[dict[str, Any]], None] | None:
        handlers: dict[str, Callable[[dict[str, Any]], None]] = {
            "options_raw_fetch": self._handle_options_raw_fetch,
            "delete_old_collections": self._handle_delete_old_collections,
            "noop": self._handle_noop,
        }
        return handlers.get(kind)

    def _record_run(
        self,
        job_doc: dict[str, Any],
        status: str,
        started_at: datetime,
        finished_at: datetime,
        error: str | None,
    ) -> None:
        job_id = str(job_doc.get("_id"))
        job_type = self._job_type(job_doc)
        set_fields: dict[str, Any] = {
            "last_run_at": finished_at,
            "last_status": status,
            "last_error": error,
            "updated_at": _utc_now(),
        }

        if job_type == JOB_TYPE_IMMEDIATE:
            set_fields["immediate_state"] = IMMEDIATE_STATE_COMPLETED if status == "success" else IMMEDIATE_STATE_FAILED

        self.jobs_collection.update_one(
            {"_id": job_doc["_id"]},
            {
                "$set": set_fields,
                "$inc": {
                    "run_count": 1,
                    "success_count": 1 if status == "success" else 0,
                    "failure_count": 1 if status == "failed" else 0,
                },
            },
        )

        self.runs_collection.insert_one(
            {
                "job_id": job_id,
                "job_name": job_doc.get("name"),
                "job_type": job_type,
                "job_kind": job_doc.get("kind"),
                "status": status,
                "started_at": started_at,
                "finished_at": finished_at,
                "duration_seconds": (finished_at - started_at).total_seconds(),
                "error": error,
                "created_at": _utc_now(),
            }
        )

    def _claim_immediate_job(self, raw_job_id: str) -> dict[str, Any] | None:
        try:
            mongo_id = ObjectId(raw_job_id)
        except Exception:
            LOGGER.error("Skipping invalid job id: %s", raw_job_id)
            return None

        claimed = self.jobs_collection.find_one_and_update(
            {
                "_id": mongo_id,
                "enabled": True,
                "job_type": JOB_TYPE_IMMEDIATE,
                "$or": [
                    {"immediate_state": {"$exists": False}},
                    {"immediate_state": IMMEDIATE_STATE_PENDING},
                ],
            },
            {
                "$set": {
                    "immediate_state": IMMEDIATE_STATE_RUNNING,
                    "updated_at": _utc_now(),
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return claimed

    def run_job(self, raw_job_id: str, *, immediate_claimed_doc: dict[str, Any] | None = None) -> None:
        try:
            mongo_id = ObjectId(raw_job_id)
        except Exception:
            LOGGER.error("Skipping invalid job id: %s", raw_job_id)
            return

        job_doc = immediate_claimed_doc or self.jobs_collection.find_one({"_id": mongo_id, "enabled": True})
        if not job_doc:
            LOGGER.info("Job %s is disabled or no longer exists; skipping", raw_job_id)
            return

        job_type = self._job_type(job_doc)
        kind = str(job_doc.get("kind") or "")
        handler = self._handler_for_kind(kind)
        payload = job_doc.get("payload") if isinstance(job_doc.get("payload"), dict) else {}

        if job_type == JOB_TYPE_SCHEDULED and bool(payload.get("market_window_only", False)) and not self._is_in_market_window(payload):
            LOGGER.info("Skipping scheduled job %s outside configured market window.", job_doc.get("name"))
            return

        if not handler:
            started = _utc_now()
            finished = _utc_now()
            error = f"Unsupported job kind: {kind} for job_type={job_type}"
            LOGGER.error(error)
            self._record_run(job_doc, "failed", started, finished, error)
            return

        started = _utc_now()
        error_text = None
        status = "success"

        LOGGER.info("Running %s job %s (%s)", job_type, job_doc.get("name"), kind)
        try:
            handler(payload)
        except Exception as error:
            status = "failed"
            error_text = str(error)
            LOGGER.exception("Job %s failed: %s", job_doc.get("name"), error)

        finished = _utc_now()
        self._record_run(job_doc, status, started, finished, error_text)

    def run_enabled_jobs_once(self) -> None:
        self.ensure_bootstrap_jobs()
        docs = list(self.jobs_collection.find({"enabled": True}))
        LOGGER.info("Running %s enabled job(s) one time.", len(docs))
        for doc in docs:
            job_id = str(doc["_id"])
            if self._job_type(doc) == JOB_TYPE_IMMEDIATE:
                claimed = self._claim_immediate_job(job_id)
                if claimed:
                    self.run_job(job_id, immediate_claimed_doc=claimed)
                continue

            self.run_job(job_id)

    def safe_sync_jobs_from_collection(self) -> None:
        try:
            self.sync_jobs_from_collection()
        except Exception as error:
            LOGGER.exception("Failed syncing queued jobs from MongoDB: %s", error)

    def sync_jobs_from_collection(self) -> None:
        self.ensure_bootstrap_jobs()

        docs = list(self.jobs_collection.find({}))
        self._run_market_window_startup_jobs(docs)
        expected_scheduler_ids: set[str] = set()

        for doc in docs:
            job_id = str(doc["_id"])
            scheduler_id = f"queued-job-{job_id}"
            job_type = self._job_type(doc)
            doc_payload = doc.get("payload") if isinstance(doc.get("payload"), dict) else {}

            if not bool(doc.get("enabled", True)):
                if self.scheduler.get_job(scheduler_id):
                    self.scheduler.remove_job(scheduler_id)
                    self._job_fingerprints.pop(job_id, None)
                continue

            if job_type == JOB_TYPE_IMMEDIATE:
                if self.scheduler.get_job(scheduler_id):
                    self.scheduler.remove_job(scheduler_id)
                self._job_fingerprints.pop(job_id, None)

                if self._is_immediate_pending(doc):
                    claimed = self._claim_immediate_job(job_id)
                    if claimed:
                        self.run_job(job_id, immediate_claimed_doc=claimed)
                continue

            expected_scheduler_ids.add(scheduler_id)

            fingerprint = self._job_fingerprint(doc)
            if self._job_fingerprints.get(job_id) == fingerprint:
                continue

            trigger = self._build_trigger(doc)
            self.scheduler.add_job(
                self.run_job,
                trigger=trigger,
                args=[job_id],
                id=scheduler_id,
                replace_existing=True,
            )
            self._job_fingerprints[job_id] = fingerprint

            if bool(doc.get("run_on_startup", False)) and job_id not in self._run_on_startup_executed:
                self._run_on_startup_executed.add(job_id)
                self.run_job(job_id)

            LOGGER.info("Synced queued job '%s' (%s)", doc.get("name"), job_id)

        for scheduled in self.scheduler.get_jobs():
            if not scheduled.id.startswith("queued-job-"):
                continue
            if scheduled.id not in expected_scheduler_ids:
                self.scheduler.remove_job(scheduled.id)
                stale_job_id = scheduled.id.replace("queued-job-", "", 1)
                self._job_fingerprints.pop(stale_job_id, None)

    def start(self) -> None:
        poll_seconds = max(10, int(self.settings.bulk_worker_sync_seconds))
        self.safe_sync_jobs_from_collection()
        self.scheduler.add_job(
            self.safe_sync_jobs_from_collection,
            trigger=IntervalTrigger(seconds=poll_seconds),
            id="queued-jobs-sync",
            replace_existing=True,
        )
        LOGGER.info(
            "Bulk worker started. Sync every %s second(s). Mongo: %s / DB: %s / Collection: %s",
            poll_seconds,
            self.settings.mongodb_uri,
            self.settings.mongodb_database,
            self.settings.bulk_worker_jobs_collection,
        )
        self.scheduler.start()

    def close(self) -> None:
        self.mongo_client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Mongo-configured bulk worker jobs.")
    parser.add_argument("--once", action="store_true", help="Run enabled jobs once and exit.")
    args = parser.parse_args()

    _setup_logging()
    settings = get_settings()
    worker = BulkWorker(settings)

    try:
        if args.once:
            worker.run_enabled_jobs_once()
            return

        worker.start()
    finally:
        worker.close()


if __name__ == "__main__":
    main()