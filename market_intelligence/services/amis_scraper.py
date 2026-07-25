import re
import json
import logging
import random
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Optional
from urllib.parse import urlencode, urlparse

import requests
from bs4 import BeautifulSoup


logger = logging.getLogger(__name__)


class AmisScraperError(Exception):
    """Raised when AMIS data cannot be safely collected."""


@dataclass
class AmisPriceRecord:
    mandi_name: str
    price_date: date
    minimum_price: Optional[Decimal]
    maximum_price: Optional[Decimal]
    average_price: Optional[Decimal]
    arrival_quantity: Optional[Decimal]
    raw_data: dict
    price_unit: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


class AmisScraper:
    """
    Collect current commodity prices from AMIS Punjab.

    AMIS sometimes has HTTPS compatibility problems, therefore HTTP
    URLs are attempted first and HTTPS URLs are kept as fallbacks.
    """

    BASE_URLS = [
        "http://www.amis.pk/ViewPrices.aspx",
        "http://amis.pk/ViewPrices.aspx",
        "https://www.amis.pk/ViewPrices.aspx",
        "https://amis.pk/ViewPrices.aspx",
    ]

    DEFAULT_CONNECT_TIMEOUT = 10.0
    DEFAULT_READ_TIMEOUT = 30.0
    DEFAULT_MAX_RETRIES = 3
    RETRYABLE_STATUS_CODES = {
        429,
        500,
        502,
        503,
        504,
    }

    ALLOWED_DOMAINS = {
        "amis.pk",
        "www.amis.pk",
    }

    EXPECTED_PAGE_TEXT = (
        "agricultural commodity prices",
        "auction/wholesale",
        "commodity",
        "graph",
        "fqp",
        "minimum",
        "maximum",
        "min",
        "max",
    )

    BLOCKED_TEXT = (
        "casino",
        "betting",
        "slot",
        "apk",
        "gambling",
        "poker",
    )

    NO_DATA_TEXT = (
        "no record found",
        "no records found",
        "no data available",
        "no prices available",
        "record not found",
    )

    HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/149.0.0.0 Safari/537.36"
        ),
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;"
            "q=0.9,image/avif,image/webp,*/*;q=0.8"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Connection": "keep-alive",
    }

    def __init__(
        self,
        *,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
        read_timeout: float = DEFAULT_READ_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        jitter: bool = True,
        run_id: Optional[str] = None,
    ):
        if connect_timeout <= 0 or read_timeout <= 0:
            raise ValueError("Request timeouts must be positive.")

        if max_retries < 0:
            raise ValueError("Maximum retries cannot be negative.")

        self.session = requests.Session()
        self.session.headers.update(self.HEADERS)
        self.request_timeout = (
            connect_timeout,
            read_timeout,
        )
        self.max_retries = max_retries
        self.jitter = jitter
        self.run_id = run_id
        self.last_invalid_rows = 0
        self.last_skipped_rows = 0

        # Ignore proxy environment variables because they can cause
        # AMIS SSL/connection errors on some systems.
        self.session.trust_env = False

    def build_url(
        self,
        base_url: str,
        commodity_id: int,
        search_type: int = 0,
    ) -> str:
        """Build an AMIS commodity-price URL."""

        query = urlencode(
            {
                "commodityId": commodity_id,
                "searchType": search_type,
            }
        )

        return f"{base_url}?{query}"

    def fetch_prices(
        self,
        commodity_id: int,
        requested_date: Optional[date] = None,
    ) -> tuple[str, list[AmisPriceRecord]]:
        """
        Fetch current mandi prices for one AMIS commodity.

        Every available AMIS URL is attempted until a valid price page
        is returned.
        """

        errors: list[str] = []
        successful_response: Optional[requests.Response] = None

        for base_url in self.BASE_URLS:
            url = self.build_url(
                base_url=base_url,
                commodity_id=commodity_id,
                search_type=0,
            )

            response = self._request_with_retries(url)

            if response is None:
                errors.append(
                    f"{url}: All request attempts failed."
                )
                continue

            if response.status_code >= 400:
                errors.append(
                    f"{url}: HTTP {response.status_code}."
                )
                continue

            if not response.text.strip():
                errors.append(
                    f"{url}: Empty response received."
                )
                continue

            try:
                self._validate_response(
                    html=response.text,
                    final_url=response.url,
                    content_type=response.headers.get(
                        "Content-Type",
                        "",
                    ),
                )
            except AmisScraperError as validation_error:
                errors.append(
                    f"{url}: {validation_error}"
                )
                continue

            successful_response = response
            break

        if successful_response is None:
            formatted_errors = "\n".join(
                f"- {error}" for error in errors
            )

            raise AmisScraperError(
                "Unable to connect to a valid AMIS price page.\n"
                f"{formatted_errors}"
            )

        soup = BeautifulSoup(
            successful_response.text,
            "lxml",
        )

        detected_date = (
            self._extract_page_date(soup)
        )

        price_tables = self._find_price_tables(soup)

        if not price_tables:
            if self._is_explicit_no_data_page(soup):
                self.last_invalid_rows = 0
                self.last_skipped_rows = 0
                return successful_response.url, []

            raise AmisScraperError(
                "Expected AMIS price table is missing or its required "
                "columns changed."
            )

        if detected_date is None:
            raise AmisScraperError(
                "AMIS price rows were found, but the actual source "
                "date could not be determined."
            )

        if (
            requested_date is not None
            and detected_date != requested_date
        ):
            raise AmisScraperError(
                "AMIS source date does not match the requested "
                f"date: source={detected_date.isoformat()}, "
                f"requested={requested_date.isoformat()}."
            )

        price_unit = self._extract_price_unit(soup)

        if price_unit is None:
            raise AmisScraperError(
                "AMIS price unit is missing or unsupported."
            )

        records = self._extract_price_rows(
            soup=soup,
            price_date=detected_date,
        )

        for record in records:
            record.price_unit = price_unit

        if not records:
            if self._is_explicit_no_data_page(soup):
                return successful_response.url, []

            page_title = ""

            if soup.title and soup.title.string:
                page_title = soup.title.string.strip()

            raise AmisScraperError(
                "AMIS page loaded successfully, but no valid price "
                "rows were found. "
                f"Page title: {page_title or 'Unknown'}"
            )

        return successful_response.url, records

    def _request_with_retries(
        self,
        url: str,
    ) -> Optional[requests.Response]:
        """Request one AMIS URL with bounded transient retries."""

        maximum_attempts = self.max_retries + 1

        for attempt in range(1, maximum_attempts + 1):
            started_at = time.monotonic()

            try:
                response = self.session.get(
                    url,
                    timeout=self.request_timeout,
                    allow_redirects=True,
                )
                elapsed = time.monotonic() - started_at
                self._log_http_attempt(
                    url=url,
                    attempt=attempt,
                    elapsed=elapsed,
                    status_code=response.status_code,
                )

                if (
                    response.status_code
                    not in self.RETRYABLE_STATUS_CODES
                ):
                    return response

                if attempt == maximum_attempts:
                    return response

                self._sleep_before_retry(
                    attempt=attempt,
                    response=response,
                )
            except (
                requests.exceptions.ConnectionError,
                requests.exceptions.Timeout,
            ) as exc:
                elapsed = time.monotonic() - started_at
                self._log_http_attempt(
                    url=url,
                    attempt=attempt,
                    elapsed=elapsed,
                    error_type=type(exc).__name__,
                )

                if attempt == maximum_attempts:
                    return None

                self._sleep_before_retry(attempt=attempt)
            except requests.RequestException as exc:
                elapsed = time.monotonic() - started_at
                self._log_http_attempt(
                    url=url,
                    attempt=attempt,
                    elapsed=elapsed,
                    error_type=type(exc).__name__,
                )
                return None

        return None

    def _sleep_before_retry(
        self,
        *,
        attempt: int,
        response: Optional[requests.Response] = None,
    ) -> None:
        """Sleep using exponential backoff, Retry-After, and jitter."""

        delay = Decimal(2) ** attempt
        retry_after = self._parse_retry_after(response)

        if retry_after is not None:
            delay = max(delay, retry_after)

        if self.jitter:
            delay += Decimal(str(random.uniform(0, 0.5)))

        time.sleep(float(delay))

    @staticmethod
    def _parse_retry_after(
        response: Optional[requests.Response],
    ) -> Optional[Decimal]:
        if response is None:
            return None

        raw_value = response.headers.get("Retry-After")

        if not raw_value:
            return None

        try:
            seconds = Decimal(raw_value.strip())

            if seconds >= 0:
                return seconds
        except InvalidOperation:
            pass

        try:
            retry_time = parsedate_to_datetime(raw_value)

            if retry_time.tzinfo is None:
                return None

            seconds = Decimal(
                str(
                    max(
                        (
                            retry_time
                            - datetime.now(retry_time.tzinfo)
                        ).total_seconds(),
                        0,
                    )
                )
            )

            return seconds
        except (TypeError, ValueError, OverflowError):
            return None

    def _log_http_attempt(
        self,
        *,
        url: str,
        attempt: int,
        elapsed: float,
        status_code: Optional[int] = None,
        error_type: Optional[str] = None,
    ) -> None:
        payload = {
            "event": "amis_http_request",
            "run_id": self.run_id,
            "url": url,
            "attempt": attempt,
            "http_status": status_code,
            "duration_seconds": round(elapsed, 3),
            "error_type": error_type,
        }
        logger.info(
            json.dumps(
                payload,
                sort_keys=True,
            )
        )

    def _validate_response(
        self,
        html: str,
        final_url: str,
        content_type: str = "text/html",
    ) -> None:
        """
        Confirm that the response is from AMIS and contains expected
        commodity-price content.
        """

        parsed_url = urlparse(final_url)
        hostname = parsed_url.hostname

        if hostname not in self.ALLOWED_DOMAINS:
            raise AmisScraperError(
                f"Unexpected redirect outside AMIS: {final_url}"
            )

        normalized_content_type = content_type.lower()

        if not (
            normalized_content_type.startswith("text/html")
            or normalized_content_type.startswith(
                "application/xhtml+xml"
            )
        ):
            raise AmisScraperError(
                "AMIS returned an unexpected content type: "
                f"{content_type or 'missing'}."
            )

        normalized_html = html.lower()

        if any(
            blocked_word in normalized_html
            for blocked_word in self.BLOCKED_TEXT
        ):
            raise AmisScraperError(
                "AMIS returned suspicious or unrelated content."
            )

        contains_expected_text = any(
            expected_text in normalized_html
            for expected_text in self.EXPECTED_PAGE_TEXT
        )

        if not contains_expected_text:
            raise AmisScraperError(
                "The response does not look like an AMIS "
                "commodity-price page."
            )

    def _find_price_tables(self, soup: BeautifulSoup) -> list:
        """Return tables containing the required AMIS price columns."""

        price_tables = []

        for table in soup.find_all("table"):
            table_rows = table.find_all("tr")

            if not table_rows:
                continue

            header_text = self._extract_table_header_text(
                table_rows
            )

            if self._looks_like_price_table(header_text):
                price_tables.append(table)

        return [
            table
            for table in price_tables
            if not any(
                nested_table is candidate
                for nested_table in table.find_all("table")
                for candidate in price_tables
            )
        ]

    def _is_explicit_no_data_page(
        self,
        soup: BeautifulSoup,
    ) -> bool:
        """Recognize an explicit, valid AMIS no-publication response."""

        page_text = soup.get_text(
            separator=" ",
            strip=True,
        ).lower()

        return any(
            marker in page_text
            for marker in self.NO_DATA_TEXT
        )

    @staticmethod
    def _extract_price_unit(
        soup: BeautifulSoup,
    ) -> Optional[str]:
        """Extract the canonical price unit declared by AMIS."""

        page_text = soup.get_text(
            separator=" ",
            strip=True,
        ).lower()
        compact_text = re.sub(r"\s+", "", page_text)

        unit_patterns = (
            (
                "PKR_PER_100KG",
                (
                    r"(?:rs\.?|pkr)(?:/|per)100k(?:g|gs)",
                    r"per100k(?:g|gs)",
                ),
            ),
            (
                "PKR_PER_50KG",
                (
                    r"(?:rs\.?|pkr)(?:/|per)50k(?:g|gs)",
                    r"per50k(?:g|gs)",
                ),
            ),
            (
                "PKR_PER_40KG",
                (
                    r"(?:rs\.?|pkr)(?:/|per)40k(?:g|gs)",
                    r"per40k(?:g|gs)",
                ),
            ),
            (
                "PKR_PER_KG",
                (
                    r"(?:rs\.?|pkr)(?:/|per)k(?:g|gs)",
                    r"perk(?:g|gs)",
                ),
            ),
        )

        for unit, patterns in unit_patterns:
            if any(
                re.search(pattern, compact_text)
                for pattern in patterns
            ):
                return unit

        return None

    def _extract_page_date(
        self,
        soup: BeautifulSoup,
    ) -> Optional[date]:
        """Extract the displayed price date from the AMIS page."""

        page_text = soup.get_text(
            separator=" ",
            strip=True,
        )

        date_patterns = [
            r"\bdated\s*:?\s*(\d{1,2}-\d{1,2}-\d{4})",
            r"\bdate\s*:?\s*(\d{1,2}-\d{1,2}-\d{4})",
            r"\bdated\s*:?\s*(\d{1,2}/\d{1,2}/\d{4})",
            r"\bdate\s*:?\s*(\d{1,2}/\d{1,2}/\d{4})",
            r"\b(\d{1,2}-\d{1,2}-\d{4})\b",
            r"\b(\d{1,2}/\d{1,2}/\d{4})\b",
        ]

        supported_formats = (
            "%d-%m-%Y",
            "%d/%m/%Y",
            "%m-%d-%Y",
            "%m/%d/%Y",
        )

        for pattern in date_patterns:
            match = re.search(
                pattern,
                page_text,
                flags=re.IGNORECASE,
            )

            if not match:
                continue

            raw_date = match.group(1)

            for date_format in supported_formats:
                try:
                    return datetime.strptime(
                        raw_date,
                        date_format,
                    ).date()
                except ValueError:
                    continue

        return None

    def _extract_price_rows(
        self,
        soup: BeautifulSoup,
        price_date: date,
    ) -> list[AmisPriceRecord]:
        """
        Find AMIS price tables and convert their rows into structured
        records.
        """

        records: list[AmisPriceRecord] = []
        self.last_invalid_rows = 0
        self.last_skipped_rows = 0

        for table in self._find_price_tables(soup):
            table_rows = table.find_all("tr")

            for row in table_rows:
                cells = [
                    cell.get_text(
                        separator=" ",
                        strip=True,
                    )
                    for cell in row.find_all(["td", "th"])
                ]

                parsed_record = self._parse_row(
                    cells=cells,
                    price_date=price_date,
                )

                if parsed_record is not None:
                    records.append(parsed_record)
                elif self._looks_like_data_row(cells):
                    if self._row_has_price_values(cells):
                        self.last_invalid_rows += 1
                    else:
                        self.last_skipped_rows += 1

        return self._remove_duplicates(records)

    @staticmethod
    def _looks_like_data_row(cells: list[str]) -> bool:
        """Identify non-header rows that appear to contain mandi data."""

        if len(cells) < 3:
            return False

        normalized_text = " ".join(cells).lower()

        if (
            (
                "minimum" in normalized_text
                or re.search(r"\bmin\b", normalized_text)
            )
            and (
                "maximum" in normalized_text
                or re.search(r"\bmax\b", normalized_text)
            )
        ):
            return False

        return any(
            re.search(r"[a-zA-Z]", cell)
            for cell in cells[:2]
        )

    def _row_has_price_values(
        self,
        cells: list[str],
    ) -> bool:
        """Distinguish malformed prices from safely empty mandi rows."""

        cleaned_cells = [
            self._clean_text(cell)
            for cell in cells
            if self._clean_text(cell)
        ]

        if not cleaned_cells:
            return False

        offset = (
            1
            if self._is_serial_number(cleaned_cells[0])
            else 0
        )
        price_cells = cleaned_cells[offset + 1 :]

        return any(
            self._to_decimal(value) is not None
            for value in price_cells
            if value.lower() not in {
                "graph",
                "view graph",
                "show graph",
            }
        )

    @staticmethod
    def _extract_table_header_text(
        table_rows,
    ) -> str:
        """
        Examine the first three rows because AMIS may use multi-row
        table headers.
        """

        header_parts: list[str] = []

        for row in table_rows[:3]:
            header_parts.extend(row.stripped_strings)

        return " ".join(header_parts).lower()

    @staticmethod
    def _looks_like_price_table(
        header_text: str,
    ) -> bool:
        """Check whether a table contains minimum and maximum prices."""

        has_minimum = bool(
            "minimum" in header_text
            or re.search(r"\bmin\b", header_text)
        )

        has_maximum = bool(
            "maximum" in header_text
            or re.search(r"\bmax\b", header_text)
        )

        has_value_column = any(
            label in header_text
            for label in (
                "fqp",
                "average",
                "quantity",
            )
        )

        return (
            has_minimum
            and has_maximum
            and has_value_column
        )

    def _parse_row(
        self,
        cells: list[str],
        price_date: date,
    ) -> Optional[AmisPriceRecord]:
        """
        Parse one AMIS table row.

        Common AMIS structure:

        Serial | Market/Mandi | Graph | Min | Max | FQP | Quantity

        Sometimes AMIS joins the serial number and mandi name into one
        cell, for example "12 Layyah". This method removes that serial.
        """

        cleaned_cells: list[str] = []

        for cell in cells:
            cleaned_cell = self._clean_text(cell)

            if cleaned_cell:
                cleaned_cells.append(cleaned_cell)

        if len(cleaned_cells) < 4:
            return None

        normalized_row_text = " ".join(
            cleaned_cells
        ).lower()

        # Skip table heading rows.
        if (
            (
                "minimum" in normalized_row_text
                or re.search(r"\bmin\b", normalized_row_text)
            )
            and (
                "maximum" in normalized_row_text
                or re.search(r"\bmax\b", normalized_row_text)
            )
        ):
            return None

        offset = 0

        # Case 1:
        # ["12", "Layyah", "Graph", "8000", "8600", ...]
        if self._is_serial_number(cleaned_cells[0]):
            offset = 1

        if len(cleaned_cells) <= offset:
            return None

        # Case 2:
        # ["12 Layyah", "Graph", "8000", "8600", ...]
        mandi_name = self._clean_mandi_name(
            cleaned_cells[offset]
        )

        if not self._is_valid_mandi_name(mandi_name):
            return None

        remaining_cells = cleaned_cells[offset + 1 :]

        remaining_cells = [
            value
            for value in remaining_cells
            if value.lower() not in {
                "graph",
                "view graph",
                "show graph",
            }
        ]

        numeric_values: list[Decimal] = []

        for value in remaining_cells:
            parsed_value = self._to_decimal(value)

            if parsed_value is not None:
                numeric_values.append(parsed_value)

        if len(numeric_values) < 2:
            return None

        minimum_price = numeric_values[0]
        maximum_price = numeric_values[1]

        average_price: Optional[Decimal] = None
        arrival_quantity: Optional[Decimal] = None

        if len(numeric_values) >= 3:
            average_price = numeric_values[2]

        if len(numeric_values) >= 4:
            arrival_quantity = numeric_values[3]

        if minimum_price <= 0 or maximum_price <= 0:
            return None

        if maximum_price < minimum_price:
            return None

        if average_price is None:
            average_price = self._calculate_average(
                minimum_price=minimum_price,
                maximum_price=maximum_price,
            )

        if (
            average_price is None
            or average_price <= 0
            or not (
                minimum_price
                <= average_price
                <= maximum_price
            )
        ):
            return None

        if (
            arrival_quantity is not None
            and arrival_quantity < 0
        ):
            return None

        return AmisPriceRecord(
            mandi_name=mandi_name,
            price_date=price_date,
            minimum_price=minimum_price,
            maximum_price=maximum_price,
            average_price=average_price,
            arrival_quantity=arrival_quantity,
            raw_data={
                "original_cells": cells,
                "cleaned_cells": cleaned_cells,
                "numeric_values": [
                    str(value)
                    for value in numeric_values
                ],
            },
        )

    @staticmethod
    def _is_serial_number(value: str) -> bool:
        """Return True when a cell only contains a serial number."""

        cleaned_value = value.strip().rstrip(".")

        return cleaned_value.isdigit()

    @staticmethod
    def _clean_mandi_name(
        mandi_name: str,
    ) -> str:
        """
        Remove serial numbers and normalize a mandi name.

        Examples:
        "12 Layyah" -> "Layyah"
        "2 Faisalabad" -> "Faisalabad"
        "62 Jauharabad" -> "Jauharabad"
        "9  Sahiwal" -> "Sahiwal"
        """

        cleaned_name = re.sub(
            r"\s+",
            " ",
            mandi_name,
        ).strip()

        # Remove a number from the beginning of the mandi name.
        cleaned_name = re.sub(
            r"^\d+\s*[-.:)]?\s*",
            "",
            cleaned_name,
        ).strip()

        # Remove accidental leading punctuation.
        cleaned_name = re.sub(
            r"^[\-–—:.,)\s]+",
            "",
            cleaned_name,
        ).strip()

        return cleaned_name

    @staticmethod
    def _is_valid_mandi_name(
        mandi_name: str,
    ) -> bool:
        """Reject heading labels, empty values and numeric values."""

        normalized_name = mandi_name.strip().lower()

        invalid_names = {
            "",
            "city",
            "market",
            "mandi",
            "commodity",
            "district",
            "province",
            "serial",
            "sr",
            "sr.",
            "s.no",
            "s.no.",
            "graph",
            "minimum",
            "maximum",
            "min",
            "max",
            "fqp",
            "quantity",
        }

        if normalized_name in invalid_names:
            return False

        if normalized_name.isdigit():
            return False

        return bool(
            re.search(
                r"[a-zA-Z]",
                mandi_name,
            )
        )

    @staticmethod
    def _clean_text(value: str) -> str:
        """Replace repeated whitespace with a single space."""

        return re.sub(
            r"\s+",
            " ",
            value,
        ).strip()

    @staticmethod
    def _to_decimal(
        value: Optional[str],
    ) -> Optional[Decimal]:
        """Convert an AMIS price or quantity string to Decimal."""

        if value is None:
            return None

        cleaned_value = (
            value.replace(",", "")
            .replace("PKR", "")
            .replace("pkr", "")
            .replace("Rs.", "")
            .replace("rs.", "")
            .replace("Rs", "")
            .replace("rs", "")
            .strip()
        )

        if cleaned_value.lower() in {
            "",
            "-",
            "--",
            "n/a",
            "na",
            "nil",
            "none",
        }:
            return None

        numeric_match = re.search(
            r"-?\d+(?:\.\d+)?",
            cleaned_value,
        )

        if not numeric_match:
            return None

        try:
            return Decimal(
                numeric_match.group()
            )
        except InvalidOperation:
            return None

    @staticmethod
    def _calculate_average(
        minimum_price: Optional[Decimal],
        maximum_price: Optional[Decimal],
    ) -> Optional[Decimal]:
        """Calculate average when AMIS does not provide FQP."""

        if (
            minimum_price is None
            or maximum_price is None
        ):
            return None

        return (
            minimum_price + maximum_price
        ) / Decimal("2")

    @staticmethod
    def _remove_duplicates(
        records: list[AmisPriceRecord],
    ) -> list[AmisPriceRecord]:
        """Remove duplicate mandi records for the same price date."""

        unique_records: dict[
            tuple[str, date],
            AmisPriceRecord,
        ] = {}

        for record in records:
            normalized_mandi = re.sub(
                r"\s+",
                " ",
                record.mandi_name.lower(),
            ).strip()

            key = (
                normalized_mandi,
                record.price_date,
            )

            unique_records[key] = record

        return list(unique_records.values())
