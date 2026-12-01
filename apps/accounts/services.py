import re
import secrets
import unicodedata
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.members.models import MemberProfile
from .models import OTPCode, User
from .sms import send_otp_sms
from .utils import normalize_mobile


OTP_LENGTH = 6
OTP_EXPIRY_SECONDS = 120
OTP_MAX_SENDS = 3
OTP_SEND_WINDOW_MINUTES = 10
OTP_MAX_ATTEMPTS = 5


class OTPError(Exception):
    """Base exception for OTP flow errors."""


class OTPUserNotFound(OTPError):
    """No active lawyer account exists for this mobile number."""


class OTPRateLimitExceeded(OTPError):
    """The number of OTP sends in the rolling time window was exceeded."""


class OTPDeliveryError(OTPError):
    """The SMS provider failed to deliver the code."""


class OTPInvalidCode(OTPError):
    """The submitted code is incorrect or there is no active code."""


class OTPExpired(OTPError):
    """The active code has expired."""


class OTPAttemptLimitExceeded(OTPError):
    """The maximum number of verification attempts was reached."""

def _get_locked_eligible_member(mobile):
    """
    Return an active User with a valid lawyer/trainee profile.

    Lock order:
        1. User
        2. MemberProfile

    Membership status intentionally does not block access to official
    electronic notifications. Account is_active is still enforced.
    """

    user = (
        User.objects.select_for_update()
        .filter(
            mobile=mobile,
            is_active=True,
        )
        .first()
    )

    if user is None:
        return None

    profile = (
        MemberProfile.objects.select_for_update()
        .filter(user_id=user.pk)
        .only("member_type")
        .first()
    )

    if profile is None:
        return None

    eligible_types = {
        MemberProfile.MemberType.LAWYER,
        MemberProfile.MemberType.TRAINEE,
    }

    if profile.member_type not in eligible_types:
        return None

    return user

def _generate_otp():
    return f"{secrets.randbelow(10 ** OTP_LENGTH):0{OTP_LENGTH}d}"


def _normalize_otp_input(value):
    """Convert Persian/Arabic decimal digits to ASCII; return None if invalid."""
    if value is None:
        return None

    value = str(value).strip()
    converted = []
    for char in value:
        try:
            converted.append(str(unicodedata.decimal(char)))
        except (TypeError, ValueError):
            converted.append(char)

    normalized = "".join(converted)
    if re.fullmatch(r"\d{6}", normalized):
        return normalized
    return None


def issue_login_otp(mobile, *, sms_sender=None):
    """
    Create and send an OTP for an eligible member account.

    Eligibility is determined by MemberProfile.member_type,
    not by Django groups or membership_status.

    The raw code is passed only to the SMS sender.
    """

    normalized_mobile = normalize_mobile(mobile)

    if not normalized_mobile:
        raise ValidationError("شماره موبایل الزامی است.")

    sender = sms_sender or send_otp_sms

    now = timezone.now()
    window_start = now - timedelta(
        minutes=OTP_SEND_WINDOW_MINUTES
    )

    with transaction.atomic():
        user = _get_locked_eligible_member(normalized_mobile)

        if user is None:
            raise OTPUserNotFound

        recent_sends = OTPCode.objects.filter(
            user=user,
            created_at__gte=window_start,
        ).count()

        if recent_sends >= OTP_MAX_SENDS:
            raise OTPRateLimitExceeded

        OTPCode.objects.filter(
            user=user,
            status=OTPCode.Status.ACTIVE,
        ).update(
            status=OTPCode.Status.INVALIDATED
        )

        raw_code = _generate_otp()
        print(f'otp:{raw_code}')
        otp = OTPCode.objects.create(
            user=user,
            mobile=normalized_mobile,
            code_hash=make_password(raw_code),
            expires_at=now + timedelta(
                seconds=OTP_EXPIRY_SECONDS
            ),
        )
        print(f'otp:{raw_code}')

    try:
        sender(normalized_mobile, raw_code)

    except Exception as exc:
        OTPCode.objects.filter(
            pk=otp.pk,
            status=OTPCode.Status.ACTIVE,
        ).update(
            status=OTPCode.Status.INVALIDATED
        )

        raise OTPDeliveryError(
            "ارسال پیامک با خطا مواجه شد."
        ) from exc

    return otp

def verify_login_otp(mobile, code):
    """
    Verify an OTP and return the authenticated member User.

    Both lawyers and trainees with a valid MemberProfile are eligible.
    Membership status does not block access to official notifications.
    """

    try:
        normalized_mobile = normalize_mobile(mobile)

    except ValidationError as exc:
        raise OTPInvalidCode from exc

    if not normalized_mobile:
        raise OTPInvalidCode

    normalized_code = _normalize_otp_input(code)

    outcome = None
    authenticated_user = None

    with transaction.atomic():
        user = _get_locked_eligible_member(normalized_mobile)

        if user is None:
            outcome = "invalid"

        else:
            otp = (
                OTPCode.objects.select_for_update()
                .filter(
                    user=user,
                    mobile=normalized_mobile,
                    status=OTPCode.Status.ACTIVE,
                )
                .order_by("-created_at")
                .first()
            )

            if otp is None:
                outcome = "invalid"

            elif otp.expires_at <= timezone.now():
                otp.status = OTPCode.Status.INVALIDATED
                otp.save(update_fields=("status",))
                outcome = "expired"

            elif otp.attempts >= OTP_MAX_ATTEMPTS:
                otp.status = OTPCode.Status.LOCKED
                otp.save(update_fields=("status",))
                outcome = "locked"

            else:
                matches = (
                    normalized_code is not None
                    and check_password(
                        normalized_code,
                        otp.code_hash,
                    )
                )

                if not matches:
                    otp.attempts += 1

                    if otp.attempts >= OTP_MAX_ATTEMPTS:
                        otp.status = OTPCode.Status.LOCKED
                        outcome = "locked"
                    else:
                        outcome = "invalid"

                    otp.save(
                        update_fields=("attempts", "status")
                    )

                else:
                    otp.status = OTPCode.Status.USED
                    otp.verified_at = timezone.now()

                    otp.save(
                        update_fields=("status", "verified_at")
                    )

                    authenticated_user = user
                    outcome = "success"

    if outcome == "expired":
        raise OTPExpired

    if outcome == "locked":
        raise OTPAttemptLimitExceeded

    if outcome != "success":
        raise OTPInvalidCode

    return authenticated_user