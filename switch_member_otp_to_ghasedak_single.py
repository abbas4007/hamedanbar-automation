from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "apps" / "accounts" / "sms_backends.py"
SETTINGS = ROOT / "hmdbareblagh" / "settings.py"
TESTS = ROOT / "apps" / "accounts" / "test_ghasedak_single_sms.py"

for path in (BACKEND, SETTINGS):
    if not path.is_file():
        raise SystemExit(f"ERROR: Required file not found: {path.relative_to(ROOT)}. No changes made.")

backend_source = BACKEND.read_text(encoding="utf-8-sig")
settings_source = SETTINGS.read_text(encoding="utf-8-sig")

if "def send_ghasedak_single_sms" in backend_source:
    raise SystemExit("ERROR: send_ghasedak_single_sms already exists. No files changed.")
if "def send_ghasedak_otp_sms" not in backend_source:
    raise SystemExit("ERROR: Existing OTP backend not found. No files changed.")

otp_setting_pattern = re.compile(
    r'(?m)^OTP_SMS_BACKEND\s*=\s*[\'\"][^\'\"]*[\'\"]\s*$'
)
if len(otp_setting_pattern.findall(settings_source)) != 1:
    raise SystemExit("ERROR: Expected exactly one OTP_SMS_BACKEND assignment in settings.py. No files changed.")

# Preserve rollback copies before making any project changes.
for path in (BACKEND, SETTINGS):
    backup = path.with_name(path.name + ".before_member_single_sms.bak")
    if not backup.exists():
        backup.write_text(path.read_text(encoding="utf-8-sig"), encoding="utf-8")

if not re.search(r"(?m)^import os\s*$", backend_source):
    backend_source = "import os\n" + backend_source

single_sms_backend = r'''

# Dedicated single-SMS backend for MEMBER LOGIN OTP only.
def send_ghasedak_single_sms(*, mobile, code):
    """Send a Django-generated OTP from the association's dedicated line.

    The OTP lifecycle remains in apps.accounts.services. This function only
    submits the message to Ghasedak's single-SMS endpoint.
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
        f"کد ورود شما به سامانه ابلاغ کانون وکلای دادگستری همدان: {code}\n"
        "این کد تا ۲ دقیقه معتبر است. آن را در اختیار دیگران قرار ندهید.\n"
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

    def safe_text(value):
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
            f"قاصدک ارسال تکی را با HTTP {exc.code} رد کرد؛ پاسخ: {safe_text(provider_body)}"
        ) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("ارتباط با وب‌سرویس ارسال تکی قاصدک برقرار نشد.") from exc

    if not 200 <= http_status < 300:
        raise RuntimeError(f"قاصدک ارسال تکی را با HTTP {http_status} رد کرد.")

    try:
        result = json.loads(response_body)
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError(
            "پاسخ وب‌سرویس ارسال تکی قاصدک قابل‌خواندن نیست: " + safe_text(response_body)
        ) from exc

    if not isinstance(result, dict):
        raise RuntimeError("ساختار پاسخ وب‌سرویس ارسال تکی قاصدک نامعتبر است.")

    provider_result = str(result.get("result", "")).strip().casefold()
    try:
        message_id = int(result.get("messageids"))
    except (TypeError, ValueError):
        message_id = None

    # Ghasedak's v2 single-send documentation defines messageids > 1000
    # as an accepted send; lower values are provider error codes.
    if provider_result != "success" or message_id is None or message_id <= 1000:
        diagnostic = {
            "result": result.get("result"),
            "messageids": result.get("messageids"),
            "message": result.get("message"),
        }
        raise RuntimeError(
            "قاصدک ارسال پیامک را تأیید نکرد؛ پاسخ غیرحساس: "
            + safe_text(json.dumps(diagnostic, ensure_ascii=False, default=str))
        )

    return result
'''

# Append the new member-login backend. Keep the previous OTP/template backend intact.
backend_source = backend_source.rstrip() + single_sms_backend + "\n"

new_otp_assignment = 'OTP_SMS_BACKEND = "apps.accounts.sms_backends.send_ghasedak_single_sms"'
settings_source = otp_setting_pattern.sub(new_otp_assignment, settings_source, count=1)

