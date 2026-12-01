from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import unicodedata
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.module_loading import import_string

from .managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from .models import StaffPasswordResetCode
from .sms import send_otp_sms
from .utils import normalize_mobile
import logging

logger = logging.getLogger(__name__)

CODE_LENGTH = 6
CODE_TTL_SECONDS = 300
MAX_ATTEMPTS = 5
MAX_SENDS_PER_USER = 3
SEND_WINDOW_MINUTES = 10
VERIFIED_SESSION_TTL_SECONDS = 600


class StaffPasswordResetError(Exception):
    """Base class for staff password-reset errors."""


class StaffPasswordResetInvalid(StaffPasswordResetError):
    """The challenge is missing, expired, invalid, or incorrectly bound."""


class StaffPasswordResetLocked(StaffPasswordResetError):
    """Too many incorrect verification attempts were made."""


class StaffPasswordResetRateLimited(StaffPasswordResetError):
    """The account has requested too many recovery codes."""


def _is_staff_account(user) -> bool:
    if user is None or not user.is_active:
        return False
    return bool(
        user.is_staff
        or user.is_superuser
        or user.groups.filter(
            name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
        ).exists()
    )


def _normalize_code(value) -> str | None:
    if value is None:
        return None
    converted = []
    for char in str(value).strip():
        try:
            converted.append(str(unicodedata.decimal(char)))
        except (TypeError, ValueError):
            converted.append(char)
    normalized = "".join(converted)
    return normalized if len(normalized) == CODE_LENGTH and normalized.isascii() and normalized.isdigit() else None


