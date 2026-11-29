
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, SimpleTestCase

from apps.secretariat import online_request_export_views as export_views


class _FakeQuerySet:
    def __init__(self, items):
        self.items = list(items)
        self.filter_calls = []
        self.related = ()
        self.ordering = ()

    def filter(self, *args, **kwargs):
        self.filter_calls.append((args, kwargs))
        return self

    def select_related(self, *fields):
        self.related = fields
        return self

    def order_by(self, *fields):
        self.ordering = fields
        return self

    def iterator(self, chunk_size=2000):
        yield from self.items


class OnlineRequestExportTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = SimpleNamespace(is_authenticated=True)

    def _request(self, query=""):
        request = self.factory.get(
            "/secretariat/online-requests/export/"
            + ("?" + query if query else "")
        )
        request.user = self.user
        return request

    def _online_request(self, subject="درخواست عادی"):
        user = SimpleNamespace(
            first_name="علی",
            last_name="رضایی",
            username="ali",
            mobile="09120000000",
        )

        profile = SimpleNamespace(
            user=user,
            license_number="A-123",
        )

        return SimpleNamespace(
            member_profile=profile,
            registered_letter=SimpleNamespace(
                registration_number="1405/55"
            ),
            reference_code="REQ-2026-0001",
            request_type="other",
            get_request_type_display=lambda: "سایر درخواست‌ها",
            submitted_at=datetime(
                2026, 11, 21, 10, 30,
                tzinfo=dt_timezone.utc,
            ),
            subject=subject,
            status="submitted",
            get_status_display=lambda: "ارسال‌شده",
        )

    @patch("apps.secretariat.online_request_export_views.filter_submission_date_range")
    @patch("apps.secretariat.online_request_export_views._visible_requests")
    def test_exports_filtered_rows_as_utf8_csv(
        self,
        visible_requests,
        date_filter,
    ):
        item = self._online_request(
            '=HYPERLINK("https://bad.example")'
        )

        queryset = _FakeQuerySet([item])
        visible_requests.return_value = queryset
        date_filter.side_effect = lambda qs, start, end: (qs, [])

        response = export_views.export_requests_csv(
            self._request(
                "q=REQ&status=submitted&date_from=1405%2F08%2F01"
            )
        )

        content = b"".join(
            response.streaming_content
        ).decode("utf-8-sig")

        rows = list(csv.reader(io.StringIO(content)))

        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment;", response["Content-Disposition"])

        headers = rows[0]
        data = rows[1]

        self.assertEqual(headers[0], "کد پیگیری")
        self.assertEqual(data[0], "REQ-2026-0001")

        self.assertIn("نوع درخواست", headers)
        request_type_index = headers.index("نوع درخواست")
        self.assertEqual(
            data[request_type_index],
            "سایر درخواست‌ها",
        )

        self.assertIn("علی رضایی", data)
        self.assertIn("'09120000000", data)
        self.assertIn("شماره پرونده/پروانه", headers)
        self.assertIn("'A-123", data)
        self.assertEqual(headers.count("شماره پرونده/پروانه"), 1)

        # بررسی خنثی‌سازی فرمول مخرب در فایل CSV
        self.assertIn(
            "'=HYPERLINK(\"https://bad.example\")",
            data,
        )

        self.assertEqual(
            date_filter.call_args.args[1:],
            ("1405/08/01", ""),
        )

        self.assertIn("private", response["Cache-Control"])

    @patch("apps.secretariat.online_request_export_views.filter_submission_date_range")
    @patch("apps.secretariat.online_request_export_views._visible_requests")
    def test_invalid_date_does_not_export_unfiltered_data(
        self,
        visible_requests,
        date_filter,
    ):
        visible_requests.return_value = _FakeQuerySet(
            [self._online_request()]
        )

        date_filter.return_value = (
            visible_requests.return_value,
            ["تاریخ نامعتبر است."],
        )

        response = export_views.export_requests_csv(
            self._request("date_from=bad")
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "تاریخ نامعتبر است",
            response.content.decode("utf-8"),
        )

    @patch("apps.secretariat.online_request_export_views._visible_requests")
    def test_staff_scope_permission_error_is_not_bypassed(
        self,
        visible_requests,
    ):
        visible_requests.side_effect = PermissionDenied(
            "دسترسی ندارید"
        )

        with self.assertRaises(PermissionDenied):
            export_views.export_requests_csv(self._request())

    def test_spreadsheet_formula_prefixes_are_neutralized(self):
        for value in (
            "=1+1",
            "+cmd",
            "-1+2",
            "@SUM(A1:A2)",
            "  =2+2",
        ):
            with self.subTest(value=value):
                self.assertTrue(
                    export_views._safe_spreadsheet_value(
                        value
                    ).startswith("'")
                )
