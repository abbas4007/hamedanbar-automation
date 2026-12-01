from __future__ import annotations

import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "apps" / "accounts" / "sms_backends.py"
SETTINGS = ROOT / "hmdbareblagh" / "settings.py"
TEST = ROOT / "apps" / "accounts" / "test_ghasedak_staff_sms_backend.py"

BACKEND_FUNCTION = r'''


def send_ghasedak_staff_password_reset_sms(*, mobile, code):
    """Send a staff password-reset code using the association's dedicated line."""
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
        {"message": message, "sender": sender_number, "receptor": mobile}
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
        text = str(value or "")
        for secret in (api_key, sender_number, mobile, str(code), message):
            if secret:
                text = text.replace(secret, "[REDACTED]")
        return text[:1000]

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
            f"قاصدک ارسال پیامک بازیابی رمز را با HTTP {exc.code} رد کرد: "
            f"{_safe_provider_text(provider_body)}"
        ) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(
            f"ارتباط با وب‌سرویس ارسال پیامک بازیابی رمز برقرار نشد ({type(exc).__name__})."
        ) from exc

    if not 200 <= http_status < 300:
        raise RuntimeError(f"قاصدک درخواست بازیابی رمز را با HTTP {http_status} رد کرد.")

    try:
        result = json.loads(response_body)
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError(
            "پاسخ وب‌سرویس ارسال پیامک بازیابی رمز JSON معتبر نیست: "
            + _safe_provider_text(response_body)
        ) from exc

    if not isinstance(result, dict):
        raise RuntimeError("ساختار پاسخ وب‌سرویس پیامک بازیابی رمز معتبر نیست.")

    try:
        message_id = int(result.get("messageids"))
    except (TypeError, ValueError):
        message_id = None

    if (
        str(result.get("result", "")).strip().casefold() != "success"
        or message_id is None
        or message_id <= 1000
    ):
        diagnostic = {
            "result": result.get("result"),
            "messageids": result.get("messageids"),
            "message": result.get("message"),
        }
        raise RuntimeError(
            "قاصدک ارسال پیامک بازیابی رمز را تأیید نکرد: "
            + _safe_provider_text(json.dumps(diagnostic, ensure_ascii=False, default=str))
        )

    return result
'''

TEST_SOURCE = r'''import os
from urllib.parse import parse_qs
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.accounts.sms_backends import send_ghasedak_staff_password_reset_sms
from apps.accounts.staff_password_reset_services import _send_staff_password_reset_sms


class _FakeResponse:
    status = 200

    def __init__(self, body):
        self._body = body.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return self._body


@override_settings(GHASEDAK_API_KEY="test-api-key", GHASEDAK_TIMEOUT=7)
class GhasedakStaffPasswordResetBackendTests(SimpleTestCase):
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"})
    @patch("apps.accounts.sms_backends.urlopen")
    def test_sends_staff_reset_message_from_association_line(self, mocked_urlopen):
        mocked_urlopen.return_value = _FakeResponse(
            '{"result":"success","messageids":123456}'
        )

        result = send_ghasedak_staff_password_reset_sms(
            mobile="09123456789", code="123456"
        )

        self.assertEqual(result["result"], "success")
        request = mocked_urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.ghasedaksms.com/v2/sms/send/simple")
        payload = parse_qs(request.data.decode("utf-8"))
        self.assertEqual(payload["sender"], ["100022029"])
        self.assertEqual(payload["receptor"], ["09123456789"])
        self.assertIn("کد بازیابی رمز عبور کارکنان", payload["message"][0])
        self.assertIn("123456", payload["message"][0])
        self.assertIn("لغو11", payload["message"][0])

    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"})
    @patch("apps.accounts.sms_backends.urlopen")
    def test_provider_rejection_is_reported(self, mocked_urlopen):
        mocked_urlopen.return_value = _FakeResponse(
            '{"result":"error","messageids":0,"message":"invalid sender"}'
        )
        with self.assertRaisesRegex(RuntimeError, "ارسال پیامک بازیابی رمز را تأیید نکرد"):
            send_ghasedak_staff_password_reset_sms(
                mobile="09123456789", code="123456"
            )

    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": ""})
    def test_missing_sender_is_rejected_before_network_call(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_staff_password_reset_sms(
                mobile="09123456789", code="123456"
            )

    @override_settings(
        STAFF_PASSWORD_RESET_SMS_BACKEND=(
            "apps.accounts.sms_backends.send_ghasedak_staff_password_reset_sms"
        )
    )
    @patch("apps.accounts.sms_backends.send_ghasedak_staff_password_reset_sms")
    def test_staff_reset_dispatch_uses_dedicated_provider(self, mocked_sender):
        _send_staff_password_reset_sms("09123456789", "123456")
        mocked_sender.assert_called_once_with(
            mobile="09123456789", code="123456"
        )
'''