# The staff password-reset service has its own optional backend hook. Pin it to
# the previous backend when no explicit override exists, so this member-login
# sender switch does not silently change staff reset SMS content/routing.
staff_setting_pattern = re.compile(r"(?m)^STAFF_PASSWORD_RESET_SMS_BACKEND\s*=")
if not staff_setting_pattern.search(settings_source):
    settings_source = settings_source.replace(
        new_otp_assignment,
        new_otp_assignment
        + '\nSTAFF_PASSWORD_RESET_SMS_BACKEND = "apps.accounts.sms_backends.send_ghasedak_otp_sms"',
        1,
    )
    staff_setting_action = "added explicit staff-reset backend pointing to the previous OTP backend"
else:
    staff_setting_action = "existing STAFF_PASSWORD_RESET_SMS_BACKEND setting preserved"

# Focused tests for the new single-SMS sender.
test_source = r'''import os
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.accounts.sms_backends import send_ghasedak_single_sms


class GhasedakSingleSmsBackendTests(SimpleTestCase):
    @override_settings(GHASEDAK_API_KEY="test-api-key", GHASEDAK_TIMEOUT=7)
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"}, clear=False)
    @patch("apps.accounts.sms_backends.urlopen")
    def test_sends_from_association_line(self, mocked_urlopen):
        response = MagicMock()
        response.status = 200
        response.read.return_value = b'{"result":"success","messageids":11509774}'
        response.__enter__.return_value = response
        mocked_urlopen.return_value = response

        result = send_ghasedak_single_sms(mobile="09123456789", code="123456")

        self.assertEqual(result["messageids"], 11509774)
        request = mocked_urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.ghasedaksms.com/v2/sms/send/simple")
        self.assertEqual(request.get_method(), "POST")
        body = parse_qs(request.data.decode("utf-8"))
        self.assertEqual(body["sender"], ["100022029"])
        self.assertEqual(body["receptor"], ["09123456789"])
        self.assertIn("123456", body["message"][0])
        self.assertTrue(body["message"][0].endswith("لغو11"))
        self.assertEqual(request.get_header("Apikey"), "test-api-key")
        self.assertNotIn("template", body)
        self.assertNotIn("param1", body)

    @override_settings(GHASEDAK_API_KEY="test-api-key")
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"}, clear=False)
    @patch("apps.accounts.sms_backends.urlopen")
    def test_provider_error_is_not_success(self, mocked_urlopen):
        response = MagicMock()
        response.status = 200
        response.read.return_value = b'{"result":"error","messageids":7,"message":"invalid sender"}'
        response.__enter__.return_value = response
        mocked_urlopen.return_value = response

        with self.assertRaisesRegex(RuntimeError, "invalid sender"):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")

    @override_settings(GHASEDAK_API_KEY="test-api-key")
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": ""}, clear=False)
    def test_requires_sender_number(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")

    @override_settings(GHASEDAK_API_KEY="")
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"}, clear=False)
    def test_requires_api_key(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")

    @override_settings(GHASEDAK_API_KEY="test-api-key")
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"}, clear=False)
    @patch("apps.accounts.sms_backends.urlopen", side_effect=TimeoutError("timeout"))
    def test_transport_failure_is_reported(self, mocked_urlopen):
        with self.assertRaisesRegex(RuntimeError, "ارتباط با وب‌سرویس"):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")
'''

if TESTS.exists():
    raise SystemExit("ERROR: test_ghasedak_single_sms.py already exists. No project files changed; inspect it before retrying.")

# Write only after all checks and generated content are ready.
BACKEND.write_text(backend_source, encoding="utf-8")
SETTINGS.write_text(settings_source, encoding="utf-8")
TESTS.write_text(test_source, encoding="utf-8")

print("Configured member-login OTP to use Ghasedak single-SMS API.")
print("Updated: apps/accounts/sms_backends.py")
print("Updated: hmdbareblagh/settings.py")
print("Created: apps/accounts/test_ghasedak_single_sms.py")
print(f"Staff reset: {staff_setting_action}.")
print("Endpoint: https://api.ghasedaksms.com/v2/sms/send/simple")
print("Payload fields: message, sender, receptor; header: apikey")
print("OTP lifecycle and rate limits were not changed.")
print("Backup files were created next to the two modified Python files.")
