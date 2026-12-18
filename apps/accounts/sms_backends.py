import os
from urllib.parse import urlencode
import json
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
class GhasedakRejectedError(Exception):
    """The SMS provider explicitly rejected the SMS request."""

def send_otp_sms(*, mobile, code):
    """
    Development-only SMS backend.
    Prints OTP in the application console.
    """

    if not settings.DEBUG:
        raise ImproperlyConfigured(
            "Console SMS backend is only allowed in DEBUG mode."
        )

    masked_mobile = f"{mobile[:4]}****{mobile[-2:]}"

    print("\n" + "=" * 45)
    print("       DEVELOPMENT OTP")
    print(f"Mobile: {masked_mobile}")
    print(f"OTP Code: {code}")
    print("=" * 45 + "\n", flush=True)

# Ghasedak OTP backend (legacy verify API)
def send_ghasedak_otp_sms(*, mobile, code):
    """Send a member login OTP using Ghasedak's template verify API.

    This matches the legacy endpoint documented in the user's Ghasedak panel:
    POST /v2/verification/send/simple?agent=python with form fields receptor, type, template and param1.
    """
    api_key = getattr(settings, "GHASEDAK_API_KEY", "").strip()
    template_name = getattr(settings, "GHASEDAK_OTP_TEMPLATE", "").strip()
    timeout = float(getattr(settings, "GHASEDAK_TIMEOUT", 15))

    if not api_key:
        raise ImproperlyConfigured("GHASEDAK_API_KEY تنظیم نشده است.")
    if not template_name:
        raise ImproperlyConfigured("GHASEDAK_OTP_TEMPLATE تنظیم نشده است.")

    form_data = urlencode(
        {
            "receptor": mobile,
            "type": "1",  # 1 = text SMS, 2 = voice according to the panel docs.
            "template": template_name,
            "param1": str(code),
        }
    ).encode("utf-8")

    request = Request(
        "https://api.smsapp.ir/v2/send/verify",
        data=form_data,
        headers={
            "apikey": api_key,
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )

    try:
        with urlopen(request, timeout=timeout) as response:
            status_code = getattr(response, "status", response.getcode())
            response_body = response.read().decode("utf-8", errors="replace")
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        # Never include the API key, mobile number, or OTP in the exception.
        raise RuntimeError("ارتباط با وب‌سرویس پیامکی قاصدک برقرار نشد.") from exc

    if not 200 <= status_code < 300:
        raise RuntimeError("قاصدک درخواست ارسال پیامک را نپذیرفت.")

    try:
        result = json.loads(response_body)
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError("پاسخ وب‌سرویس قاصدک قابل‌خواندن نیست.") from exc

    # The legacy verify API normally returns a `result` field. Some API
    # deployments may return differently-cased or newer success fields, so
    # normalize keys but never treat HTTP 200 alone as a successful send.
    normalized_result = (
        {str(key).casefold(): value for key, value in result.items()}
        if isinstance(result, dict)
        else {}
    )
    provider_result = normalized_result.get("result")
    provider_success = (
        str(provider_result).strip().casefold() in {"success", "successful"}
        or normalized_result.get("issuccess") is True
    )

    if not provider_success:
        diagnostic = {
            "http_status": status_code,
            "response_type": type(result).__name__,
            "response_keys": sorted(normalized_result.keys()),
            "result": provider_result,
            "status": normalized_result.get("status"),
            "status_code": normalized_result.get("statuscode"),
            "code": normalized_result.get("code"),
            "message": normalized_result.get("message"),
            "error": normalized_result.get("error"),
        }
        diagnostic_text = json.dumps(diagnostic, ensure_ascii=False, default=str)
        # Do not leak the mobile number or one-time code into application logs.
        for sensitive_value in (mobile, str(code)):
            if sensitive_value:
                diagnostic_text = diagnostic_text.replace(
                    sensitive_value, "[REDACTED]"
                )
        raise RuntimeError(
            "قاصدک ارسال پیامک OTP را تأیید نکرد؛ پاسخ غیرحساس: "
            + diagnostic_text[:1000]
        )

    return result

# HMB_GHASEDAK_CURRENT_REST_API_V1
def _casefold_mapping(value):
    if not isinstance(value, dict):
        return {}
    return {str(key).casefold(): item for key, item in value.items()}


def _safe_ghasedak_diagnostic(value, *, secrets_to_redact=()):
    diagnostic = str(value or "")
    for secret in secrets_to_redact:
        secret = str(secret or "")
        if secret:
            diagnostic = diagnostic.replace(secret, "[REDACTED]")
    return " ".join(diagnostic.split())[:500]


def _ghasedak_status_explanation(status_code):
    try:
        code = int(status_code)
    except (TypeError, ValueError):
        return ""
    return {
        401: "کلید API نامعتبر است یا حساب قاصدک فعال نیست.",
        412: "خط فرستنده یا مجوز استفاده از آن خط/سرویس معتبر یا فعال نیست.",
        416: "IP خروجی VPS با IPهای مجاز وب‌سرویس قاصدک مطابقت ندارد.",
        418: "اعتبار حساب قاصدک برای ارسال کافی نیست.",
        422: "متن پیام شامل کاراکتر غیرمجاز است.",
        428: "قالب پیام معتبر نیست.",
        429: "پارامتر اجباری وب‌سرویس ارسال نشده است.",
    }.get(code, "")


def _send_ghasedak_v1_single_sms(*, mobile, message, sensitive_values=()):
    """Send a plain-text SMS through Ghasedak's current REST API."""
    api_key = str(getattr(settings, "GHASEDAK_API_KEY", "") or "").strip()
    if not api_key or api_key.startswith("REPLACE_WITH"):
        raise ImproperlyConfigured("GHASEDAK_API_KEY تنظیم نشده است.")

    line_number = str(
        getattr(settings, "GHASEDAK_SENDER_NUMBER", "") or ""
    ).strip()
    timeout = float(getattr(settings, "GHASEDAK_TIMEOUT", 15))
    endpoint = (
        "https://gateway.ghasedak.me/rest/api/v1/WebService/SendSingleSMS"
    )

    payload = {
        "message": str(message),
        "receptor": str(mobile),
        "udh": False,
    }
    # Ghasedak chooses the account's highest-priority line when lineNumber
    # is omitted. Set this only when an explicit permitted sender is configured.
    if line_number:
        payload["lineNumber"] = line_number

    request = Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "ApiKey": api_key,
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "Cache-Control": "no-cache",
        },
        method="POST",
    )
    secrets_to_redact = (api_key, str(mobile), str(message), *sensitive_values)

    try:
        with urlopen(request, timeout=timeout) as response:
            http_status = getattr(response, "status", response.getcode())
            response_body = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        try:
            provider_body = exc.read().decode("utf-8", errors="replace")
            provider_data = _casefold_mapping(json.loads(provider_body))
        except Exception:
            provider_data = {}
        provider_status = provider_data.get("statuscode")
        provider_message = _safe_ghasedak_diagnostic(
            provider_data.get("message"),
            secrets_to_redact=secrets_to_redact,
        )
        explanation = _ghasedak_status_explanation(provider_status)
        details = "; ".join(
            part for part in (
                f"HTTP={exc.code}",
                f"StatusCode={provider_status}" if provider_status is not None else "",
                explanation,
                provider_message,
            ) if part
        )
        raise RuntimeError(
            "قاصدک درخواست ارسال تکی را رد کرد: " + details
        ) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(
            "ارتباط HTTPS با وب‌سرویس فعلی قاصدک برقرار نشد."
        ) from exc

    if not 200 <= http_status < 300:
        raise RuntimeError(
            f"وب‌سرویس قاصدک درخواست را با HTTP {http_status} رد کرد."
        )

    try:
        result = json.loads(response_body)
    except (json.JSONDecodeError, TypeError) as exc:
        diagnostic = _safe_ghasedak_diagnostic(
            response_body,
            secrets_to_redact=secrets_to_redact,
        )
        raise RuntimeError(
            "پاسخ وب‌سرویس فعلی قاصدک JSON معتبر نیست: " + diagnostic
        ) from exc

    normalized = _casefold_mapping(result)
    response_data = _casefold_mapping(normalized.get("data"))
    provider_status = normalized.get("statuscode")
    provider_message = _safe_ghasedak_diagnostic(
        normalized.get("message"),
        secrets_to_redact=secrets_to_redact,
    )
    message_id = (
        response_data.get("messageid")
        or normalized.get("messageid")
    )

    if (
        normalized.get("issuccess") is not True
        or str(provider_status) != "200"
        or message_id in (None, "")
    ):
        explanation = _ghasedak_status_explanation(provider_status)
        details = "; ".join(
            part for part in (
                f"StatusCode={provider_status}" if provider_status is not None else "",
                explanation,
                provider_message,
            ) if part
        )
        raise RuntimeError(
            "قاصدک ارسال پیامک را تأیید نکرد: " + (details or "پاسخ نامعتبر")
        )

    return result


