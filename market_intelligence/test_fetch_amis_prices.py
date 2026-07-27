from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import Mock, patch

import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from market_intelligence.management.commands.fetch_amis_prices import (
    Command,
)
from market_intelligence.models import Commodity, Mandi, MarketPrice
from market_intelligence.services.amis_scraper import (
    AmisPriceRecord,
    AmisScraper,
    AmisScraperError,
)


AMIS_URL = (
    "https://www.amis.pk/ViewPrices.aspx"
    "?commodityId=1&searchType=0"
)


def make_response(
    *,
    status_code=200,
    body="",
    content_type="text/html; charset=utf-8",
    retry_after=None,
):
    """Build a requests response without making a network call."""

    response = requests.Response()
    response.status_code = status_code
    response.url = AMIS_URL
    response._content = body.encode("utf-8")
    response.headers["Content-Type"] = content_type

    if retry_after is not None:
        response.headers["Retry-After"] = retry_after

    return response


def valid_html(
    *,
    source_date=None,
    rows=None,
    include_table=True,
    unit_text="Rates Rs./100 KG",
):
    """Return a minimal valid AMIS-like latest-price page."""

    source_date = source_date or timezone.localdate()
    rows = rows or [
        ("Sahiwal", "100", "120", "110", "10"),
    ]
    table_html = ""

    if include_table:
        body_rows = "".join(
            (
                "<tr>"
                f"<td>{mandi}</td>"
                f"<td>{minimum}</td>"
                f"<td>{maximum}</td>"
                f"<td>{average}</td>"
                f"<td>{quantity}</td>"
                "</tr>"
            )
            for (
                mandi,
                minimum,
                maximum,
                average,
                quantity,
            ) in rows
        )
        table_html = (
            "<table>"
            "<tr><th>Market/Mandi</th><th>Minimum</th>"
            "<th>Maximum</th><th>FQP</th><th>Quantity</th></tr>"
            f"{body_rows}"
            "</table>"
        )

    return (
        "<html><head><title>AMIS Prices</title></head><body>"
        "<h1>Agricultural Commodity Prices</h1>"
        f"<p>Date: {source_date.strftime('%d-%m-%Y')}</p>"
        f"<p>{unit_text}</p>"
        f"{table_html}"
        "</body></html>"
    )


