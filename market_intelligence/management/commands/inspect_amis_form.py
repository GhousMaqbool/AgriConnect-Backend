import json
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        "Inspect the AMIS ASP.NET form and identify date fields, "
        "hidden fields and submit buttons used for historical prices."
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
            "q=0.9,image/avif,image/webp,*/*;q=0.8"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Connection": "keep-alive",
    }

    def add_arguments(self, parser):
        parser.add_argument(
            "--commodity-id",
            type=int,
            default=17,
            help="AMIS commodity ID. Default is 17 for Maize.",
        )

        parser.add_argument(
            "--search-type",
            type=int,
            default=0,
            help="AMIS search type. Default is 0 for commodity prices.",
        )

        parser.add_argument(
            "--save-html",
            action="store_true",
            help="Save the returned AMIS HTML page locally.",
        )

    def handle(self, *args, **options):
        commodity_id = options["commodity_id"]
        search_type = options["search_type"]
        save_html = options["save_html"]

        session = requests.Session()
        session.headers.update(self.HEADERS)
        session.trust_env = False

        response = self._fetch_page(
            session=session,
            commodity_id=commodity_id,
            search_type=search_type,
        )

        soup = BeautifulSoup(
            response.text,
            "lxml",
        )

        self.stdout.write(
            self.style.SUCCESS(
                f"Connected successfully: {response.url}"
            )
        )

        self.stdout.write(
            f"Status code: {response.status_code}"
        )

        self.stdout.write(
            f"Page size: {len(response.text)} characters"
        )

        title = ""

        if soup.title and soup.title.string:
            title = soup.title.string.strip()

        self.stdout.write(
            f"Page title: {title or 'Not found'}"
        )

        page_date = self._find_visible_date(soup)

        self.stdout.write(
            f"Visible page date: {page_date or 'Not detected'}"
        )

        forms = soup.find_all("form")

        self.stdout.write("")
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Forms found: {len(forms)}"
            )
        )

        if not forms:
            raise CommandError(
                "No HTML form was found on the AMIS page."
            )

        all_form_data = []

        for form_index, form in enumerate(forms, start=1):
            form_data = self._inspect_form(
                form=form,
                form_index=form_index,
                page_url=response.url,
            )

            all_form_data.append(form_data)
            self._print_form(form_data)

        likely_fields = self._find_likely_historical_fields(
            all_form_data
        )

        self.stdout.write("")
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                "Likely historical-price form fields"
            )
        )

        if likely_fields:
            for field in likely_fields:
                self.stdout.write(
                    json.dumps(
                        field,
                        ensure_ascii=False,
                        indent=2,
                    )
                )
        else:
            self.stdout.write(
                self.style.WARNING(
                    "No obvious date or historical-price fields "
                    "were identified."
                )
            )

        if save_html:
            output_path = Path(
                f"amis_commodity_{commodity_id}_form.html"
            )

            output_path.write_text(
                response.text,
                encoding="utf-8",
            )

            self.stdout.write("")
            self.stdout.write(
                self.style.SUCCESS(
                    f"HTML saved to: {output_path.resolve()}"
                )
            )

    def _fetch_page(
        self,
        session,
        commodity_id,
        search_type,
    ):
        errors = []

        for base_url in self.BASE_URLS:
            url = (
                f"{base_url}"
                f"?commodityId={commodity_id}"
                f"&searchType={search_type}"
            )

            try:
                response = session.get(
                    url,
                    timeout=30,
                    allow_redirects=True,
                )

                response.raise_for_status()

                if not response.text.strip():
                    errors.append(
                        f"{url}: empty response"
                    )
                    continue

                if "amis.pk" not in response.url.lower():
                    errors.append(
                        f"{url}: redirected outside AMIS "
                        f"to {response.url}"
                    )
                    continue

                return response

            except requests.RequestException as exc:
                errors.append(
                    f"{url}: {exc}"
                )

        formatted_errors = "\n".join(
            f"- {error}" for error in errors
        )

        raise CommandError(
            "Could not load the AMIS page.\n"
            f"{formatted_errors}"
        )

    def _inspect_form(
        self,
        form,
        form_index,
        page_url,
    ):
        method = form.get(
            "method",
            "get",
        ).lower()

        action = form.get(
            "action",
            "",
        )

        resolved_action = urljoin(
            page_url,
            action,
        )

        fields = []

        for element in form.find_all(
            ["input", "select", "button", "textarea"]
        ):
            field = {
                "tag": element.name,
                "type": element.get(
                    "type",
                    "",
                ),
                "name": element.get(
                    "name",
                    "",
                ),
                "id": element.get(
                    "id",
                    "",
                ),
                "value": element.get(
                    "value",
                    "",
                ),
                "text": element.get_text(
                    " ",
                    strip=True,
                ),
            }

            if element.name == "select":
                field["options"] = [
                    {
                        "value": option.get(
                            "value",
                            "",
                        ),
                        "text": option.get_text(
                            " ",
                            strip=True,
                        ),
                        "selected": option.has_attr(
                            "selected"
                        ),
                    }
                    for option in element.find_all("option")
                ]

            fields.append(field)

        return {
            "index": form_index,
            "method": method,
            "action": action,
            "resolved_action": resolved_action,
            "fields": fields,
        }

    def _print_form(self, form_data):
        self.stdout.write("")
        self.stdout.write(
            self.style.HTTP_INFO(
                f"Form {form_data['index']}"
            )
        )

        self.stdout.write(
            f"Method: {form_data['method']}"
        )

        self.stdout.write(
            f"Action: {form_data['resolved_action']}"
        )

        self.stdout.write(
            f"Fields: {len(form_data['fields'])}"
        )

        for field in form_data["fields"]:
            self.stdout.write(
                json.dumps(
                    field,
                    ensure_ascii=False,
                )
            )

    def _find_likely_historical_fields(
        self,
        forms,
    ):
        keywords = (
            "date",
            "calendar",
            "history",
            "historical",
            "old",
            "search",
            "submit",
            "show",
            "view",
            "btn",
        )

        likely_fields = []

        for form in forms:
            for field in form["fields"]:
                searchable_text = " ".join(
                    [
                        str(field.get("name", "")),
                        str(field.get("id", "")),
                        str(field.get("value", "")),
                        str(field.get("text", "")),
                    ]
                ).lower()

                if any(
                    keyword in searchable_text
                    for keyword in keywords
                ):
                    likely_fields.append(
                        {
                            "form_index": form["index"],
                            "method": form["method"],
                            "action": form[
                                "resolved_action"
                            ],
                            **field,
                        }
                    )

        return likely_fields

    @staticmethod
    def _find_visible_date(soup):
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

        for pattern in patterns:
            match = re.search(
                pattern,
                page_text,
                flags=re.IGNORECASE,
            )

            if match:
                return match.group(1)

        return None