def send_ghasedak_single_sms(*, mobile, code):
    """Send the member-login OTP through Ghasedak REST API v1."""
    message = (
        f"کد ورود شما به سامانه ابلاغ کانون وکلای دادگستری همدان: {code}\n"
        "این کد تا ۲ دقیقه معتبر است. آن را در اختیار دیگران قرار ندهید.\n"
        "لغو11"
    )
    return _send_ghasedak_v1_single_sms(
        mobile=mobile,
        message=message,
        sensitive_values=(code,),
    )


def send_ghasedak_staff_password_reset_sms(*, mobile, code):
    """Send a staff password-reset code through Ghasedak REST API v1."""
    message = (
        f"کد بازیابی رمز عبور کارکنان سامانه ابلاغ کانون وکلای دادگستری همدان: {code}\n"
        "این کد تا ۵ دقیقه معتبر است. آن را در اختیار دیگران قرار ندهید.\n"
        "لغو11"
    )
    return _send_ghasedak_v1_single_sms(
        mobile=mobile,
        message=message,
        sensitive_values=(code,),
    )


def send_ghasedak_tracking_sms(
    *,
    mobile: str,
    tracking_code: str,
    member_type: str,
    rejection_reason: str | None = None,
) -> dict:
    """Send tracking or rejection SMS through the same Ghasedak v2 endpoint used by OTP."""
    salutations = {
        "lawyer": "وکیل محترم",
        "trainee": "کارآموز محترم",
    }

    member_type = str(member_type or "").strip().lower()
    salutation = salutations.get(member_type)
    if not salutation:
        raise ValueError("نوع عضو برای ارسال پیامک معتبر نیست.")

    mobile = str(mobile or "").strip()
    tracking_code = str(tracking_code or "").strip()
    if not mobile:
        raise ValueError("شماره موبایل گیرنده مشخص نشده است.")
    if not tracking_code:
        raise ValueError("کد پیگیری درخواست مشخص نشده است.")

    api_key = str(getattr(settings, "GHASEDAK_API_KEY", "") or "").strip()
    sender_number = str(os.environ.get("GHASEDAK_SENDER_NUMBER", "") or "").strip()
    try:
        timeout = float(getattr(settings, "GHASEDAK_TIMEOUT", 15))
    except (TypeError, ValueError) as exc:
        raise ImproperlyConfigured("مقدار GHASEDAK_TIMEOUT معتبر نیست.") from exc

    if not api_key:
        raise ImproperlyConfigured("GHASEDAK_API_KEY تنظیم نشده است.")
    if not sender_number:
        raise ImproperlyConfigured("GHASEDAK_SENDER_NUMBER تنظیم نشده است.")
    if timeout <= 0:
        raise ImproperlyConfigured("مقدار GHASEDAK_TIMEOUT باید مثبت باشد.")

    if rejection_reason is not None:
        rejection_reason = " ".join(str(rejection_reason).split())[:100]
        if not rejection_reason:
            raise ValueError("علت رد درخواست برای پیامک مشخص نشده است.")
        message = (
            f"{salutation}، درخواست شما با کد پیگیری {tracking_code} رد شد.\n"
            f"علت: {rejection_reason}\n"
            "برای مشاهده جزئیات، به سامانه ابلاغ کانون وکلای دادگستری همدان مراجعه کنید.\n"
            "لغو11"
        )
    else:
        message = (
            f"{salutation}، درخواست شما در سامانه ابلاغ "
            "کانون وکلای دادگستری همدان ثبت شد.\n"
            f"کد پیگیری: {tracking_code}\n"
            "برای پیگیری درخواست، این کد را نزد خود نگه دارید.\n"
            "لغو11"
        )

    # Use the exact v2 single-SMS endpoint, API key header, sender parameter,
    # and form encoding already used by the working member OTP implementation.
    endpoint = "https://api.ghasedaksms.com/v2/sms/send/simple"
    form_data = urlencode(
        {
            "message": message,
            "sender": sender_number,
            "receptor": mobile,
        }
    ).encode("utf-8")
    request = Request(
        endpoint,
        data=form_data,
        headers={
            "apikey": api_key,
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "Cache-Control": "no-cache",
        },
        method="POST",
    )

    def safe_text(value):
        diagnostic = str(value or "")
        for secret in (api_key, mobile, tracking_code, sender_number, message):
            if secret:
                diagnostic = diagnostic.replace(secret, "[REDACTED]")
        return diagnostic[:1000]

    try:
        with urlopen(request, timeout=timeout) as response:
            http_status = getattr(response, "status", response.getcode())
            response_body = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        try:
            provider_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            provider_body = ""
        diagnostic = safe_text(provider_body)
        if 400 <= exc.code < 500 and exc.code != 408:
            raise GhasedakRejectedError(
                f"قاصدک ارسال پیامک را با HTTP {exc.code} رد کرد؛ پاسخ: {diagnostic}"
            ) from exc
        raise RuntimeError(
            f"خطای HTTP از وب‌سرویس قاصدک: {exc.code}؛ پاسخ: {diagnostic}"
        ) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("ارتباط با وب‌سرویس ارسال تکی قاصدک برقرار نشد.") from exc

    if not 200 <= http_status < 300:
        if 400 <= http_status < 500 and http_status != 408:
            raise GhasedakRejectedError(
                f"قاصدک ارسال پیامک را با HTTP {http_status} رد کرد."
            )
        raise RuntimeError(f"قاصدک ارسال پیامک را با HTTP {http_status} پاسخ داد.")

    try:
        result = json.loads(response_body)
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError(
            "پاسخ JSON وب‌سرویس ارسال تکی قاصدک معتبر نیست: " + safe_text(response_body)
        ) from exc

    if not isinstance(result, dict):
        raise RuntimeError("ساختار پاسخ وب‌سرویس ارسال تکی قاصدک نامعتبر است.")

    provider_result = str(result.get("result", "")).strip().casefold()
    try:
        message_id = int(result.get("messageids"))
    except (TypeError, ValueError):
        message_id = None

    # This is the same acceptance contract used by send_ghasedak_single_sms.
    if provider_result != "success" or message_id is None or message_id <= 1000:
        diagnostic = {
            "result": result.get("result"),
            "messageids": result.get("messageids"),
            "message": result.get("message"),
        }
        raise GhasedakRejectedError(
            "قاصدک ارسال پیامک را تأیید نکرد؛ پاسخ غیرحساس: "
            + safe_text(json.dumps(diagnostic, ensure_ascii=False, default=str))
        )

    return {"message_id": str(message_id)}


