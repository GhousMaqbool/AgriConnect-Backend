import argparse
import json
import logging
import random
import re
import time
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from django.core.management.base import (
    BaseCommand,
    CommandError,
)
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from market_intelligence.models import (
    Commodity,
    Mandi,
    MarketPrice,
)
from market_intelligence.services.amis_scraper import (
    AmisPriceRecord,
    AmisScraper,
    AmisScraperError,
)
from market_intelligence.services.price_unit_converter import (
    SUPPORTED_PRICE_UNITS,
)


logger = logging.getLogger(__name__)


@dataclass
class FetchSummary:
    """Counters and source metadata for one command execution."""

    rows_fetched: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    invalid: int = 0
    failed: int = 0
    latest_source_date: Optional[date] = None

    @property
    def has_material_failures(self) -> bool:
        return self.failed > 0 or self.invalid > 0


class Command(BaseCommand):
    help = "Safely fetch latest commodity prices from AMIS Punjab."

    ADVISORY_LOCK_ID = 4_167_749_347
    DEFAULT_CONNECT_TIMEOUT = 10.0
    DEFAULT_READ_TIMEOUT = 30.0
    DEFAULT_MAX_RETRIES = 3
    DEFAULT_MIN_DELAY = 1.5
    DEFAULT_MAX_DELAY = 3.5

    def add_arguments(self, parser):
        parser.add_argument(
            "--commodity",
            type=str,
            help=(
                "Optional commodity code, for example "
                "WHEAT, RICE, MAIZE or POTATO."
            ),
        )
        parser.add_argument(
            "--date",
            type=self._parse_date,
            help=(
                "Optional expected AMIS source date in YYYY-MM-DD "
                "format. This does not request historical data."
            ),
        )
        parser.add_argument(
            "--max-retries",
            type=int,
            default=self.DEFAULT_MAX_RETRIES,
            help=(
                "Transient retries after the first request. "
                "Default: 3 (4 total attempts)."
            ),
        )
        parser.add_argument(
            "--connect-timeout",
            type=float,
            default=self.DEFAULT_CONNECT_TIMEOUT,
            help="Connection timeout in seconds. Default: 10.",
        )
        parser.add_argument(
            "--read-timeout",
            type=float,
            default=self.DEFAULT_READ_TIMEOUT,
            help="Read timeout in seconds. Default: 30.",
        )
        parser.add_argument(
            "--min-delay",
            type=float,
            default=self.DEFAULT_MIN_DELAY,
            help=(
                "Minimum delay between commodity operations. "
                "Default: 1.5."
            ),
        )
        parser.add_argument(
            "--max-delay",
            type=float,
            default=self.DEFAULT_MAX_DELAY,
            help=(
                "Maximum delay between commodity operations. "
                "Default: 3.5."
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help=(
                "Fetch, parse, validate and report actions without "
                "changing the database."
            ),
        )
        parser.add_argument(
            "--no-jitter",
            action="store_true",
            help="Disable random retry jitter for deterministic testing.",
        )

    def handle(self, *args, **options):
        self._validate_options(options)

        run_id = str(uuid.uuid4())
        started_at = timezone.now()
        started_monotonic = time.monotonic()
        dry_run = options["dry_run"]
        lock_acquired = False

        self.stdout.write(
            "AMIS daily fetch starting"
            + (" [DRY RUN]" if dry_run else "")
        )
        self.stdout.write(f"Run ID: {run_id}")

        self._log_event(
            logging.INFO,
            event="run_started",
            run_id=run_id,
            started_at=started_at.isoformat(),
            dry_run=dry_run,
        )

        try:
            try:
                lock_acquired = self._acquire_lock()
            except DatabaseError as exc:
                self._log_event(
                    logging.ERROR,
                    event="lock_failed",
                    run_id=run_id,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
                raise CommandError(
                    f"Unable to acquire AMIS fetch lock: {exc}"
                ) from exc

            if not lock_acquired:
                message = (
                    "Another AMIS daily fetch is already running; "
                    "exiting safely."
                )
                self.stdout.write(
                    self.style.WARNING(message)
                )
                self._log_event(
                    logging.WARNING,
                    event="lock_unavailable",
                    run_id=run_id,
                )
                return

            commodities = self._get_commodities(
                options.get("commodity")
            )
            scraper = AmisScraper(
                connect_timeout=options["connect_timeout"],
                read_timeout=options["read_timeout"],
                max_retries=options["max_retries"],
                jitter=not options["no_jitter"],
                run_id=run_id,
            )
            summary = self._fetch_commodities(
                commodities=commodities,
                scraper=scraper,
                summary=FetchSummary(),
                run_id=run_id,
                expected_date=options.get("date"),
                dry_run=dry_run,
                min_delay=options["min_delay"],
                max_delay=options["max_delay"],
            )

            finished_at = timezone.now()
            duration = time.monotonic() - started_monotonic
            status_name = self._status_name(summary)

            self._print_summary(
                summary=summary,
                run_id=run_id,
                started_at=started_at,
                finished_at=finished_at,
                duration=duration,
                status_name=status_name,
                dry_run=dry_run,
            )
            self._log_event(
                (
                    logging.ERROR
                    if summary.has_material_failures
                    else logging.INFO
                ),
                event="run_finished",
                run_id=run_id,
                started_at=started_at.isoformat(),
                finished_at=finished_at.isoformat(),
                duration_seconds=round(duration, 3),
                status=status_name,
                dry_run=dry_run,
                **self._summary_values(summary),
            )

            if summary.has_material_failures:
                raise CommandError(
                    "AMIS daily fetch completed with material failures."
                )
        finally:
            if lock_acquired:
                try:
                    self._release_lock()
                except DatabaseError as exc:
                    self._log_event(
                        logging.ERROR,
                        event="lock_release_failed",
                        run_id=run_id,
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
                    raise CommandError(
                        f"Unable to release AMIS fetch lock: {exc}"
                    ) from exc

    def _fetch_commodities(
        self,
        *,
        commodities: list[Commodity],
        scraper: AmisScraper,
        summary: FetchSummary,
        run_id: str,
        expected_date: Optional[date],
        dry_run: bool,
        min_delay: float,
        max_delay: float,
    ) -> FetchSummary:
        for index, commodity in enumerate(commodities):
            self.stdout.write(
                f"Fetching {commodity.name} "
                f"(AMIS ID {commodity.amis_commodity_id})..."
            )

            try:
                source_url, records = scraper.fetch_prices(
                    commodity_id=commodity.amis_commodity_id,
                    requested_date=expected_date,
                )
            except AmisScraperError as exc:
                summary.failed += 1
                self.stderr.write(
                    self.style.ERROR(
                        f"Failed: {commodity.code}: {exc}"
                    )
                )
                self._log_event(
                    logging.ERROR,
                    event="commodity_failed",
                    action="failed",
                    run_id=run_id,
                    commodity=commodity.code,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
                self._pace_between_commodities(
                    index=index,
                    commodity_count=len(commodities),
                    min_delay=min_delay,
                    max_delay=max_delay,
                )
                continue

            parser_invalid_rows = scraper.last_invalid_rows
            parser_skipped_rows = scraper.last_skipped_rows
            summary.rows_fetched += (
                len(records)
                + parser_invalid_rows
                + parser_skipped_rows
            )
            summary.invalid += parser_invalid_rows
            summary.skipped += parser_skipped_rows

            if not records:
                summary.skipped += 1
                self.stdout.write(
                    self.style.WARNING(
                        f"No prices published for {commodity.name}; "
                        "nothing to write."
                    )
                )
                self._log_event(
                    logging.INFO,
                    event="commodity_no_data",
                    action="skipped",
                    run_id=run_id,
                    commodity=commodity.code,
                )
            else:
                for record in records:
                    self._process_record(
                        commodity=commodity,
                        record=record,
                        source_url=source_url,
                        summary=summary,
                        run_id=run_id,
                        dry_run=dry_run,
                    )

            self._pace_between_commodities(
                index=index,
                commodity_count=len(commodities),
                min_delay=min_delay,
                max_delay=max_delay,
            )

        return summary

    def _process_record(
        self,
        *,
        commodity: Commodity,
        record: AmisPriceRecord,
        source_url: str,
        summary: FetchSummary,
        run_id: str,
        dry_run: bool,
    ) -> None:
        validation_error = self._validate_record(record)

        if validation_error:
            summary.invalid += 1
            self.stderr.write(
                self.style.WARNING(
                    f"Invalid {commodity.code}/"
                    f"{record.mandi_name}/"
                    f"{record.price_date}: {validation_error}"
                )
            )
            self._log_record_action(
                run_id=run_id,
                commodity=commodity,
                record=record,
                action="invalid",
                error_type="ValidationError",
                error=validation_error,
            )
            return

        if (
            summary.latest_source_date is None
            or record.price_date > summary.latest_source_date
        ):
            summary.latest_source_date = record.price_date

        try:
            action = self._save_record(
                commodity=commodity,
                record=record,
                source_url=source_url,
                dry_run=dry_run,
            )
        except Exception as exc:
            summary.failed += 1
            self.stderr.write(
                self.style.ERROR(
                    f"Failed {commodity.code}/"
                    f"{record.mandi_name}/"
                    f"{record.price_date}: {exc}"
                )
            )
            self._log_record_action(
                run_id=run_id,
                commodity=commodity,
                record=record,
                action="failed",
                error_type=type(exc).__name__,
                error=str(exc),
            )
            return

        setattr(
            summary,
            action,
            getattr(summary, action) + 1,
        )
        dry_run_label = "Would be " if dry_run else ""
        self.stdout.write(
            f"{record.mandi_name} {record.price_date}: "
            f"{dry_run_label}{action}"
        )
        self._log_record_action(
            run_id=run_id,
            commodity=commodity,
            record=record,
            action=action,
            dry_run=dry_run,
        )

    def _save_record(
        self,
        *,
        commodity: Commodity,
        record: AmisPriceRecord,
        source_url: str,
        dry_run: bool,
    ) -> str:
        normalized_name = self._normalize_mandi_name(
            record.mandi_name
        )
        defaults = {
            "minimum_price": record.minimum_price,
            "maximum_price": record.maximum_price,
            "average_price": record.average_price,
            "arrival_quantity": record.arrival_quantity,
            "price_unit": record.price_unit,
            "source_url": source_url,
            "raw_data": record.raw_data,
        }

        if dry_run:
            mandi = Mandi.objects.filter(
                normalized_name=normalized_name
            ).first()

            if mandi is None:
                return "created"

            existing = MarketPrice.objects.filter(
                commodity=commodity,
                mandi=mandi,
                price_date=record.price_date,
                source="AMIS",
            ).first()

            return self._planned_action(
                existing=existing,
                defaults=defaults,
            )

        with transaction.atomic():
            mandi = self._get_or_create_mandi(
                record.mandi_name
            )
            existing = (
                MarketPrice.objects.select_for_update()
                .filter(
                    commodity=commodity,
                    mandi=mandi,
                    price_date=record.price_date,
                    source="AMIS",
                )
                .first()
            )
            action = self._planned_action(
                existing=existing,
                defaults=defaults,
            )

            if action == "created":
                MarketPrice.objects.create(
                    commodity=commodity,
                    mandi=mandi,
                    price_date=record.price_date,
                    source="AMIS",
                    **defaults,
                )
            elif action == "updated":
                for field_name, value in defaults.items():
                    setattr(existing, field_name, value)

                existing.save(
                    update_fields=[
                        *defaults.keys(),
                        "scraped_at",
                    ]
                )

            return action

    @staticmethod
    def _planned_action(
        *,
        existing: Optional[MarketPrice],
        defaults: dict,
    ) -> str:
        if existing is None:
            return "created"

        is_unchanged = all(
            getattr(existing, field_name) == value
            for field_name, value in defaults.items()
        )

        return "unchanged" if is_unchanged else "updated"

    @staticmethod
    def _validate_record(
        record: AmisPriceRecord,
    ) -> Optional[str]:
        if not isinstance(record.price_date, date):
            return "Source date is missing or invalid."

        if record.price_date > timezone.localdate():
            return "Source date is in the future."

        if (
            not isinstance(record.mandi_name, str)
            or not record.mandi_name.strip()
        ):
            return "Mandi name is missing."

        normalized_name = Command._normalize_mandi_name(
            record.mandi_name
        )

        if not normalized_name or len(record.mandi_name) > 150:
            return "Mandi name cannot be mapped safely."

        if record.price_unit not in SUPPORTED_PRICE_UNITS:
            return (
                f"Unsupported price unit: {record.price_unit}."
            )

        price_fields = (
            ("minimum_price", record.minimum_price),
            ("maximum_price", record.maximum_price),
            ("average_price", record.average_price),
        )

        for field_name, value in price_fields:
            if not isinstance(value, Decimal):
                return f"{field_name} is not a valid Decimal."

            if value <= 0:
                return f"{field_name} must be positive."

        if record.minimum_price > record.maximum_price:
            return (
                "minimum_price cannot be greater than maximum_price."
            )

        if not (
            record.minimum_price
            <= record.average_price
            <= record.maximum_price
        ):
            return (
                "average_price must be between minimum_price and "
                "maximum_price."
            )

        if record.arrival_quantity is not None:
            if not isinstance(record.arrival_quantity, Decimal):
                return "arrival_quantity is not a valid Decimal."

            if record.arrival_quantity < 0:
                return "arrival_quantity cannot be negative."

        if not isinstance(record.raw_data, dict):
            return "raw_data must be a dictionary."

        return None

    def _get_commodities(
        self,
        commodity_code: Optional[str],
    ) -> list[Commodity]:
        commodities = Commodity.objects.filter(
            is_active=True
        )

        if commodity_code:
            commodities = commodities.filter(
                code=commodity_code.upper()
            )

        commodity_list = list(
            commodities.order_by("code")
        )

        if not commodity_list:
            raise CommandError(
                "No active commodities found. "
                "Add commodities first or check --commodity."
            )

        return commodity_list

    @staticmethod
    def _validate_options(options: dict) -> None:
        if options["max_retries"] < 0:
            raise CommandError("--max-retries cannot be negative.")

        if (
            options["connect_timeout"] <= 0
            or options["read_timeout"] <= 0
        ):
            raise CommandError("Request timeouts must be positive.")

        if (
            options["min_delay"] < 0
            or options["max_delay"] < 0
        ):
            raise CommandError("Request delays cannot be negative.")

        if options["min_delay"] > options["max_delay"]:
            raise CommandError(
                "--min-delay cannot be greater than --max-delay."
            )

    @staticmethod
    def _parse_date(value: str) -> date:
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(
                "Date must use YYYY-MM-DD format."
            ) from exc

    @staticmethod
    def _normalize_mandi_name(mandi_name: str) -> str:
        return re.sub(
            r"[^a-z0-9]+",
            "-",
            mandi_name.lower(),
        ).strip("-")

    @classmethod
    def _get_or_create_mandi(
        cls,
        mandi_name: str,
    ) -> Mandi:
        normalized_name = cls._normalize_mandi_name(
            mandi_name
        )
        mandi, _ = Mandi.objects.get_or_create(
            normalized_name=normalized_name,
            defaults={
                "name": mandi_name.strip(),
                "district": mandi_name.strip(),
                "province": "Punjab",
            },
        )

        return mandi

    def _pace_between_commodities(
        self,
        *,
        index: int,
        commodity_count: int,
        min_delay: float,
        max_delay: float,
    ) -> None:
        if index >= commodity_count - 1:
            return

        delay = random.uniform(min_delay, max_delay)

        if delay > 0:
            time.sleep(delay)

    @classmethod
    def _acquire_lock(cls) -> bool:
        if connection.vendor != "postgresql":
            raise DatabaseError(
                "AMIS fetch concurrency locking requires PostgreSQL."
            )

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_try_advisory_lock(%s)",
                [cls.ADVISORY_LOCK_ID],
            )
            row = cursor.fetchone()

        return bool(row and row[0])

    @classmethod
    def _release_lock(cls) -> None:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_unlock(%s)",
                [cls.ADVISORY_LOCK_ID],
            )
            row = cursor.fetchone()

        if not row or not row[0]:
            raise DatabaseError(
                "The AMIS advisory lock was not held."
            )

    def _print_summary(
        self,
        *,
        summary: FetchSummary,
        run_id: str,
        started_at,
        finished_at,
        duration: float,
        status_name: str,
        dry_run: bool,
    ) -> None:
        latest_date = summary.latest_source_date
        freshness, age_days = self._freshness(latest_date)

        self.stdout.write("")
        self.stdout.write(
            "AMIS daily fetch completed"
            + (" [DRY RUN]" if dry_run else "")
        )
        self.stdout.write("")
        self.stdout.write(f"Run ID: {run_id}")
        self.stdout.write(
            f"Started: {started_at.isoformat()}"
        )
        self.stdout.write(
            f"Finished: {finished_at.isoformat()}"
        )
        self.stdout.write(
            f"Duration: {duration:.2f} seconds"
        )
        self.stdout.write("")
        self.stdout.write(
            f"Rows fetched: {summary.rows_fetched}"
        )
        self.stdout.write(f"Created: {summary.created}")
        self.stdout.write(f"Updated: {summary.updated}")
        self.stdout.write(
            f"Unchanged: {summary.unchanged}"
        )
        self.stdout.write(f"Skipped: {summary.skipped}")
        self.stdout.write(f"Invalid: {summary.invalid}")
        self.stdout.write(f"Failed: {summary.failed}")
        self.stdout.write("")
        self.stdout.write(
            "Latest source date: "
            + (
                latest_date.isoformat()
                if latest_date is not None
                else "None"
            )
        )
        self.stdout.write(
            "Latest source age: "
            + (
                f"{age_days} days"
                if age_days is not None
                else "Unknown"
            )
        )
        self.stdout.write(f"Freshness: {freshness}")
        self.stdout.write(f"Status: {status_name}")

    @staticmethod
    def _freshness(
        latest_source_date: Optional[date],
    ) -> tuple[str, Optional[int]]:
        if latest_source_date is None:
            return "unknown", None

        age_days = max(
            (timezone.localdate() - latest_source_date).days,
            0,
        )

        if age_days <= 3:
            return "fresh", age_days

        if age_days <= 7:
            return "delayed", age_days

        return "stale", age_days

    @staticmethod
    def _status_name(summary: FetchSummary) -> str:
        if summary.has_material_failures:
            return "partial_failure"

        if summary.rows_fetched == 0 and summary.skipped > 0:
            return "no_data"

        return "success"

    @staticmethod
    def _summary_values(summary: FetchSummary) -> dict:
        return {
            "rows_fetched": summary.rows_fetched,
            "created": summary.created,
            "updated": summary.updated,
            "unchanged": summary.unchanged,
            "skipped": summary.skipped,
            "invalid": summary.invalid,
            "failed": summary.failed,
            "latest_source_date": (
                summary.latest_source_date.isoformat()
                if summary.latest_source_date
                else None
            ),
        }

    @staticmethod
    def _log_event(
        level: int,
        **fields,
    ) -> None:
        payload = {
            "command": "fetch_amis_prices",
            **fields,
        }
        logger.log(
            level,
            json.dumps(
                payload,
                default=str,
                sort_keys=True,
            ),
        )

    def _log_record_action(
        self,
        *,
        run_id: str,
        commodity: Commodity,
        record: AmisPriceRecord,
        action: str,
        dry_run: bool = False,
        error_type: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        self._log_event(
            (
                logging.ERROR
                if action == "failed"
                else logging.WARNING
                if action == "invalid"
                else logging.INFO
            ),
            event="record_action",
            run_id=run_id,
            commodity=commodity.code,
            mandi=record.mandi_name,
            record_date=record.price_date,
            action=action,
            dry_run=dry_run,
            error_type=error_type,
            error=error,
        )
