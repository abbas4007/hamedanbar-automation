from __future__ import annotations

from pathlib import Path
import textwrap

ROOT = Path(__file__).resolve().parent
BACKEND_PATH = ROOT / "apps" / "accounts" / "sms_backends.py"
SETTINGS_PATH = ROOT / "hmdbareblagh" / "settings.py"
TEST_PATH = ROOT / "apps" / "accounts" / "test_ghasedak_staff_reset_sms.py"

BACKEND_FUNCTION = r'''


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
'''

TEST_SOURCE = r'''import json
import os
from urllib.parse import parse_qs, urlparse
from unittest.mock import MagicMock, patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.accounts.sms_backends import send_ghasedak_staff_password_reset_sms


@override_settings(GHASEDAK_API_KEY="test-ghasedak-key", GHASEDAK_TIMEOUT=7)
class GhasedakStaffPasswordResetSmsTests(SimpleTestCase):
    def _mock_response(self, payload):
        response = MagicMock()
        response.status = 200
        response.getcode.return_value = 200
        response.read.return_value = json.dumps(payload).encode("utf-8")
        return response

    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"})
    @patch("apps.accounts.sms_backends.urlopen")
    def test_sends_reset_message_from_association_line(self, urlopen_mock):
        response = self._mock_response({"result": "success", "messageids": 123456})
        urlopen_mock.return_value.__enter__.return_value = response

        result = send_ghasedak_staff_password_reset_sms(
            mobile="09123456789", code="654321"
        )

        self.assertEqual(result["messageids"], 123456)
        request = urlopen_mock.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.ghasedaksms.com/v2/sms/send/simple")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Apikey"), "test-ghasedak-key")
        payload = parse_qs(request.data.decode("utf-8"))
        self.assertEqual(payload["sender"], ["100022029"])
        self.assertEqual(payload["receptor"], ["09123456789"])
        self.assertIn("بازیابی رمز عبور کارکنان", payload["message"][0])
        self.assertIn("654321", payload["message"][0])
        self.assertTrue(payload["message"][0].rstrip().endswith("لغو11"))

    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"})
    @patch("apps.accounts.sms_backends.urlopen")
    def test_rejects_provider_error_response(self, urlopen_mock):
        response = self._mock_response(
            {"result": "error", "messageids": 9, "message": "invalid sender"}
        )
        urlopen_mock.return_value.__enter__.return_value = response

        with self.assertRaisesRegex(RuntimeError, "تأیید نکرد"):
            send_ghasedak_staff_password_reset_sms(
                mobile="09123456789", code="654321"
            )

    @patch.dict(os.environ, {}, clear=True)
    def test_requires_sender_number(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_staff_password_reset_sms(
                mobile="09123456789", code="654321"
            )

    @override_settings(GHASEDAK_API_KEY="")
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"})
    def test_requires_api_key(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_staff_password_reset_sms(
                mobile="09123456789", code="654321"
            )
'''


def main() -> None:
    for path in (BACKEND_PATH, SETTINGS_PATH):
        if not path.exists():
            raise SystemExit(f"Required project file not found: {path.relative_to(ROOT)}")

    backend = BACKEND_PATH.read_text(encoding="utf-8-sig")
    settings_text = SETTINGS_PATH.read_text(encoding="utf-8-sig")

    if "def send_ghasedak_staff_password_reset_sms(" not in backend:
        backend = backend.rstrip() + BACKEND_FUNCTION + "\n"
        BACKEND_PATH.write_text(backend, encoding="utf-8-sig", newline="")
        print("Added: apps/accounts/sms_backends.py")
    else:
        print("Already present: staff-reset SMS backend (unchanged)")

    setting_line = (
        'STAFF_PASSWORD_RESET_SMS_BACKEND = '
        '"apps.accounts.sms_backends.send_ghasedak_staff_password_reset_sms"'
    )
    lines = settings_text.splitlines()
    matching = [i for i, line in enumerate(lines) if line.strip().startswith("STAFF_PASSWORD_RESET_SMS_BACKEND")]
    if matching:
        current = lines[matching[0]].strip()
        if current != setting_line:
            lines[matching[0]] = setting_line
            settings_text = "\n".join(lines) + "\n"
            SETTINGS_PATH.write_text(settings_text, encoding="utf-8-sig", newline="")
            print("Updated: hmdbareblagh/settings.py")
        else:
            print("Already configured: staff reset SMS backend (unchanged)")
    else:
        anchor = 'OTP_SMS_BACKEND = "apps.accounts.sms_backends.send_ghasedak_single_sms"'
        if anchor not in settings_text:
            raise SystemExit(
                "Could not find the expected OTP_SMS_BACKEND setting; no setting was changed."
            )
        settings_text = settings_text.replace(anchor, anchor + "\n" + setting_line, 1)
        SETTINGS_PATH.write_text(settings_text, encoding="utf-8-sig", newline="")
        print("Added: hmdbareblagh/settings.py")

    if not TEST_PATH.exists():
        TEST_PATH.write_text(TEST_SOURCE, encoding="utf-8-sig", newline="")
        print("Created: apps/accounts/test_ghasedak_staff_reset_sms.py")
    else:
        print("Already exists: apps/accounts/test_ghasedak_staff_reset_sms.py (not overwritten)")

    print("Staff password-reset SMS now uses the dedicated single-SMS backend.")
    print("Member-login OTP backend, staff reset policy, expiry and attempt limits were not changed.")
    print("Sender is read from GHASEDAK_SENDER_NUMBER; API key remains in environment settings.")


if __name__ == "__main__":
    main()