def backup(path: Path) -> None:
    backup_path = path.with_suffix(path.suffix + ".before_staff_sms_fix.bak")
    if not backup_path.exists():
        shutil.copy2(path, backup_path)


def main() -> None:
    if not BACKEND.exists() or not SETTINGS.exists():
        raise SystemExit("Run this script from the project root (same folder as manage.py).")

    backend_text = BACKEND.read_text(encoding="utf-8-sig")
    settings_text = SETTINGS.read_text(encoding="utf-8-sig")

    required_imports = (
        "import os",
        "from urllib.parse import urlencode",
        "import json",
        "from urllib.error import HTTPError, URLError",
        "from urllib.request import Request, urlopen",
        "from django.conf import settings",
        "from django.core.exceptions import ImproperlyConfigured",
    )
    missing = [item for item in required_imports if item not in backend_text]
    if missing:
        raise SystemExit("Required imports missing in sms_backends.py: " + ", ".join(missing))
    if "def send_ghasedak_single_sms(" not in backend_text:
        raise SystemExit("Expected member single-SMS backend not found; no files changed.")

    setting_pattern = re.compile(r"^STAFF_PASSWORD_RESET_SMS_BACKEND\s*=.*$", re.MULTILINE)
    settings_matches = setting_pattern.findall(settings_text)
    if len(settings_matches) != 1:
        raise SystemExit(
            f"Expected exactly one STAFF_PASSWORD_RESET_SMS_BACKEND setting, found {len(settings_matches)}; no files changed."
        )

    desired_setting = (
        'STAFF_PASSWORD_RESET_SMS_BACKEND = '
        '"apps.accounts.sms_backends.send_ghasedak_staff_password_reset_sms"'
    )

    # Prepare all mutations before writing any file.
    new_backend_text = backend_text
    if "def send_ghasedak_staff_password_reset_sms(" not in new_backend_text:
        new_backend_text = new_backend_text.rstrip() + BACKEND_FUNCTION + "\n"
        compile(new_backend_text, str(BACKEND), "exec")

    new_settings_text = setting_pattern.sub(desired_setting, settings_text, count=1)
    if not TEST.exists():
        compile(TEST_SOURCE, str(TEST), "exec")

    if new_backend_text != backend_text:
        backup(BACKEND)
        BACKEND.write_text(new_backend_text, encoding="utf-8-sig")
        print("Added dedicated Ghasedak staff password-reset sender.")
    else:
        print("Dedicated staff sender already exists; left unchanged.")

    if new_settings_text != settings_text:
        backup(SETTINGS)
        SETTINGS.write_text(new_settings_text, encoding="utf-8-sig")
        print("Configured STAFF_PASSWORD_RESET_SMS_BACKEND:", desired_setting.split("=", 1)[1].strip())
    else:
        print("Staff reset setting already configured correctly.")

    if not TEST.exists():
        TEST.write_text(TEST_SOURCE, encoding="utf-8")
        print("Created:", TEST.relative_to(ROOT))
    else:
        print("Existing test file preserved:", TEST.relative_to(ROOT))

    print("\nImportant: this change does not modify staff eligibility, challenge creation, expiry, attempts, session binding, or rate limits.")
    print("The provider sender uses GHASEDAK_SENDER_NUMBER and the same API key as member single-SMS OTP.")


if __name__ == "__main__":
    main()
