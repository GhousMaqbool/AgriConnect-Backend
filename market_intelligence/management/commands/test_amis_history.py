from datetime import datetime
from urllib.parse import urlencode, urlparse

import requests
from bs4 import BeautifulSoup
from django.core.management.base import BaseCommand, CommandError

from market_intelligence.services.amis_scraper import (
    AmisScraper,
    AmisScraperError,
)


class Command(BaseCommand):
    help = "Test fetching AMIS prices for one historical date."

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
        "Connection": "keep-alive",
    }

    def add_arguments(self, parser):
        parser.add_argument(
            "--commodity-id",
            type=int,
            default=17,
        )

        parser.add_argument(
            "--date",
            type=str,
            required=True,
            help="Historical date in YYYY-MM-DD format.",
        )

    def handle(self, *args, **options):
        commodity_id = options["commodity_id"]
        requested_date = self._parse_date(options["date"])

        session = requests.Session()
        session.headers.update(self.HEADERS)
        session.trust_env = False

        page_url, get_response = self._load_initial_page(
            session=session,
            commodity_id=commodity_id,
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
            post_response = session.post(
                page_url,
                data=payload,
                timeout=30,
                allow_redirects=True,
                headers={
                    "Referer": page_url,
                    "Origin": (
                        f"{urlparse(page_url).scheme}://"
                        f"{urlparse(page_url).netloc}"
                    ),
                },
            )

            post_response.raise_for_status()

        except requests.RequestException as exc:
            raise CommandError(
                f"Historical AMIS POST failed: {exc}"
            ) from exc

        returned_soup = BeautifulSoup(
            post_response.text,
            "lxml",
        )

        returned_date = self._extract_date(returned_soup)

        self.stdout.write(
            f"Requested date: {requested_date.strftime('%Y-%m-%d')}"
        )

        self.stdout.write(
            f"Returned date: "
            f"{returned_date.strftime('%Y-%m-%d') if returned_date else 'Not detected'}"
        )

        if returned_date != requested_date:
            raise CommandError(
                "AMIS did not return the requested historical date. "
                "Do not save this response."
            )

        scraper = AmisScraper()

        records = scraper._extract_price_rows(
            soup=returned_soup,
            price_date=returned_date,
        )

        if not records:
            raise CommandError(
                "Requested date matched, but no valid price rows were found."
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Historical test successful. Records found: {len(records)}"
            )
        )

        for record in records[:10]:
            self.stdout.write(
                f"{record.mandi_name}: "
                f"min={record.minimum_price}, "
                f"max={record.maximum_price}, "
                f"avg={record.average_price}"
            )

    def _load_initial_page(
        self,
        session,
        commodity_id,
    ):
        errors = []

        for base_url in self.BASE_URLS:
            query = urlencode(
                {
                    "commodityId": commodity_id,
                    "searchType": 0,
                }
            )

            url = f"{base_url}?{query}"

            try:
                response = session.get(
                    url,
                    timeout=30,
                    allow_redirects=True,
                )

                response.raise_for_status()

                if (
                    response.text.strip()
                    and "amis.pk" in response.url.lower()
                ):
                    return response.url, response

            except requests.RequestException as exc:
                errors.append(f"{url}: {exc}")

        raise CommandError(
            "Could not load initial AMIS page:\n"
            + "\n".join(errors)
        )

    def _build_post_payload(
        self,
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

    @staticmethod
    def _extract_date(soup):
        import re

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
            raw_value = date_input.get("value", "")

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