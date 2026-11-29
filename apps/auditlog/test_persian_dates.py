from datetime import date, datetime

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .jalali_dates import (
    format_jalali_date,
    format_jalali_datetime,
    gregorian_to_jalali,
    jalali_to_gregorian,
    parse_audit_date,
)
from .models import AuditEvent


class JalaliDateConversionTests(TestCase):
    def test_gregorian_date_formats_as_jalali(self):
        self.assertEqual(gregorian_to_jalali(date(2026, 11, 27)), (1405, 9, 6))
        self.assertEqual(format_jalali_date(date(2026, 11, 27)), "۱۴۰۵/۰۹/۰۶")

    def test_jalali_date_converts_to_gregorian(self):
        self.assertEqual(jalali_to_gregorian(1405, 9, 6), date(2026, 11, 27))

    def test_leap_year_last_day_round_trips(self):
        gregorian = jalali_to_gregorian(1399, 12, 30)
        self.assertEqual(gregorian, date(2021, 3, 20))
        self.assertEqual(gregorian_to_jalali(gregorian), (1399, 12, 30))

    def test_parser_accepts_persian_digits_and_slashes(self):
        self.assertEqual(parse_audit_date("۱۴۰۵/۰۹/۰۶"), date(2026, 11, 27))

    def test_parser_also_accepts_gregorian_iso(self):
        self.assertEqual(parse_audit_date("2026-11-27"), date(2026, 11, 27))

    def test_parser_rejects_invalid_and_impossible_dates(self):
        self.assertIsNone(parse_audit_date("1405/13/06"))
        self.assertIsNone(parse_audit_date("1405/12/30"))
        self.assertIsNone(parse_audit_date("1405-02-32"))
        self.assertIsNone(parse_audit_date("not-a-date"))

    def test_datetime_formatter_uses_configured_local_timezone(self):
        value = timezone.make_aware(
            datetime(2026, 11, 27, 9, 7, 5),
            timezone.get_current_timezone(),
        )
        rendered = format_jalali_datetime(value)
        self.assertIn("۱۴۰۵/۰۹/۰۶", rendered)
        self.assertIn("۰۹:۰۷:۰۵", rendered)


class JalaliAuditFilterTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username="jalali_audit_viewer", password="test-password-123", is_active=True
        )
        permission = Permission.objects.get(
            content_type__app_label="auditlog",
            codename="view_auditlog_sensitive",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)

    def test_list_accepts_persian_jalali_date_filters(self):
        AuditEvent.objects.create(
            action="model.updated",
            category="model_change",
            result=AuditEvent.Result.SUCCESS,
            summary="آزمون فیلتر تاریخ شمسی",
            actor_id_snapshot=str(self.user.pk),
            actor_username_snapshot=self.user.get_username(),
        )
        today = timezone.localdate()
        jy, jm, jd = gregorian_to_jalali(today)
        jalali_today = f"{jy:04d}/{jm:02d}/{jd:02d}"
        response = self.client.get(
            reverse("auditlog:event_list"),
            {"date_from": jalali_today, "date_to": jalali_today},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "آزمون فیلتر تاریخ شمسی")
        self.assertContains(response, "تاریخ شمسی")
