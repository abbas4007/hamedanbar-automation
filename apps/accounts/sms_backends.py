from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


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