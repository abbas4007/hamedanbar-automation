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

# Dedicated single-SMS backend for MEMBER LOGIN OTP only.
# HMB_GHASEDAK_TEMPLATE_OTP_API_V1

def send_ghasedak_single_sms(*, mobile, code):
    """Send the member-login OTP through Ghasedak's template OTP API.

    This is deliberately an OTP/template endpoint, not ordinary single-SMS.
    The configured template must contain the matching ``%param1%`` token.
    Ghasedak's OTP service does not require the account's dedicated sender line.
    """
    import logging

    api_key = str(getattr(settings, "GHASEDAK_API_KEY", "") or "").strip()
    template_name = str(getattr(settings, "GHASEDAK_OTP_TEMPLATE", "") or "").strip()
    timeout = float(getattr(settings, "GHASEDAK_TIMEOUT", 15))
    endpoint = "https://gateway.ghasedak.me/rest/api/v1/WebService/SendOtpWithParams"
    logger = logging.getLogger(__name__)

    if not api_key:
        raise ImproperlyConfigured("GHASEDAK_API_KEY تنظیم نشده است.")
    if not template_name:
        raise ImproperlyConfigured("GHASEDAK_OTP_TEMPLATE تنظیم نشده است.")

    client_reference_id = uuid.uuid4().hex
    payload = {
        "receptors": [
            {
                "mobile": str(mobile),
                "clientReferenceId": client_reference_id,
            }
        ],
        "templateName": template_name,
        "param1": str(code),
        "isVoice": False,
        "udh": False,
    }
    request = Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "ApiKey": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Cache-Control": "no-cache",
        },
        method="POST",
    )

    def safe_text(value):
        diagnostic = str(value or "")
        for secret in (api_key, str(mobile), str(code)):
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
        raise RuntimeError(
            f"قاصدک درخواست OTP را با HTTP {exc.code} رد کرد؛ پاسخ: {safe_text(provider_body)}"
        ) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("ارتباط با وب‌سرویس OTP قاصدک برقرار نشد.") from exc

    if not 200 <= http_status < 300:
        raise RuntimeError(f"قاصدک درخواست OTP را با HTTP {http_status} پاسخ داد.")

    try:
        result = json.loads(response_body)
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError(
            "پاسخ JSON وب‌سرویس OTP قاصدک معتبر نیست: " + safe_text(response_body)
        ) from exc

    if not isinstance(result, dict):
        raise RuntimeError("ساختار پاسخ وب‌سرویس OTP قاصدک نامعتبر است.")

    def get_ci(mapping, key, default=None):
        if not isinstance(mapping, dict):
            return default
        wanted = key.casefold()
        for actual_key, value in mapping.items():
            if str(actual_key).casefold() == wanted:
                return value
        return default

    is_success = get_ci(result, "IsSuccess")
    if is_success not in (True, 1, "true", "True", "1"):
        diagnostic = {
            "status_code": get_ci(result, "StatusCode"),
            "message": get_ci(result, "Message"),
        }
        raise RuntimeError(
            "قاصدک درخواست OTP را نپذیرفت؛ پاسخ غیرحساس: "
            + safe_text(json.dumps(diagnostic, ensure_ascii=False, default=str))
        )

    data = get_ci(result, "Data", {})
    items = get_ci(data, "Items", [])
    first_item = items[0] if isinstance(items, list) and items else {}
    message_id = get_ci(first_item, "MessageId") or get_ci(data, "MessageId")
    if message_id in (None, ""):
        raise RuntimeError(
            "قاصدک موفقیت OTP را اعلام کرد اما شناسه پیامک در پاسخ وجود ندارد؛ "
            "پاسخ غیرحساس: "
            + safe_text(json.dumps({
                "status_code": get_ci(result, "StatusCode"),
                "message": get_ci(result, "Message"),
                "data_keys": sorted(str(key) for key in data.keys()) if isinstance(data, dict) else [],
            }, ensure_ascii=False, default=str))
        )

    logger.info(
        "Ghasedak OTP accepted by provider: message_id=%s client_reference_id=%s",
        str(message_id),
        client_reference_id,
    )
    return {
        "message_id": str(message_id),
        "client_reference_id": client_reference_id,
        "accepted": True,
    }

def send_ghasedak_staff_password_reset_sms(*, mobile, code):
    """Send staff password-reset codes from the association's dedicated line.

    This is deliberately separate from member-login OTP: the sender and API
    transport are shared, but the message text identifies the staff reset flow.
    OTP generation, hashing, expiry and attempt limits remain in the service.
    """
    api_key = getattr(settings, "GHASEDAK_API_KEY", "").strip()
    sender_number = os.environ.get("GHASEDAK_SENDER_NUMBER", "").strip()
    timeout = float(getattr(settings, "GHASEDAK_TIMEOUT", 15))
    endpoint = "https://api.ghasedaksms.com/v2/sms/send/simple"

    if not api_key:
        raise ImproperlyConfigured("GHASEDAK_API_KEY تنظیم نشده است.")
    if not sender_number:
        raise ImproperlyConfigured("GHASEDAK_SENDER_NUMBER تنظیم نشده است.")

    message = (
        f"کد بازیابی رمز عبور کارکنان سامانه ابلاغ کانون وکلای دادگستری همدان: {code}\n"
        "این کد تا ۵ دقیقه معتبر است. آن را در اختیار دیگران قرار ندهید.\n"
        "لغو11"
    )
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

    def _safe_provider_text(value):
        diagnostic = str(value or "")
        for secret in (api_key, mobile, str(code), message):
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
        raise RuntimeError(
            f"قاصدک ارسال پیامک بازیابی رمز را با HTTP {exc.code} رد کرد؛ "
            f"پاسخ: {_safe_provider_text(provider_body)}"
        ) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("ارتباط با وب‌سرویس ارسال تکی قاصدک برقرار نشد.") from exc

    if not 200 <= http_status < 300:
        raise RuntimeError(
            f"قاصدک ارسال پیامک بازیابی رمز را با HTTP {http_status} رد کرد."
        )

    try:
        result = json.loads(response_body)
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError(
            "پاسخ وب‌سرویس ارسال تکی قاصدک قابل‌خواندن نیست: "
            + _safe_provider_text(response_body)
        ) from exc

    if not isinstance(result, dict):
        raise RuntimeError("ساختار پاسخ وب‌سرویس ارسال تکی قاصدک نامعتبر است.")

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
        raise RuntimeError(
            "قاصدک ارسال پیامک بازیابی رمز را تأیید نکرد؛ پاسخ غیرحساس: "
            + _safe_provider_text(
                json.dumps(diagnostic, ensure_ascii=False, default=str)
            )
        )

    return result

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
