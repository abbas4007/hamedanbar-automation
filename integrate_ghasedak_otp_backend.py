from __future__ import annotations

import textwrap
from pathlib import Path

ROOT = Path.cwd()
BACKEND_FILE = ROOT / "apps" / "accounts" / "sms_backends.py"
SETTINGS_FILE = ROOT / "hmdbareblagh" / "settings.py"
TEST_FILE = ROOT / "apps" / "accounts" / "test_sms_backends.py"

for path in (BACKEND_FILE, SETTINGS_FILE):
    if not path.is_file():
        raise SystemExit(f"Required project file not found: {path}")

backend = BACKEND_FILE.read_text(encoding="utf-8-sig")
settings = SETTINGS_FILE.read_text(encoding="utf-8-sig")

# Avoid overwriting an unrelated implementation if a previous patch was edited.
marker_candidates = (
    "# Ghasedak transactional OTP SMS backend",
    "# Ghasedak OTP backend (legacy verify API)",
)
marker_positions = [backend.find(marker) for marker in marker_candidates]
marker_positions = [position for position in marker_positions if position >= 0]
if marker_positions:
    backend = backend[: min(marker_positions)].rstrip() + "\n"
elif "def send_ghasedak_otp_sms" in backend:
    raise SystemExit(
        "A Ghasedak sender already exists without the expected patch marker. "
        "Review apps/accounts/sms_backends.py manually; no files were changed."
    )

if "OTP_SMS_BACKEND = \"apps.accounts.sms_backends.send_otp_sms\"" not in settings:
    if "OTP_SMS_BACKEND = \"apps.accounts.sms_backends.send_ghasedak_otp_sms\"" not in settings:
        raise SystemExit(
            "Could not locate the expected OTP_SMS_BACKEND setting in "
            "hmdbareblagh/settings.py; no files were changed."
        )

# Add only the standard-library imports needed by the legacy URL-encoded API.
imports = [
    "import json",
    "from urllib.error import HTTPError, URLError",
    "from urllib.parse import urlencode",
    "from urllib.request import Request, urlopen",
]
for statement in imports:
    if statement not in backend:
        backend = statement + "\n" + backend

if "from django.core.exceptions import ImproperlyConfigured" not in backend:
    backend = backend.replace(
        "from django.conf import settings\n",
        "from django.conf import settings\nfrom django.core.exceptions import ImproperlyConfigured\n",
        1,
    )

backend_function = textwrap.dedent('''\


# Ghasedak OTP backend (legacy verify API)
def send_ghasedak_otp_sms(*, mobile, code):
    """Send a member login OTP using Ghasedak's template verify API.

    This matches the legacy endpoint documented in the user's Ghasedak panel:
    POST /v2/send/verify with form fields receptor, type, template and param1.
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
        "https://api.ghasedaksms.com/v2/send/verify",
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

    # The legacy verify API returns a result field; accept only its documented
    # successful value rather than treating every HTTP 200 as a sent message.
    provider_result = result.get("result") if isinstance(result, dict) else None
    if str(provider_result).strip().lower() not in {"success", "successful"}:
        raise RuntimeError("قاصدک ارسال پیامک OTP را تأیید نکرد.")

    return result
''')
backend = backend.rstrip() + backend_function + "\n"

old_setting = 'OTP_SMS_BACKEND = "apps.accounts.sms_backends.send_otp_sms"'
new_settings = textwrap.dedent('''\
GHASEDAK_API_KEY = os.environ.get("GHASEDAK_API_KEY", "").strip()
GHASEDAK_OTP_TEMPLATE = os.environ.get("GHASEDAK_OTP_TEMPLATE", "").strip()
GHASEDAK_TIMEOUT = float(os.environ.get("GHASEDAK_TIMEOUT", "15"))
OTP_SMS_BACKEND = "apps.accounts.sms_backends.send_ghasedak_otp_sms"
# Preserve the existing development-console sender for staff password recovery.
STAFF_PASSWORD_RESET_SMS_BACKEND = "apps.accounts.sms_backends.send_otp_sms"''').strip()

if old_setting in settings:
    if settings.count(old_setting) != 1:
        raise SystemExit("Expected exactly one OTP_SMS_BACKEND setting; no files were changed.")
    settings = settings.replace(old_setting, new_settings, 1)