def send_ghasedak_rejection_sms(*, mobile: str, tracking_code: str, member_type: str, reason: str) -> dict:
    """Send a rejected-request SMS through the same configured Ghasedak gateway."""
    reason = " ".join(str(reason or "").split())[:100]
    if not reason:
        raise ValueError("علت رد درخواست برای پیامک مشخص نشده است.")
    return send_ghasedak_tracking_sms(
        mobile=mobile,
        tracking_code=tracking_code,
        member_type=member_type,
        rejection_reason=reason,
    )


# HMB_LAWYER_NOTIFICATIONS_RETURN_SMS_V1

def send_ghasedak_returned_sms(*, mobile: str, tracking_code: str, member_type: str) -> dict:
    """Send a short SMS when an online request is returned for correction."""
    salutations = {
        "lawyer": "وکیل محترم",
        "trainee": "کارآموز محترم",
    }
    member_type = str(member_type or "").strip().lower()
    salutation = salutations.get(member_type)
    if not salutation:
        raise ValueError("نوع عضو برای ارسال پیامک معتبر نیست.")

    mobile = str(mobile or "").strip()
    tracking_code = str(tracking_code or "").strip()
    if not mobile:
        raise ValueError("شماره موبایل گیرنده مشخص نشده است.")
    if not tracking_code:
        raise ValueError("کد پیگیری درخواست مشخص نشده است.")

    api_key = str(getattr(settings, "GHASEDAK_API_KEY", "") or "").strip()
    sender_number = str(os.environ.get("GHASEDAK_SENDER_NUMBER", "") or "").strip()
    try:
        timeout = float(getattr(settings, "GHASEDAK_TIMEOUT", 15))
    except (TypeError, ValueError) as exc:
        raise ImproperlyConfigured("مقدار GHASEDAK_TIMEOUT معتبر نیست.") from exc
    if not api_key:
        raise ImproperlyConfigured("GHASEDAK_API_KEY تنظیم نشده است.")
    if not sender_number:
        raise ImproperlyConfigured("GHASEDAK_SENDER_NUMBER تنظیم نشده است.")
    if timeout <= 0:
        raise ImproperlyConfigured("مقدار GHASEDAK_TIMEOUT باید مثبت باشد.")

    # Do not include the return reason or any sensitive request content in SMS.
    message = (
        f"{salutation}، درخواست شما با کد پیگیری {tracking_code} برای رفع نقص عودت شد.\n"
        "برای مشاهده توضیحات و تکمیل مدارک وارد سامانه ابلاغ کانون وکلای دادگستری همدان شوید.\n"
        "لغو11"
    )
    endpoint = "https://api.ghasedaksms.com/v2/sms/send/simple"
    form_data = urlencode({
        "message": message,
        "sender": sender_number,
        "receptor": mobile,
    }).encode("utf-8")
    request = Request(
        endpoint,
        data=form_data,
        headers={
            "apikey": api_key,
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "Cache-Control": "no-cache",
        },
        method="POST",
    )

    def safe_text(value):
        diagnostic = str(value or "")
        for secret in (api_key, mobile, tracking_code, sender_number, message):
            if secret:
                diagnostic = diagnostic.replace(secret, "[REDACTED]")
        return diagnostic[:1000]

    try:
        with urlopen(request, timeout=timeout) as response:
            http_status = getattr(response, "status", None)
            if http_status is None:
                http_status = response.getcode()
            response_body = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        try:
            provider_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            provider_body = ""
        diagnostic = safe_text(provider_body)
        if 400 <= exc.code < 500 and exc.code != 408:
            raise GhasedakRejectedError(
                f"قاصدک ارسال پیامک عودت را با HTTP {exc.code} رد کرد؛ پاسخ: {diagnostic}"
            ) from exc
        raise RuntimeError(f"خطای HTTP از وب‌سرویس پیامک عودت: {exc.code}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("ارتباط با وب‌سرویس پیامک قاصدک برقرار نشد.") from exc

    if not 200 <= http_status < 300:
        if 400 <= http_status < 500 and http_status != 408:
            raise GhasedakRejectedError(f"قاصدک ارسال پیامک عودت را با HTTP {http_status} رد کرد.")
        raise RuntimeError(f"قاصدک پیامک عودت را با HTTP {http_status} پاسخ داد.")

    try:
        result = json.loads(response_body)
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError("پاسخ JSON وب‌سرویس پیامک عودت معتبر نیست: " + safe_text(response_body)) from exc
    if not isinstance(result, dict):
        raise RuntimeError("ساختار پاسخ وب‌سرویس پیامک عودت نامعتبر است.")

    provider_result = str(result.get("result", "")).strip().casefold()
    try:
        message_id = int(result.get("messageids"))
    except (TypeError, ValueError):
        message_id = None
    if provider_result != "success" or message_id is None or message_id <= 1000:
        diagnostic = {
            "result": result.get("result"),
            "messageids": result.get("messageids"),
            "message": result.get("message"),
        }
        raise GhasedakRejectedError(
            "قاصدک ارسال پیامک عودت را تأیید نکرد؛ پاسخ غیرحساس: "
            + safe_text(json.dumps(diagnostic, ensure_ascii=False, default=str))
        )
    return {"message_id": str(message_id)}

# HMB_INTERNAL_SMS_BACKEND_V1
from .internal_sms_backends import install_internal_sms_wrappers as _hmb_install_internal_sms_wrappers
_hmb_install_internal_sms_wrappers(globals())
