from datetime import date, datetime
from unittest.mock import Mock

from django.test import SimpleTestCase, override_settings

from .online_request_filtering import (
    filter_submission_date_range,
    parse_request_filter_date,
)


class OnlineRequestDateParsingTests(SimpleTestCase):
    def test_persian_digits_are_accepted_for_jalali_date(self):
        import jdatetime

        expected = jdatetime.date(1405, 8, 25).togregorian()
        self.assertEqual(parse_request_filter_date("۱۴۰۵/۰۸/۲۵"), expected)

    def test_arabic_digits_are_accepted_for_jalali_date(self):
        import jdatetime

        expected = jdatetime.date(1405, 8, 25).togregorian()
        self.assertEqual(parse_request_filter_date("١٤٠٥/٠٨/٢٥"), expected)

    def test_iso_gregorian_date_is_accepted(self):
        self.assertEqual(parse_request_filter_date("2026-11-21"), date(2026, 11, 21))

    def test_ambiguous_gregorian_slash_date_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_request_filter_date("2026/11/21")

    def test_invalid_jalali_day_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_request_filter_date("۱۴۰۵/۰۶/۳۲")

    def test_empty_value_means_no_date_filter(self):
        self.assertIsNone(parse_request_filter_date("  "))


class OnlineRequestDateRangeFilteringTests(SimpleTestCase):
    @override_settings(USE_TZ=False)
    def test_date_range_is_inclusive_at_both_ends(self):
        queryset = Mock()
        queryset.filter.side_effect = lambda **kwargs: queryset

        result, errors = filter_submission_date_range(
            queryset,
            "2026-11-01",
            "2026-11-10",
        )

        self.assertIs(result, queryset)
        self.assertEqual(errors, [])
        self.assertEqual(
            queryset.filter.call_args_list[0].kwargs,
            {"submitted_at__gte": datetime(2026, 11, 1, 0, 0)},
        )
        self.assertEqual(
            queryset.filter.call_args_list[1].kwargs,
            {"submitted_at__lt": datetime(2026, 11, 11, 0, 0)},
        )

    @override_settings(USE_TZ=False)
    def test_reversed_range_is_not_applied(self):
        queryset = Mock()
        queryset.filter.side_effect = lambda **kwargs: queryset

        result, errors = filter_submission_date_range(
            queryset,
            "2026-11-20",
            "2026-11-10",
        )

        self.assertIs(result, queryset)
        self.assertEqual(queryset.filter.call_count, 0)
        self.assertEqual(len(errors), 1)

    @override_settings(USE_TZ=False)
    def test_valid_boundary_is_still_applied_when_other_value_is_invalid(self):
        queryset = Mock()
        queryset.filter.side_effect = lambda **kwargs: queryset

        result, errors = filter_submission_date_range(
            queryset,
            "۱۴۰۵/۱۳/۰۱",
            "2026-11-10",
        )

        self.assertIs(result, queryset)
        self.assertEqual(len(errors), 1)
        self.assertEqual(queryset.filter.call_count, 1)
        self.assertEqual(
            queryset.filter.call_args.kwargs,
            {"submitted_at__lt": datetime(2026, 11, 11, 0, 0)},
        )