else:
    # Update settings from the previous (newer REST API) draft, if it was applied.
    start = settings.find('GHASEDAK_API_KEY = os.environ.get("GHASEDAK_API_KEY"')
    end_token = 'STAFF_PASSWORD_RESET_SMS_BACKEND = "apps.accounts.sms_backends.send_otp_sms"'
    end = settings.find(end_token, start) if start >= 0 else -1
    if start < 0 or end < 0:
        raise SystemExit(
            "Could not safely replace prior Ghasedak settings; no files were changed."
        )
    end += len(end_token)
    settings = settings[:start] + new_settings + settings[end:]

new_test = textwrap.dedent('''\
    import json
    from urllib.parse import parse_qs
    from unittest.mock import Mock, patch

    from django.core.exceptions import ImproperlyConfigured
    from django.test import SimpleTestCase, override_settings

    from apps.accounts.sms_backends import send_ghasedak_otp_sms


    @override_settings(
        GHASEDAK_API_KEY="test-api-key",
        GHASEDAK_OTP_TEMPLATE="hmdbareblagh_login_otp",
        GHASEDAK_TIMEOUT=9,
    )
    class GhasedakOtpBackendTests(SimpleTestCase):
        def _mock_response(self, body, status=200):
            response = Mock()
            response.status = status
            response.getcode.return_value = status
            response.read.return_value = json.dumps(body).encode("utf-8")
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            return response

        @patch("apps.accounts.sms_backends.urlopen")
        def test_sends_otp_with_legacy_verify_form_payload(self, urlopen_mock):
            urlopen_mock.return_value = self._mock_response({"result": "success"})

            result = send_ghasedak_otp_sms(mobile="09123456789", code="123456")

            self.assertEqual(result["result"], "success")
            request = urlopen_mock.call_args.args[0]
            self.assertEqual(
                request.full_url,
                "https://api.ghasedaksms.com/v2/send/verify",
            )
            payload = parse_qs(request.data.decode("utf-8"))
            self.assertEqual(payload["receptor"], ["09123456789"])
            self.assertEqual(payload["type"], ["1"])
            self.assertEqual(payload["template"], ["hmdbareblagh_login_otp"])
            self.assertEqual(payload["param1"], ["123456"])
            headers = {key.lower(): value for key, value in request.header_items()}
            self.assertEqual(headers["apikey"], "test-api-key")
            self.assertEqual(
                headers["content-type"],
                "application/x-www-form-urlencoded",
            )
            self.assertEqual(urlopen_mock.call_args.kwargs["timeout"], 9.0)

        @patch("apps.accounts.sms_backends.urlopen")
        def test_provider_rejection_is_not_reported_as_success(self, urlopen_mock):
            urlopen_mock.return_value = self._mock_response({"result": "error"})
            with self.assertRaisesRegex(RuntimeError, "قاصدک"):
                send_ghasedak_otp_sms(mobile="09123456789", code="123456")

        @override_settings(GHASEDAK_API_KEY="")
        def test_missing_api_key_fails_closed(self):
            with self.assertRaises(ImproperlyConfigured):
                send_ghasedak_otp_sms(mobile="09123456789", code="123456")

        @patch(
            "apps.accounts.sms_backends.urlopen",
            side_effect=TimeoutError("network timeout"),
        )
        def test_network_failure_does_not_expose_sensitive_values(self, urlopen_mock):
            with self.assertRaises(RuntimeError) as context:
                send_ghasedak_otp_sms(mobile="09123456789", code="123456")
            self.assertNotIn("123456", str(context.exception))
            self.assertNotIn("09123456789", str(context.exception))
''')

# All validations and transformations are complete; now write the three scoped files.
BACKEND_FILE.write_text(backend, encoding="utf-8-sig", newline="\n")
SETTINGS_FILE.write_text(settings, encoding="utf-8-sig", newline="\n")
TEST_FILE.write_text(new_test, encoding="utf-8-sig", newline="\n")

print("Ghasedak legacy OTP backend configured.")
print("Modified: apps/accounts/sms_backends.py")
print("Modified: hmdbareblagh/settings.py")
print("Created:  apps/accounts/test_sms_backends.py")
print("API: HTTPS POST https://api.ghasedaksms.com/v2/send/verify")
print("Payload: receptor, type=1, template, param1")
print("Staff password-reset SMS remains on the existing console backend.")
print("No third-party package was added; Python standard library is used.")
