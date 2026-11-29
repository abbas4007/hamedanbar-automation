from django.test import SimpleTestCase

from apps.accounts.member_import import (
    normalize_membership_number,
    normalize_case_number,
    normalize_mobile_cell,
    normalize_national_code,
)


class NormalizeNationalCodeTests(SimpleTestCase):
    def test_valid_code_is_normalized(self):
        self.assertEqual(normalize_national_code("۰۰۸۴۵۷۵۹۴۸"), "0084575948")

    def test_excel_numeric_code_restores_leading_zero(self):
        # The numeric Excel cell has lost its leading zero.
        self.assertEqual(normalize_national_code(84575948), "0084575948")

    def test_invalid_check_digit_is_rejected(self):
        with self.assertRaises(ValueError):
            normalize_national_code("0084575949")

    def test_repeated_digits_are_rejected(self):
        with self.assertRaises(ValueError):
            normalize_national_code("1111111111")

    def test_blank_and_non_numeric_are_rejected(self):
        for value in (None, "", "abcdefghij"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    normalize_national_code(value)


class MemberImportNormalizationTests(SimpleTestCase):
    def test_mobile_is_normalized(self):
        self.assertEqual(normalize_mobile_cell("+98 912 345 6789"), "09123456789")
        self.assertEqual(normalize_mobile_cell(9123456789), "09123456789")

    def test_invalid_mobile_is_rejected(self):
        with self.assertRaises(ValueError):
            normalize_mobile_cell("12345")

    def test_membership_number_preserves_separators_and_normalizes_digits(self):
        self.assertEqual(normalize_membership_number(" ۱۲۳/الف "), "123/الف")

    def test_empty_membership_number_is_rejected(self):
        with self.assertRaises(ValueError):
            normalize_membership_number("   ")


class CaseNumberNormalizationTests(SimpleTestCase):
    def test_case_number_is_normalized_separately(self):
        self.assertEqual(normalize_case_number("  پرونده/۱۲۳  "), "پرونده/123")

    def test_blank_and_overlong_case_numbers_are_rejected(self):
        for value in (None, "   ", "X" * 65):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    normalize_case_number(value)
