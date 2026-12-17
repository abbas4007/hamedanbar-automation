from __future__ import annotations

import inspect
import logging
from datetime import timedelta
from functools import wraps

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

logger = logging.getLogger(__name__)


def _delivery_mode() -> str:
    mode = str(getattr(settings, "SMS_DELIVERY_MODE", "ghasedak") or "ghasedak").strip().lower()
    if mode not in {"ghasedak", "internal"}:
        raise ImproperlyConfigured("SMS_DELIVERY_MODE باید ghasedak یا internal باشد.")
    if mode == "internal" and not settings.DEBUG:
        raise ImproperlyConfigured(
            "درگاه پیامک داخلی فقط در محیط توسعه با DEBUG=True مجاز است؛ در Production از قاصدک استفاده کنید."
        )
    return mode


def _normalize_mobile(value: object) -> str:
    from apps.accounts.utils import normalize_mobile

    try:
        normalized = normalize_mobile(str(value or ""))
    except Exception:
        normalized = str(value or "").strip()
    if not normalized:
        raise ValueError("شماره مقصد پیامک مشخص نیست.")
    return normalized


def _record_internal_sms(*, kind: str, mobile: object, message: str, sensitive: bool = False, ttl_seconds: int = 0, transport: str = "internal", allow_provider_capture: bool = False) -> dict:
    """Persist an SMS in the local development inbox; does not contact Ghasedak or carriers."""
    if not allow_provider_capture and _delivery_mode() != "internal":
        raise RuntimeError("Internal SMS recorder called outside internal mode.")

    from apps.accounts.development_sms_models import DevelopmentSMSMessage

    normalized_mobile = _normalize_mobile(mobile)
    recipient = get_user_model().objects.filter(mobile=normalized_mobile).first()
    now = timezone.now()
    if sensitive:
        DevelopmentSMSMessage.objects.filter(
            is_sensitive=True, expires_at__isnull=False, expires_at__lte=now
        ).delete()
    expires_at = now + timedelta(seconds=ttl_seconds) if sensitive and ttl_seconds > 0 else None
    row = DevelopmentSMSMessage.objects.create(
        recipient=recipient,
        destination_mobile=normalized_mobile,
        kind=kind,
        message=str(message or "").strip(),
        transport=transport,
        is_sensitive=sensitive,
        expires_at=expires_at,
    )
    masked = f"{normalized_mobile[:4]}****{normalized_mobile[-2:]}"
    logger.info("Development SMS recorded locally: id=%s kind=%s mobile=%s", row.pk, kind, masked)
    return {"message_id": f"LOCAL-{row.pk}", "internal": True, "record_id": row.pk}


def _member_salutation(values: dict) -> str:
    member_type = str(values.get("member_type") or "").strip().lower()
    salutations = {"lawyer": "وکیل محترم", "trainee": "کارآموز محترم"}
    try:
        return salutations[member_type]
    except KeyError as exc:
        raise ValueError("نوع عضو برای پیامک معتبر نیست.") from exc


def _otp_message(values: dict) -> str:
    code = str(values.get("code") or "").strip()
    if not code:
        raise ValueError("کد ورود برای ثبت پیامک داخلی مشخص نیست.")
    return (
        f"کد ورود شما به سامانه ابلاغ کانون وکلای دادگستری همدان: {code}\n"
        "این کد تا ۲ دقیقه معتبر است. آن را در اختیار دیگران قرار ندهید.\nلغو11"
    )


def _legacy_otp_message(values: dict) -> str:
    return _otp_message(values)


def _staff_reset_message(values: dict) -> str:
    code = str(values.get("code") or "").strip()
    if not code:
        raise ValueError("کد بازیابی برای ثبت پیامک داخلی مشخص نیست.")
    return (
        f"کد بازیابی رمز عبور کارکنان سامانه ابلاغ کانون وکلای دادگستری همدان: {code}\n"
        "این کد تا ۵ دقیقه معتبر است. آن را در اختیار دیگران قرار ندهید.\nلغو11"
    )


def _tracking_message(values: dict) -> tuple[str, str]:
    salutation = _member_salutation(values)
    tracking_code = str(values.get("tracking_code") or "").strip()
    if not tracking_code:
        raise ValueError("کد پیگیری برای ثبت پیامک داخلی مشخص نیست.")
    reason = values.get("rejection_reason")
    if reason is not None:
        reason = " ".join(str(reason).split())[:100]
        if not reason:
            raise ValueError("علت رد درخواست برای پیامک مشخص نیست.")
        message = (
            f"{salutation}، درخواست شما با کد پیگیری {tracking_code} رد شد.\n"
            f"علت: {reason}\n"
            "برای مشاهده جزئیات، به سامانه ابلاغ کانون وکلای دادگستری همدان مراجعه کنید.\nلغو11"
        )
        return "rejection", message
    return "tracking", (
        f"{salutation}، درخواست شما در سامانه ابلاغ کانون وکلای دادگستری همدان ثبت شد.\n"
        f"کد پیگیری: {tracking_code}\n"
        "برای پیگیری درخواست، این کد را نزد خود نگه دارید.\nلغو11"
    )


