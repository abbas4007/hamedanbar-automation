from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.members.models import MemberProfile


class MemberProfileLicenseNumberTests(TestCase):
    def _create_user(self, mobile):
        return get_user_model().objects.create_lawyer(
            mobile=mobile,
            first_name="آزمایشی",
            last_name="عضو",
        )

    def test_license_number_is_normalized_and_displayed(self):
        user = self._create_user("09120000101")
        profile = MemberProfile.objects.create(
            user=user,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number=" LIC-0001 ",
        )
        profile.refresh_from_db()

        self.assertEqual(profile.license_number, "LIC-0001")
        self.assertEqual(profile.license_number_last_four, "0001")
        self.assertIn("شماره پرونده/پروانه LIC-0001", str(profile))

    def test_license_number_is_the_only_business_identifier(self):
        user = self._create_user("09120000102")
        profile = MemberProfile.objects.create(
            user=user,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="CASE-001",
        )
        profile.refresh_from_db()

        self.assertEqual(profile.license_number, "CASE-001")
        self.assertEqual(profile.license_number_last_four, "-001")

    def test_duplicate_license_number_is_rejected_by_database_constraint(self):
        first = self._create_user("09120000103")
        second = self._create_user("09120000104")

        MemberProfile.objects.create(
            user=first,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="1899",
        )

        # Use a savepoint so the expected IntegrityError does not break
        # Django TestCase's surrounding transaction.
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MemberProfile.objects.create(
                    user=second,
                    member_type=MemberProfile.MemberType.LAWYER,
                    license_number="1899",
                )

        self.assertEqual(
            MemberProfile.objects.filter(license_number="1899").count(),
            1,
        )
        self.assertEqual(
            MemberProfile.objects.get(license_number="1899").user_id,
            first.pk,
        )
