from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string


class SMSBackendNotConfigured(ImproperlyConfigured):
    """Raised when no SMS backend has been configured for OTP delivery."""


def send_otp_sms(mobile, code):
    """Send an OTP using the configured callable backend.

    Configure OTP_SMS_BACKEND with a dotted Python path to a callable that
    accepts keyword arguments: mobile="0912...", code="123456".
    The actual SMS provider credentials should live in environment variables,
    not in this module or in source control.
    """

    backend_path = getattr(settings, "OTP_SMS_BACKEND", None)
    if not backend_path:
        raise SMSBackendNotConfigured(
            "تنظیم OTP_SMS_BACKEND انجام نشده است؛ ارسال پیامک فعال نیست."
        )

    backend = import_string(backend_path)
    return backend(mobile=mobile, code=code)