class AmisScraperProductionSafetyTests(SimpleTestCase):
    """Test HTTP retry and parser protection without external requests."""

    def _scraper(self, max_retries=3):
        scraper = AmisScraper(
            max_retries=max_retries,
            jitter=False,
        )
        scraper.BASE_URLS = [
            "https://www.amis.pk/ViewPrices.aspx",
        ]
        return scraper

    def test_successful_fetch(self):
        scraper = self._scraper()
        scraper.session.get = Mock(
            return_value=make_response(
                body=valid_html()
            )
        )

        source_url, records = scraper.fetch_prices(1)

        self.assertEqual(source_url, AMIS_URL)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].mandi_name, "Sahiwal")
        self.assertEqual(
            records[0].average_price,
            Decimal("110"),
        )
        self.assertEqual(
            records[0].price_unit,
            "PKR_PER_100KG",
        )
        scraper.session.get.assert_called_once_with(
            AMIS_URL,
            timeout=(10.0, 30.0),
            allow_redirects=True,
        )

    @patch("market_intelligence.services.amis_scraper.time.sleep")
    def test_timeout_retry(self, sleep_mock):
        scraper = self._scraper(max_retries=1)
        scraper.session.get = Mock(
            side_effect=[
                requests.Timeout("timed out"),
                make_response(body=valid_html()),
            ]
        )

        scraper.fetch_prices(1)

        self.assertEqual(scraper.session.get.call_count, 2)
        sleep_mock.assert_called_once_with(2.0)

    @patch("market_intelligence.services.amis_scraper.time.sleep")
    def test_http_429_retry_respects_retry_after(
        self,
        sleep_mock,
    ):
        scraper = self._scraper(max_retries=1)
        scraper.session.get = Mock(
            side_effect=[
                make_response(
                    status_code=429,
                    retry_after="5",
                ),
                make_response(body=valid_html()),
            ]
        )

        scraper.fetch_prices(1)

        self.assertEqual(scraper.session.get.call_count, 2)
        sleep_mock.assert_called_once_with(5.0)

    @patch("market_intelligence.services.amis_scraper.time.sleep")
    def test_http_503_retry(self, sleep_mock):
        scraper = self._scraper(max_retries=1)
        scraper.session.get = Mock(
            side_effect=[
                make_response(status_code=503),
                make_response(body=valid_html()),
            ]
        )

        scraper.fetch_prices(1)

        self.assertEqual(scraper.session.get.call_count, 2)
        sleep_mock.assert_called_once_with(2.0)

    @patch("market_intelligence.services.amis_scraper.time.sleep")
    def test_permanent_http_400_is_not_retried(
        self,
        sleep_mock,
    ):
        scraper = self._scraper(max_retries=3)
        scraper.session.get = Mock(
            return_value=make_response(status_code=400)
        )

        with self.assertRaises(AmisScraperError):
            scraper.fetch_prices(1)

        scraper.session.get.assert_called_once()
        sleep_mock.assert_not_called()

    @patch("market_intelligence.services.amis_scraper.time.sleep")
    def test_retry_exhaustion(self, sleep_mock):
        scraper = self._scraper(max_retries=2)
        scraper.session.get = Mock(
            side_effect=requests.ConnectionError("offline")
        )

        with self.assertRaises(AmisScraperError):
            scraper.fetch_prices(1)

        self.assertEqual(scraper.session.get.call_count, 3)
        self.assertEqual(sleep_mock.call_count, 2)

    def test_malformed_response(self):
        scraper = self._scraper(max_retries=0)
        scraper.session.get = Mock(
            return_value=make_response(
                body="<html><body>Maintenance login</body></html>"
            )
        )

        with self.assertRaisesRegex(
            AmisScraperError,
            "Unable to connect to a valid AMIS price page",
        ):
            scraper.fetch_prices(1)

    def test_expected_table_missing(self):
        scraper = self._scraper(max_retries=0)
        scraper.session.get = Mock(
            return_value=make_response(
                body=valid_html(include_table=False)
            )
        )

        with self.assertRaisesRegex(
            AmisScraperError,
            "Expected AMIS price table",
        ):
            scraper.fetch_prices(1)

    def test_no_data_holiday_response(self):
        scraper = self._scraper(max_retries=0)
        response_body = (
            "<html><body>"
            "<h1>Agricultural Commodity Prices</h1>"
            "<p>No records found</p>"
            "</body></html>"
        )
        scraper.session.get = Mock(
            return_value=make_response(body=response_body)
        )

        _, records = scraper.fetch_prices(1)

        self.assertEqual(records, [])

    def test_actual_source_date_is_preserved(self):
        scraper = self._scraper(max_retries=0)
        source_date = timezone.localdate() - timedelta(days=2)
        scraper.session.get = Mock(
            return_value=make_response(
                body=valid_html(source_date=source_date)
            )
        )

        _, records = scraper.fetch_prices(1)

        self.assertEqual(records[0].price_date, source_date)

    def test_missing_source_date_fails_safely(self):
        scraper = self._scraper(max_retries=0)
        html = valid_html()
        html = html.replace(
            f"<p>Date: {timezone.localdate().strftime('%d-%m-%Y')}</p>",
            "",
        )
        scraper.session.get = Mock(
            return_value=make_response(body=html)
        )

        with self.assertRaisesRegex(
            AmisScraperError,
            "actual source date",
        ):
            scraper.fetch_prices(1)

    def test_unexpected_content_type_is_rejected(self):
        scraper = self._scraper(max_retries=0)
        scraper.session.get = Mock(
            return_value=make_response(
                body=valid_html(),
                content_type="application/json",
            )
        )

        with self.assertRaises(AmisScraperError):
            scraper.fetch_prices(1)


