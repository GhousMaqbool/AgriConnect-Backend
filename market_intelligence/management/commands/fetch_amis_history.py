import random
import re
import signal
import time
from datetime import date, datetime, timedelta
from urllib.parse import urlencode, urlparse

import requests
from bs4 import BeautifulSoup
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from market_intelligence.models import (
    Commodity,
    Mandi,
    MarketPrice,
)
from market_intelligence.services.amis_scraper import (
    AmisScraper,
)


class RetryableAmisError(Exception):
    """Raised for temporary AMIS errors that can be retried."""


class DateDeadlineExceeded(Exception):
    """Raised when one historical date exceeds its time budget."""


class Command(BaseCommand):
    help = (
        "Safely fetch and save historical AMIS prices for one "
        "commodity between two dates."
    )

    BASE_URLS = [
        "http://www.amis.pk/ViewPrices.aspx",
        "http://amis.pk/ViewPrices.aspx",
        "https://www.amis.pk/ViewPrices.aspx",
        "https://amis.pk/ViewPrices.aspx",
    ]

    HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/149.0.0.0 Safari/537.36"
        ),
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;"
            "q=0.9,*/*;q=0.8"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Connection": "keep-alive",
    }

    RETRYABLE_STATUS_CODES = {
        429,
        500,
        502,
        503,
        504,
    }

    DEFAULT_MAX_DAYS = 30
    MAX_ALLOWED_DAYS = 60

    DEFAULT_MIN_DELAY = 1.5
    DEFAULT_MAX_DELAY = 3.5

    DEFAULT_RETRIES = 3
    REQUEST_TIMEOUT = (5, 20)
    DATE_DEADLINE_SECONDS = 90

    def add_arguments(self, parser):
        parser.add_argument(
            "--commodity",
            type=str,
            required=True,
            help="Commodity code, for example MAIZE or WHEAT.",
        )

        parser.add_argument(
            "--start-date",
            type=str,
            required=True,
            help="Start date in YYYY-MM-DD format.",
        )

        parser.add_argument(
            "--end-date",
            type=str,
            required=True,
            help="End date in YYYY-MM-DD format.",
        )

        parser.add_argument(
            "--max-days",
            type=int,
            default=self.DEFAULT_MAX_DAYS,
            help=(
                "Maximum number of dates processed in one run. "
                f"Default: {self.DEFAULT_MAX_DAYS}, "
                f"maximum: {self.MAX_ALLOWED_DAYS}."
            ),
        )

        parser.add_argument(
            "--min-delay",
            type=float,
            default=self.DEFAULT_MIN_DELAY,
            help="Minimum random delay between dates in seconds.",
        )

        parser.add_argument(
            "--max-delay",
            type=float,
            default=self.DEFAULT_MAX_DELAY,
            help="Maximum random delay between dates in seconds.",
        )

        parser.add_argument(
            "--retries",
            type=int,
            default=self.DEFAULT_RETRIES,
            help="Maximum retry attempts for temporary AMIS errors.",
        )

        parser.add_argument(
            "--skip-weekends",
            action="store_true",
            help="Skip Saturday and Sunday.",
        )

        parser.add_argument(
            "--force",
            action="store_true",
            help=(
                "Fetch dates even when records already exist. "
                "Existing records will be updated."
            ),
        )

        parser.add_argument(
            "--mandi",
            action="append",
            dest="mandis",
            help=(
                "Mandi name to save. Repeat for multiple mandis, "
                "for example --mandi Sahiwal --mandi Okara."
            ),
        )

        parser.add_argument(
            "--list-mandis",
            action="store_true",
            help=(
                "Fetch one date and print unique parsed mandi names "
                "without saving records."
            ),
        )

    def handle(self, *args, **options):
        commodity_code = options["commodity"].strip().upper()
        start_date = self._parse_date(options["start_date"])
        end_date = self._parse_date(options["end_date"])

        max_days = options["max_days"]
        min_delay = options["min_delay"]
        max_delay = options["max_delay"]
        retries = options["retries"]

        skip_weekends = options["skip_weekends"]
        force = options["force"]
        list_mandis = options["list_mandis"]
        mandi_filters = [
            mandi.strip()
            for mandi in (options["mandis"] or [])
            if mandi.strip()
        ]
        mandi_filter_keys = {
            mandi.casefold()
            for mandi in mandi_filters
        }

        if list_mandis and start_date != end_date:
            raise CommandError(
                "--list-mandis requires start-date and end-date "
                "to be the same."
            )

        self._validate_options(
            start_date=start_date,
            end_date=end_date,
            max_days=max_days,
            min_delay=min_delay,
            max_delay=max_delay,
            retries=retries,
        )

        try:
            commodity = Commodity.objects.get(
                code=commodity_code,
                is_active=True,
            )
        except Commodity.DoesNotExist as exc:
            raise CommandError(
                f"Active commodity not found: {commodity_code}"
            ) from exc

        all_dates = self._build_date_list(
            start_date=start_date,
            end_date=end_date,
            skip_weekends=skip_weekends,
        )

        selected_dates = all_dates[:max_days]

        if len(all_dates) > max_days:
            self.stdout.write(
                self.style.WARNING(
                    f"Requested dates: {len(all_dates)}. "
                    f"Safety limit active: only first "
                    f"{max_days} dates will be processed."
                )
            )

        session = requests.Session()
        session.headers.update(self.HEADERS)
        session.trust_env = False

        scraper = AmisScraper()

        total_dates = len(selected_dates)

        processed_days = 0
        successful_days = 0
        skipped_existing_days = 0
        empty_days = 0
        failed_days = 0

        created_records = 0
        updated_records = 0

        failed_dates: list[tuple[date, str]] = []

        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Fetching historical AMIS data for "
                f"{commodity.name}"
            )
        )

        self.stdout.write(
            f"Requested range: {start_date} to {end_date}"
        )
        self.stdout.write(
            f"Dates available after filters: {len(all_dates)}"
        )
        self.stdout.write(
            f"Dates selected for this run: {total_dates}"
        )
        self.stdout.write(
            f"Random delay: {min_delay:.1f}–{max_delay:.1f} seconds"
        )
        self.stdout.write(
            f"Retries per date: {retries}"
        )
        self.stdout.write(
            f"Force existing dates: {'Yes' if force else 'No'}"
        )
        self.stdout.write(
            "Selected mandi filters: "
            + (
                ", ".join(mandi_filters)
                if mandi_filters
                else "All mandis"
            )
        )
        self.stdout.write("")

        try:
            for index, requested_date in enumerate(
                selected_dates,
                start=1,
            ):
                processed_days += 1

                existing_record_count = 0

                if not force and not list_mandis:
                    existing_record_count = (
                        self._existing_record_count(
                            commodity=commodity,
                            requested_date=requested_date,
                            mandi_filters=mandi_filters,
                        )
                    )

                if existing_record_count > 0:
                    skipped_existing_days += 1

                    self.stdout.write(
                        self.style.WARNING(
                            f"[{index}/{total_dates}] "
                            f"{requested_date}: already exists "
                            f"({existing_record_count} records), "
                            "skipped"
                        )
                    )
                    continue

                try:
                    source_url, records = (
                        self._fetch_with_retry(
                            session=session,
                            scraper=scraper,
                            commodity_id=(
                                commodity.amis_commodity_id
                            ),
                            requested_date=requested_date,
                            retries=retries,
                        )
                    )

                    if list_mandis:
                        unique_mandis = {}

                        for record in records:
                            mandi_name = record.mandi_name.strip()

                            if mandi_name:
                                unique_mandis.setdefault(
                                    mandi_name.casefold(),
                                    mandi_name,
                                )

                        sorted_mandis = sorted(
                            unique_mandis.values(),
                            key=str.casefold,
                        )

                        self.stdout.write(
                            self.style.MIGRATE_HEADING(
                                "Parsed mandi names"
                            )
                        )

                        for mandi_name in sorted_mandis:
                            self.stdout.write(
                                f"- {mandi_name}"
                            )

                        self.stdout.write(
                            f"Total unique mandis: "
                            f"{len(sorted_mandis)}"
                        )
                        return

                    amis_returned_records = bool(records)

                    if mandi_filter_keys:
                        records = [
                            record
                            for record in records
                            if record.mandi_name.strip().casefold()
                            in mandi_filter_keys
                        ]

                    if not records:
                        empty_days += 1

                        if (
                            amis_returned_records
                            and mandi_filter_keys
                        ):
                            empty_message = (
                                "no records for requested "
                                "mandi filter"
                            )
                        else:
                            empty_message = "no records"

                        self.stdout.write(
                            self.style.WARNING(
                                f"[{index}/{total_dates}] "
                                f"{requested_date}: "
                                f"{empty_message}"
                            )
                        )
                    else:
                        created, updated = self._save_records(
                            commodity=commodity,
                            records=records,
                            source_url=source_url,
                        )

                        created_records += created
                        updated_records += updated
                        successful_days += 1

                        self.stdout.write(
                            self.style.SUCCESS(
                                f"[{index}/{total_dates}] "
                                f"{requested_date}: "
                                f"{len(records)} records, "
                                f"created={created}, "
                                f"updated={updated}"
                            )
                        )

                except Exception as exc:
                    failed_days += 1
                    failed_dates.append(
                        (
                            requested_date,
                            str(exc),
                        )
                    )

                    self.stderr.write(
                        self.style.ERROR(
                            f"[{index}/{total_dates}] "
                            f"{requested_date}: failed - {exc}"
                        )
                    )

                if index < total_dates:
                    self._sleep_randomly(
                        min_delay=min_delay,
                        max_delay=max_delay,
                    )

        except KeyboardInterrupt:
            self.stdout.write("")
            self.stdout.write(
                self.style.WARNING(
                    "Stopped safely by user. "
                    "Already saved records are preserved."
                )
            )

        finally:
            session.close()

        self._print_summary(
            commodity=commodity,
            processed_days=processed_days,
            successful_days=successful_days,
            skipped_existing_days=skipped_existing_days,
            empty_days=empty_days,
            failed_days=failed_days,
            created_records=created_records,
            updated_records=updated_records,
            failed_dates=failed_dates,
        )

    def _fetch_with_retry(
        self,
        session,
        scraper,
        commodity_id,
        requested_date,
        retries,
    ):
        last_error = None

        date_started_at = time.monotonic()
        previous_handler = signal.getsignal(signal.SIGALRM)

        def deadline_handler(signum, frame):
            raise DateDeadlineExceeded(
                f"Exceeded {self.DATE_DEADLINE_SECONDS}-second "
                "per-date deadline."
            )

        signal.signal(signal.SIGALRM, deadline_handler)
        signal.setitimer(
            signal.ITIMER_REAL,
            self.DATE_DEADLINE_SECONDS,
        )

        try:
            for attempt in range(1, retries + 1):
                try:
                    return self._fetch_historical_date(
                        session=session,
                        scraper=scraper,
                        commodity_id=commodity_id,
                        requested_date=requested_date,
                        attempt=attempt,
                        date_started_at=date_started_at,
                    )

                except (
                    requests.exceptions.Timeout,
                    requests.exceptions.ConnectionError,
                    RetryableAmisError,
                ) as exc:
                    last_error = exc

                    if attempt >= retries:
                        break

                    backoff_seconds = self._calculate_backoff(
                        attempt
                    )

                    self.stdout.write(
                        self.style.WARNING(
                            f"{requested_date}: temporary error "
                            f"on attempt {attempt}/{retries}. "
                            f"Retrying in {backoff_seconds:.1f}s..."
                        )
                    )

                    time.sleep(backoff_seconds)

                except requests.RequestException as exc:
                    last_error = exc
                    break

                except CommandError as exc:
                    last_error = exc
                    break
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous_handler)

        raise CommandError(
            f"Failed after {retries} attempt(s): "
            f"{last_error}"
        )

    def _fetch_historical_date(
        self,
        session,
        scraper,
        commodity_id,
        requested_date,
        attempt,
        date_started_at,
    ):
        page_url, get_response, fallback_index = (
            self._load_initial_page(
            session=session,
            commodity_id=commodity_id,
            attempt=attempt,
            date_started_at=date_started_at,
        )
        )

        initial_soup = BeautifulSoup(
            get_response.text,
            "lxml",
        )

        payload = self._build_post_payload(
            soup=initial_soup,
            requested_date=requested_date,
        )

        try:
            self._print_network_progress(
                method="POST",
                url=page_url,
                fallback_index=fallback_index,
                attempt=attempt,
                date_started_at=date_started_at,
                phase="starting",
            )

            try:
                post_response = session.post(
                    page_url,
                    data=payload,
                    timeout=self.REQUEST_TIMEOUT,
                    allow_redirects=True,
                    headers={
                        "Referer": page_url,
                        "Origin": (
                            f"{urlparse(page_url).scheme}://"
                            f"{urlparse(page_url).netloc}"
                        ),
                    },
                )
            finally:
                self._print_network_progress(
                    method="POST",
                    url=page_url,
                    fallback_index=fallback_index,
                    attempt=attempt,
                    date_started_at=date_started_at,
                    phase="finished",
                )
        except requests.RequestException:
            raise

        if (
            post_response.status_code
            in self.RETRYABLE_STATUS_CODES
        ):
            raise RetryableAmisError(
                f"AMIS returned HTTP "
                f"{post_response.status_code}"
            )

        post_response.raise_for_status()

        if not post_response.text.strip():
            raise RetryableAmisError(
                "AMIS returned an empty response."
            )

        if "amis.pk" not in post_response.url.lower():
            raise CommandError(
                f"Unexpected redirect outside AMIS: "
                f"{post_response.url}"
            )

        returned_soup = BeautifulSoup(
            post_response.text,
            "lxml",
        )

        returned_date = self._extract_date(
            returned_soup
        )

        if returned_date != requested_date:
            raise CommandError(
                f"Requested {requested_date}, "
                f"but AMIS returned {returned_date}."
            )

        records = scraper._extract_price_rows(
            soup=returned_soup,
            price_date=returned_date,
        )

        return post_response.url, records

    def _load_initial_page(
        self,
        session,
        commodity_id,
        attempt,
        date_started_at,
    ):
        errors = []

        for fallback_index, base_url in enumerate(
            self.BASE_URLS,
            start=1,
        ):
            query = urlencode(
                {
                    "commodityId": commodity_id,
                    "searchType": 0,
                }
            )

            url = f"{base_url}?{query}"

            try:
                self._print_network_progress(
                    method="GET",
                    url=url,
                    fallback_index=fallback_index,
                    attempt=attempt,
                    date_started_at=date_started_at,
                    phase="starting",
                )

                try:
                    response = session.get(
                        url,
                        timeout=self.REQUEST_TIMEOUT,
                        allow_redirects=True,
                    )
                finally:
                    self._print_network_progress(
                        method="GET",
                        url=url,
                        fallback_index=fallback_index,
                        attempt=attempt,
                        date_started_at=date_started_at,
                        phase="finished",
                    )

                if (
                    response.status_code
                    in self.RETRYABLE_STATUS_CODES
                ):
                    errors.append(
                        f"{url}: HTTP {response.status_code}"
                    )
                    continue

                response.raise_for_status()

                if not response.text.strip():
                    errors.append(
                        f"{url}: empty response"
                    )
                    continue

                if "amis.pk" not in response.url.lower():
                    errors.append(
                        f"{url}: unexpected redirect to "
                        f"{response.url}"
                    )
                    continue

                return response.url, response, fallback_index

            except requests.RequestException as exc:
                errors.append(
                    f"{url}: {exc}"
                )

        raise RetryableAmisError(
            "Could not load initial AMIS page:\n"
            + "\n".join(errors)
        )

    def _print_network_progress(
        self,
        method,
        url,
        fallback_index,
        attempt,
        date_started_at,
        phase,
    ):
        elapsed_seconds = time.monotonic() - date_started_at

        self.stdout.write(
            f"{method} fallback "
            f"{fallback_index}/{len(self.BASE_URLS)} "
            f"attempt {attempt}: {phase}; "
            f"elapsed={elapsed_seconds:.1f}s; {url}"
        )
        self.stdout.flush()

    @staticmethod
    def _build_post_payload(
        soup,
        requested_date,
    ):
        form = soup.find("form")

        if form is None:
            raise CommandError(
                "No ASP.NET form found on AMIS page."
            )

        payload = {}

        for input_tag in form.find_all("input"):
            name = input_tag.get("name")

            if not name:
                continue

            input_type = input_tag.get(
                "type",
                "",
            ).lower()

            if input_type == "submit":
                continue

            payload[name] = input_tag.get(
                "value",
                "",
            )

        payload["ctl00$cphPage$DateTextBox"] = (
            requested_date.strftime("%m/%d/%Y")
        )

        payload["ctl00$cphPage$ReminderButton"] = (
            "Show prices"
        )

        payload["__EVENTTARGET"] = ""
        payload["__EVENTARGUMENT"] = ""

        return payload

    @staticmethod
    def _extract_date(soup):
        page_text = soup.get_text(
            " ",
            strip=True,
        )

        patterns = [
            r"\bdated\s*:?\s*(\d{1,2}-\d{1,2}-\d{4})",
            r"\bdate\s*:?\s*(\d{1,2}-\d{1,2}-\d{4})",
            r"\bdated\s*:?\s*(\d{1,2}/\d{1,2}/\d{4})",
            r"\bdate\s*:?\s*(\d{1,2}/\d{1,2}/\d{4})",
        ]

        formats = (
            "%d-%m-%Y",
            "%d/%m/%Y",
            "%m/%d/%Y",
        )

        for pattern in patterns:
            match = re.search(
                pattern,
                page_text,
                flags=re.IGNORECASE,
            )

            if not match:
                continue

            raw_date = match.group(1)

            for date_format in formats:
                try:
                    return datetime.strptime(
                        raw_date,
                        date_format,
                    ).date()
                except ValueError:
                    continue

        date_input = soup.find(
            "input",
            attrs={
                "name": "ctl00$cphPage$DateTextBox",
            },
        )

        if date_input:
            raw_value = date_input.get(
                "value",
                "",
            )

            for date_format in (
                "%m/%d/%Y",
                "%d/%m/%Y",
            ):
                try:
                    return datetime.strptime(
                        raw_value,
                        date_format,
                    ).date()
                except ValueError:
                    continue

        return None

    @staticmethod
    def _existing_record_count(
        commodity,
        requested_date,
        mandi_filters,
    ):
        queryset = MarketPrice.objects.filter(
            commodity=commodity,
            price_date=requested_date,
            source="AMIS",
        )

        if mandi_filters:
            mandi_query = Q()

            for mandi_name in mandi_filters:
                mandi_query |= Q(
                    mandi__name__iexact=mandi_name
                )

            queryset = queryset.filter(mandi_query)

        return queryset.count()

    @staticmethod
    @transaction.atomic
    def _save_records(
        commodity,
        records,
        source_url,
    ):
        created_count = 0
        updated_count = 0

        for record in records:
            mandi = Command._get_or_create_mandi(
                record.mandi_name
            )

            _, created = MarketPrice.objects.update_or_create(
                commodity=commodity,
                mandi=mandi,
                price_date=record.price_date,
                source="AMIS",
                defaults={
                    "minimum_price": record.minimum_price,
                    "maximum_price": record.maximum_price,
                    "average_price": record.average_price,
                    "arrival_quantity": (
                        record.arrival_quantity
                    ),
                    "price_unit": "PKR_PER_100KG",
                    "source_url": source_url,
                    "raw_data": record.raw_data,
                },
            )

            if created:
                created_count += 1
            else:
                updated_count += 1

        return created_count, updated_count

    @staticmethod
    def _get_or_create_mandi(
        mandi_name,
    ):
        cleaned_name = re.sub(
            r"^\d+\s*[-.:)]?\s*",
            "",
            mandi_name,
        ).strip()

        normalized_name = re.sub(
            r"[^a-z0-9]+",
            "-",
            cleaned_name.lower(),
        ).strip("-")

        mandi, _ = Mandi.objects.get_or_create(
            normalized_name=normalized_name,
            defaults={
                "name": cleaned_name,
                "district": cleaned_name,
                "province": "Punjab",
                "is_active": True,
            },
        )

        return mandi

    @staticmethod
    def _build_date_list(
        start_date,
        end_date,
        skip_weekends,
    ):
        dates = []
        current_date = start_date

        while current_date <= end_date:
            if (
                not skip_weekends
                or current_date.weekday() not in (5, 6)
            ):
                dates.append(current_date)

            current_date += timedelta(days=1)

        return dates

    @staticmethod
    def _sleep_randomly(
        min_delay,
        max_delay,
    ):
        delay = random.uniform(
            min_delay,
            max_delay,
        )

        time.sleep(delay)

    @staticmethod
    def _calculate_backoff(attempt):
        base_backoff = 2.5
        jitter = random.uniform(
            0.5,
            2.5,
        )

        return (
            base_backoff * (2 ** attempt)
            + jitter
        )

    def _validate_options(
        self,
        start_date,
        end_date,
        max_days,
        min_delay,
        max_delay,
        retries,
    ):
        if start_date > end_date:
            raise CommandError(
                "start-date cannot be after end-date."
            )

        if max_days < 1:
            raise CommandError(
                "max-days must be at least 1."
            )

        if max_days > self.MAX_ALLOWED_DAYS:
            raise CommandError(
                f"max-days cannot exceed "
                f"{self.MAX_ALLOWED_DAYS}."
            )

        if min_delay < 0 or max_delay < 0:
            raise CommandError(
                "Delay values cannot be negative."
            )

        if min_delay > max_delay:
            raise CommandError(
                "min-delay cannot be greater than max-delay."
            )

        if retries < 1 or retries > 5:
            raise CommandError(
                "retries must be between 1 and 5."
            )

    @staticmethod
    def _parse_date(value):
        try:
            return datetime.strptime(
                value,
                "%Y-%m-%d",
            ).date()
        except ValueError as exc:
            raise CommandError(
                "Invalid date. Use YYYY-MM-DD."
            ) from exc

    def _print_summary(
        self,
        commodity,
        processed_days,
        successful_days,
        skipped_existing_days,
        empty_days,
        failed_days,
        created_records,
        updated_records,
        failed_dates,
    ):
        self.stdout.write("")
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                "Historical import summary"
            )
        )

        self.stdout.write(
            f"Commodity: {commodity.code}"
        )
        self.stdout.write(
            f"Processed dates: {processed_days}"
        )
        self.stdout.write(
            f"Successful dates: {successful_days}"
        )
        self.stdout.write(
            f"Skipped existing dates: "
            f"{skipped_existing_days}"
        )
        self.stdout.write(
            f"Empty dates: {empty_days}"
        )
        self.stdout.write(
            f"Failed dates: {failed_days}"
        )

        self.stdout.write(
            self.style.SUCCESS(
                f"Created records: {created_records}"
            )
        )

        self.stdout.write(
            self.style.SUCCESS(
                f"Updated records: {updated_records}"
            )
        )

        if failed_dates:
            self.stdout.write("")
            self.stdout.write(
                self.style.ERROR(
                    "Failed date details:"
                )
            )

            for failed_date, error in failed_dates:
                self.stdout.write(
                    f"- {failed_date}: {error}"
                )