def _rejection_message(values: dict) -> str:
    salutation = _member_salutation(values)
    tracking_code = str(values.get("tracking_code") or "").strip()
    reason = " ".join(str(values.get("reason") or "").split())[:100]
    if not tracking_code or not reason:
        raise ValueError("کد پیگیری و علت رد برای ثبت پیامک داخلی لازم است.")
    return (
        f"{salutation}، درخواست شما با کد پیگیری {tracking_code} رد شد.\n"
        f"علت: {reason}\n"
        "برای مشاهده جزئیات، به سامانه ابلاغ کانون وکلای دادگستری همدان مراجعه کنید.\nلغو11"
    )


def _returned_message(values: dict) -> str:
    salutation = _member_salutation(values)
    tracking_code = str(values.get("tracking_code") or "").strip()
    if not tracking_code:
        raise ValueError("کد پیگیری برای ثبت پیامک داخلی مشخص نیست.")
    return (
        f"{salutation}، درخواست شما با کد پیگیری {tracking_code} برای رفع نقص عودت شد.\n"
        "برای مشاهده توضیحات و تکمیل مدارک وارد سامانه ابلاغ کانون وکلای دادگستری همدان شوید.\nلغو11"
    )


def install_internal_sms_wrappers(namespace: dict) -> None:
    """Keep the internal test inbox and provider delivery as separate concerns."""
    specs = {
        "send_ghasedak_otp_sms": ("member_otp", _legacy_otp_message, True, 120),
        "send_ghasedak_single_sms": ("member_otp", _otp_message, True, 120),
        "send_ghasedak_staff_password_reset_sms": ("staff_password_reset", _staff_reset_message, True, 300),
        "send_ghasedak_tracking_sms": (None, _tracking_message, False, 0),
        "send_ghasedak_rejection_sms": ("rejection", _rejection_message, False, 0),
        "send_ghasedak_returned_sms": ("returned", _returned_message, False, 0),
    }

    for function_name, (kind, builder, sensitive, ttl_seconds) in specs.items():
        original = namespace.get(function_name)
        if not callable(original) or getattr(original, "_hmb_internal_sms_wrapped", False):
            continue
        signature = inspect.signature(original)

        @wraps(original)
        def wrapped(*args, __original=original, __signature=signature,
                    __kind=kind, __builder=builder, __sensitive=sensitive,
                    __ttl=ttl_seconds, __function_name=function_name, **kwargs):
            mode = _delivery_mode()
            bound = __signature.bind(*args, **kwargs)
            values = dict(bound.arguments)

            # Explicit internal mode remains a no-network mode for tests/local simulation.
            if mode == "internal":
                message = __builder(values)
                resolved_kind = __kind
                if resolved_kind is None:
                    resolved_kind, message = message
                return _record_internal_sms(
                    kind=resolved_kind,
                    mobile=values.get("mobile"),
                    message=message,
                    sensitive=__sensitive,
                    ttl_seconds=__ttl,
                    transport="internal",
                )

            # First send through the real configured provider. Never archive a code
            # unless the provider backend returned an accepted result.
            result = __original(*args, **kwargs)

            capture_enabled = (
                __function_name == "send_ghasedak_single_sms"
                and __kind == "member_otp"
                and __sensitive
                and settings.DEBUG
                and bool(getattr(settings, "SMS_ADMIN_INBOX_CAPTURE_ENABLED", False))
            )
            if capture_enabled:
                try:
                    message = __builder(values)
                    _record_internal_sms(
                        kind=__kind,
                        mobile=values.get("mobile"),
                        message=message,
                        sensitive=True,
                        ttl_seconds=__ttl,
                        transport="ghasedak",
                        allow_provider_capture=True,
                    )
                except Exception:
                    # SMS was already accepted by Ghasedak. An inbox/audit copy failure
                    # must not turn a successful provider send into a failed OTP request.
                    logger.exception(
                        "Ghasedak accepted member OTP but the development inbox copy could not be stored."
                    )
            return result

        wrapped._hmb_internal_sms_wrapped = True
        namespace[function_name] = wrapped


# HMB_GHASEDAK_ADMIN_INBOX_DUAL_DELIVERY_V3
