from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.test import TestCase
from django.utils import timezone

from .models import OTPCode
from .development_sms_models import DevelopmentSMSMessage
from .tasks import cleanup_expired_otp_codes


User = get_user_model()


class OTPCodeCleanupTests(TestCase):

    def setUp(self):
        self.user_counter = 0

    def create_otp(
        self,
        *,
        status=OTPCode.Status.ACTIVE,
        expires_at=None,
        created_at=None,
    ):
        self.user_counter += 1

        user = User.objects.create_user(
            username=f"otp-cleanup-{self.user_counter}",
            password="Test-Password-123",
        )

        now = timezone.now()

        otp = OTPCode.objects.create(
            user=user,
            mobile="09120000123",
            code_hash=make_password("123456"),
            status=status,
            expires_at=expires_at or now + timedelta(minutes=2),
        )

        if created_at is not None:
            OTPCode.objects.filter(pk=otp.pk).update(
                created_at=created_at,
            )

        return otp

    def test_expired_active_otp_is_invalidated(self):
        now = timezone.now()

        otp = self.create_otp(
            status=OTPCode.Status.ACTIVE,
            expires_at=now - timedelta(seconds=1),
        )

        result = cleanup_expired_otp_codes.run()

        otp.refresh_from_db()

        self.assertEqual(
            otp.status,
            OTPCode.Status.INVALIDATED,
        )
        self.assertEqual(result["expired_invalidated"], 1)
        self.assertEqual(result["deleted"], 0)

    def test_old_terminal_otp_records_are_deleted(self):
        now = timezone.now()
        old_date = now - timedelta(days=31)

        old_expired_active = self.create_otp(
            status=OTPCode.Status.ACTIVE,
            expires_at=old_date,
            created_at=old_date,
        )

        old_used = self.create_otp(
            status=OTPCode.Status.USED,
            expires_at=old_date,
            created_at=old_date,
        )

        old_invalidated = self.create_otp(
            status=OTPCode.Status.INVALIDATED,
            expires_at=old_date,
            created_at=old_date,
        )

        old_locked = self.create_otp(
            status=OTPCode.Status.LOCKED,
            expires_at=old_date,
            created_at=old_date,
        )

        result = cleanup_expired_otp_codes.run()

        self.assertEqual(result["expired_invalidated"], 1)
        self.assertEqual(result["deleted"], 4)

        self.assertFalse(
            OTPCode.objects.filter(
                pk=old_expired_active.pk,
            ).exists()
        )
        self.assertFalse(
            OTPCode.objects.filter(pk=old_used.pk).exists()
        )
        self.assertFalse(
            OTPCode.objects.filter(pk=old_invalidated.pk).exists()
        )
        self.assertFalse(
            OTPCode.objects.filter(pk=old_locked.pk).exists()
        )


    def test_expired_sensitive_admin_sms_copies_are_deleted(self):
        expired = DevelopmentSMSMessage.objects.create(
            destination_mobile="09120000123",
            kind=DevelopmentSMSMessage.Kind.MEMBER_OTP,
            message="کد ورود: 123456",
            transport="ghasedak",
            is_sensitive=True,
            expires_at=timezone.now() - timedelta(seconds=1),
        )

        result = cleanup_expired_otp_codes.run()

        self.assertFalse(DevelopmentSMSMessage.objects.filter(pk=expired.pk).exists())
        self.assertEqual(result["expired_sms_deleted"], 1)

    # HMB_EXPIRED_ADMIN_SMS_CLEANUP_TEST_V3
    def test_valid_active_otp_is_never_deleted(self):
        now = timezone.now()
        old_date = now - timedelta(days=31)

        otp = self.create_otp(
            status=OTPCode.Status.ACTIVE,
            expires_at=now + timedelta(days=2),
            created_at=old_date,
        )

        result = cleanup_expired_otp_codes.run()

        otp.refresh_from_db()

        self.assertEqual(
            otp.status,
            OTPCode.Status.ACTIVE,
        )
        self.assertTrue(
            OTPCode.objects.filter(pk=otp.pk).exists()
        )
        self.assertEqual(result["expired_invalidated"], 0)