def _mobile_digest(mobile: str) -> str:
    return hmac.new(
        str(settings.SECRET_KEY).encode("utf-8"),
        mobile.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _send_staff_password_reset_sms(mobile: str, code: str):
    """Use a dedicated SMS template when configured, otherwise reuse OTP."""
    backend_path = getattr(settings, "STAFF_PASSWORD_RESET_SMS_BACKEND", None)
    if backend_path:
        backend = import_string(backend_path)
        return backend(mobile=mobile, code=code)
    return send_otp_sms(mobile, code)


def _generate_code() -> str:
    return f"{secrets.randbelow(10 ** CODE_LENGTH):0{CODE_LENGTH}d}"


def issue_staff_password_reset_code(
    *, username: str, session_digest: str, sms_sender=None
) -> int | None:
    """Issue a code only to an active staff account with a saved mobile.

    Unknown/non-staff accounts and staff without a usable mobile all return
    None. Callers must show the same public response for each case.
    """
    username = (username or "").strip()
    if not username or not session_digest :
        logger.warning("RESET_DIAG: missing username/session")
        return None

    User = get_user_model()
    now = timezone.now()
    sender = sms_sender or _send_staff_password_reset_sms
    challenge_id = None
    raw_code = None
    mobile = None

    with transaction.atomic():
        user = (
            User._default_manager.select_for_update()
            .filter(username=username, is_active=True)
            .first()
        )
        eligible = bool(user and _is_staff_account(user))
        logger.warning("RESET_DIAG: user_found=%s eligible=%s", user is not None, eligible)
        if not eligible :
            return None

        try:
            mobile = normalize_mobile(user.mobile)
        except ValidationError:
            return None
        if not mobile:
            return None

        recent_count = StaffPasswordResetCode.objects.filter(
            user_id=user.pk,
            created_at__gte=now - timedelta(minutes=SEND_WINDOW_MINUTES),
        ).count()
        if recent_count >= MAX_SENDS_PER_USER:
            raise StaffPasswordResetRateLimited

        StaffPasswordResetCode.objects.filter(
            user_id=user.pk,
            status__in=(
                StaffPasswordResetCode.Status.ACTIVE,
                StaffPasswordResetCode.Status.VERIFIED,
            ),
        ).update(status=StaffPasswordResetCode.Status.INVALIDATED)

        raw_code = _generate_code()
        challenge = StaffPasswordResetCode.objects.create(
            user=user,
            mobile_digest=_mobile_digest(mobile),
            code_hash=make_password(raw_code),
            session_digest=session_digest,
            expires_at=now + timedelta(seconds=CODE_TTL_SECONDS),
        )
        challenge_id = challenge.pk

    try :
        sender(mobile, raw_code)

    except Exception as exc :
        diagnostic = str(exc)

        for secret in (
                str(getattr(settings, "GHASEDAK_API_KEY", "") or ""),
                str(mobile or ""),
                str(raw_code or ""),
        ) :
            if secret :
                diagnostic = diagnostic.replace(secret, "[REDACTED]")

        diagnostic = " ".join(diagnostic.split())[:500]

        logger.error(
            "RESET_DIAG: SMS backend failed; type=%s; detail=%s",
            type(exc).__name__,
            diagnostic or "[empty]",
        )

        StaffPasswordResetCode.objects.filter(
            pk = challenge_id,
            status = StaffPasswordResetCode.Status.ACTIVE,
        ).update(
            status = StaffPasswordResetCode.Status.INVALIDATED
        )

        return None


    return challenge_id


def verify_staff_password_reset_code(
    *, challenge_id: int, code: str, session_digest: str
) -> bool:
    normalized_code = _normalize_code(code)
    outcome = "invalid"

    with transaction.atomic():
        challenge = (
            StaffPasswordResetCode.objects.select_for_update()
            .filter(
                pk=challenge_id,
                session_digest=session_digest,
                status=StaffPasswordResetCode.Status.ACTIVE,
            )
            .first()
        )
        if challenge is None:
            return False

        now = timezone.now()
        if challenge.expires_at <= now:
            challenge.status = StaffPasswordResetCode.Status.INVALIDATED
            challenge.save(update_fields=("status",))
            return False

        if challenge.attempts >= MAX_ATTEMPTS:
            challenge.status = StaffPasswordResetCode.Status.LOCKED
            challenge.save(update_fields=("status",))
            return False

        if normalized_code is None or not check_password(normalized_code, challenge.code_hash):
            challenge.attempts += 1
            if challenge.attempts >= MAX_ATTEMPTS:
                challenge.status = StaffPasswordResetCode.Status.LOCKED
            challenge.save(update_fields=("attempts", "status"))
            outcome = "locked" if challenge.status == StaffPasswordResetCode.Status.LOCKED else "invalid"
        else:
            challenge.status = StaffPasswordResetCode.Status.VERIFIED
            challenge.verified_at = now
            challenge.save(update_fields=("status", "verified_at"))
            outcome = "verified"

    if outcome == "locked":
        raise StaffPasswordResetLocked
    return outcome == "verified"


def get_verified_staff_password_reset_challenge(
    *, challenge_id: int, session_digest: str
) -> StaffPasswordResetCode | None:
    verified_after = timezone.now() - timedelta(seconds=VERIFIED_SESSION_TTL_SECONDS)
    challenge = (
        StaffPasswordResetCode.objects.select_related("user")
        .filter(
            pk=challenge_id,
            session_digest=session_digest,
            status=StaffPasswordResetCode.Status.VERIFIED,
            verified_at__gte=verified_after,
        )
        .first()
    )
    if challenge is None or not _is_staff_account(challenge.user):
        return None

    try:
        current_mobile = normalize_mobile(challenge.user.mobile)
    except ValidationError:
        return None
    if _mobile_digest(current_mobile) != challenge.mobile_digest:
        return None
    return challenge


def reset_staff_password(
    *, challenge_id: int, session_digest: str, new_password: str
) -> None:
    """Set a new validated password and consume the verified challenge."""
    with transaction.atomic():
        challenge = (
            StaffPasswordResetCode.objects.select_for_update()
            .filter(
                pk=challenge_id,
                session_digest=session_digest,
                status=StaffPasswordResetCode.Status.VERIFIED,
                verified_at__gte=timezone.now() - timedelta(seconds=VERIFIED_SESSION_TTL_SECONDS),
            )
            .first()
        )
        if challenge is None:
            raise StaffPasswordResetInvalid

        User = get_user_model()
        user = User._default_manager.select_for_update().get(pk=challenge.user_id)
        if not _is_staff_account(user):
            raise StaffPasswordResetInvalid

        try:
            current_mobile = normalize_mobile(user.mobile)
        except ValidationError as exc:
            raise StaffPasswordResetInvalid from exc
        if _mobile_digest(current_mobile) != challenge.mobile_digest:
            raise StaffPasswordResetInvalid

        validate_password(new_password, user)
        user.set_password(new_password)
        user.save(update_fields=("password",))

        challenge.status = StaffPasswordResetCode.Status.USED
        challenge.used_at = timezone.now()
        challenge.save(update_fields=("status", "used_at"))

        StaffPasswordResetCode.objects.filter(
            user_id=user.pk,
            status__in=(
                StaffPasswordResetCode.Status.ACTIVE,
                StaffPasswordResetCode.Status.VERIFIED,
            ),
        ).exclude(pk=challenge.pk).update(
            status=StaffPasswordResetCode.Status.INVALIDATED
        )