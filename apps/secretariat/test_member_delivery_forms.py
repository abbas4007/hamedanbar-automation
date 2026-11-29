from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.members.models import MemberProfile
from apps.secretariat.member_delivery_forms import SendToMemberForm


class MemberDeliveryChoiceLabelTests(TestCase):
    def test_choice_label_shows_one_official_license_number(self):
        user = get_user_model().objects.create_lawyer(
            mobile="09120000991",
            first_name="عضو",
            last_name="آزمایشی",
        )
        profile = MemberProfile.objects.create(
            user=user,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="CASE-991",
        )
        form = SendToMemberForm()

        label = form.fields["member_profile"].label_from_instance(profile)
        self.assertIn("پرونده/پروانه: CASE-991", label)
        self.assertNotIn("عضویت:", label)
        self.assertIn("موبایل: 09120000991", label)