class AmisRecordValidationTests(SimpleTestCase):
    """Test command-level validation before database writes."""

    def _record(self, **overrides):
        values = {
            "mandi_name": "Sahiwal",
            "price_date": timezone.localdate(),
            "minimum_price": Decimal("100"),
            "maximum_price": Decimal("120"),
            "average_price": Decimal("110"),
            "arrival_quantity": Decimal("10"),
            "raw_data": {},
            "price_unit": "PKR_PER_100KG",
        }
        values.update(overrides)
        return AmisPriceRecord(**values)

    def test_invalid_decimal_price(self):
        record = self._record(average_price="not-decimal")

        self.assertIn(
            "valid Decimal",
            Command._validate_record(record),
        )

    def test_negative_or_zero_price(self):
        zero_record = self._record(
            minimum_price=Decimal("0")
        )
        negative_record = self._record(
            average_price=Decimal("-1")
        )

        self.assertIn(
            "positive",
            Command._validate_record(zero_record),
        )
        self.assertIn(
            "positive",
            Command._validate_record(negative_record),
        )

    def test_minimum_greater_than_maximum(self):
        record = self._record(
            minimum_price=Decimal("130"),
            maximum_price=Decimal("120"),
            average_price=Decimal("125"),
        )

        self.assertIn(
            "minimum_price",
            Command._validate_record(record),
        )

    def test_unsupported_unit(self):
        record = self._record(
            price_unit="PKR_PER_BAG"
        )

        self.assertIn(
            "Unsupported price unit",
            Command._validate_record(record),
        )


class FetchAmisPricesCommandTests(TestCase):
    """Test idempotency, transactions, dry-run, locks, and summaries."""

    def setUp(self):
        self.commodity = Commodity.objects.create(
            code="MAIZE",
            name="Maize",
            amis_commodity_id=1,
        )
        self.today = timezone.localdate()
        self.source_url = AMIS_URL

    def _record(
        self,
        mandi_name="Sahiwal",
        **overrides,
    ):
        values = {
            "mandi_name": mandi_name,
            "price_date": self.today,
            "minimum_price": Decimal("100"),
            "maximum_price": Decimal("120"),
            "average_price": Decimal("110"),
            "arrival_quantity": Decimal("10"),
            "raw_data": {"source": "test"},
            "price_unit": "PKR_PER_100KG",
        }
        values.update(overrides)
        return AmisPriceRecord(**values)

    def _call_command(
        self,
        records,
        *,
        stdout=None,
        stderr=None,
        expect_error=False,
    ):
        stdout = stdout or StringIO()
        stderr = stderr or StringIO()

        with (
            patch.object(
                Command,
                "_acquire_lock",
                return_value=True,
            ),
            patch.object(Command, "_release_lock"),
            patch.object(
                AmisScraper,
                "fetch_prices",
                return_value=(self.source_url, records),
            ),
        ):
            if expect_error:
                with self.assertRaises(CommandError):
                    call_command(
                        "fetch_amis_prices",
                        commodity="MAIZE",
                        max_retries=0,
                        min_delay=0,
                        max_delay=0,
                        no_jitter=True,
                        stdout=stdout,
                        stderr=stderr,
                    )
            else:
                call_command(
                    "fetch_amis_prices",
                    commodity="MAIZE",
                    max_retries=0,
                    min_delay=0,
                    max_delay=0,
                    no_jitter=True,
                    stdout=stdout,
                    stderr=stderr,
                )

        return stdout, stderr

    def _create_existing(
        self,
        record,
        **overrides,
    ):
        mandi, _ = Mandi.objects.get_or_create(
            normalized_name=Command._normalize_mandi_name(
                record.mandi_name
            ),
            defaults={
                "name": record.mandi_name,
                "district": record.mandi_name,
            },
        )
        values = {
            "minimum_price": record.minimum_price,
            "maximum_price": record.maximum_price,
            "average_price": record.average_price,
            "arrival_quantity": record.arrival_quantity,
            "price_unit": record.price_unit,
            "source_url": self.source_url,
            "raw_data": record.raw_data,
        }
        values.update(overrides)

        return MarketPrice.objects.create(
            commodity=self.commodity,
            mandi=mandi,
            price_date=record.price_date,
            source="AMIS",
            **values,
        )

    def test_record_creation(self):
        self._call_command([self._record()])

        self.assertEqual(MarketPrice.objects.count(), 1)

    def test_existing_record_update(self):
        record = self._record()
        existing = self._create_existing(
            record,
            average_price=Decimal("105"),
        )

        self._call_command([record])

        existing.refresh_from_db()
        self.assertEqual(
            existing.average_price,
            Decimal("110"),
        )

    def test_unchanged_record(self):
        record = self._record()
        existing = self._create_existing(record)
        original_scraped_at = existing.scraped_at
        stdout, _ = self._call_command([record])

        existing.refresh_from_db()
        self.assertEqual(
            existing.scraped_at,
            original_scraped_at,
        )
        self.assertIn("Unchanged: 1", stdout.getvalue())

    def test_duplicate_safe_repeated_execution(self):
        record = self._record()

        self._call_command([record])
        self._call_command([record])

        self.assertEqual(MarketPrice.objects.count(), 1)

    def test_dry_run_makes_no_database_changes(self):
        stdout = StringIO()

        with (
            patch.object(
                Command,
                "_acquire_lock",
                return_value=True,
            ),
            patch.object(Command, "_release_lock"),
            patch.object(
                AmisScraper,
                "fetch_prices",
                return_value=(
                    self.source_url,
                    [self._record("New Mandi")],
                ),
            ),
        ):
            call_command(
                "fetch_amis_prices",
                commodity="MAIZE",
                dry_run=True,
                max_retries=0,
                min_delay=0,
                max_delay=0,
                no_jitter=True,
                stdout=stdout,
            )

        self.assertEqual(MarketPrice.objects.count(), 0)
        self.assertEqual(Mandi.objects.count(), 0)
        self.assertIn("[DRY RUN]", stdout.getvalue())

    def test_row_failure_does_not_stop_remaining_rows(self):
        failed_record = self._record("Broken")
        valid_record = self._record("Sahiwal")
        original_save_record = Command._save_record

        def save_with_one_failure(command, **kwargs):
            if kwargs["record"].mandi_name == "Broken":
                raise DatabaseError("simulated row failure")

            return original_save_record(command, **kwargs)

        with patch.object(
            Command,
            "_save_record",
            autospec=True,
            side_effect=save_with_one_failure,
        ):
            self._call_command(
                [failed_record, valid_record],
                expect_error=True,
            )

        self.assertTrue(
            MarketPrice.objects.filter(
                mandi__normalized_name="sahiwal"
            ).exists()
        )

    def test_lock_prevents_simultaneous_execution(self):
        stdout = StringIO()

        with (
            patch.object(
                Command,
                "_acquire_lock",
                return_value=False,
            ),
            patch.object(
                Command,
                "_release_lock",
            ) as release_mock,
            patch.object(
                AmisScraper,
                "fetch_prices",
            ) as fetch_mock,
        ):
            call_command(
                "fetch_amis_prices",
                commodity="MAIZE",
                stdout=stdout,
            )

        fetch_mock.assert_not_called()
        release_mock.assert_not_called()
        self.assertIn(
            "already running",
            stdout.getvalue(),
        )

    def test_lock_releases_after_completion(self):
        with (
            patch.object(
                Command,
                "_acquire_lock",
                return_value=True,
            ),
            patch.object(
                Command,
                "_release_lock",
            ) as release_mock,
            patch.object(
                AmisScraper,
                "fetch_prices",
                return_value=(self.source_url, []),
            ),
        ):
            call_command(
                "fetch_amis_prices",
                commodity="MAIZE",
                max_retries=0,
                min_delay=0,
                max_delay=0,
                stdout=StringIO(),
            )

        release_mock.assert_called_once()

    def test_actual_source_date_is_stored(self):
        source_date = self.today - timedelta(days=2)
        record = self._record(price_date=source_date)

        self._call_command([record])

        self.assertEqual(
            MarketPrice.objects.get().price_date,
            source_date,
        )

    def test_no_data_holiday_is_successful(self):
        stdout, _ = self._call_command([])

        self.assertIn("Skipped: 1", stdout.getvalue())
        self.assertIn("Status: no_data", stdout.getvalue())

    def test_final_summary_counts(self):
        create_record = self._record("Lahore")
        update_record = self._record("Okara")
        unchanged_record = self._record("Sahiwal")
        self._create_existing(
            update_record,
            average_price=Decimal("105"),
        )
        self._create_existing(unchanged_record)
        stdout, _ = self._call_command(
            [
                create_record,
                update_record,
                unchanged_record,
            ]
        )
        output = stdout.getvalue()

        self.assertIn("Rows fetched: 3", output)
        self.assertIn("Created: 1", output)
        self.assertIn("Updated: 1", output)
        self.assertIn("Unchanged: 1", output)
        self.assertIn("Invalid: 0", output)
        self.assertIn("Failed: 0", output)
        self.assertIn("Status: success", output)

    def test_material_failure_raises_command_error(self):
        invalid_record = self._record(
            minimum_price=Decimal("0")
        )

        self._call_command(
            [invalid_record],
            expect_error=True,
        )
