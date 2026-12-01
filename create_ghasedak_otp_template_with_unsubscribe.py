"""Create a Ghasedak legacy OTP template with the mandatory لغو11 suffix.

Run from the Django project root (the directory containing manage.py):
    python create_ghasedak_otp_template_with_unsubscribe.py

The script uses GHASEDAK_API_KEY from the active Django settings/.env.
It never prints the API key, recipient number, or OTP.
"""
from __future__ import annotations

import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "hmdbareblagh.settings")

try:
    import django
    django.setup()
    from django.conf import settings
except Exception as exc:  # pragma: no cover - startup diagnostics
    print(f"Could not load Django settings: {type(exc).__name__}: {exc}")
    sys.exit(1)

API_KEY = str(getattr(settings, "GHASEDAK_API_KEY", "") or "").strip()
TIMEOUT = float(getattr(settings, "GHASEDAK_TIMEOUT", 15) or 15)

# Template names must be unique and contain no Persian letters.
TEMPLATE_NAME = "hamadanbarotp2026v2"
MESSAGE = (
    "کد ورود شما به سامانه ابلاغ کانون وکلای دادگستری همدان: %param1%\n"
    "این کد تا ۲ دقیقه معتبر است. آن را در اختیار دیگران قرار ندهید.\n"
    "لغو11"
)

if not API_KEY:
    print("GHASEDAK_API_KEY is not configured in the active Django settings/.env.")
    sys.exit(1)

payload = urlencode(
    {
        "template": TEMPLATE_NAME,
        "message": MESSAGE,
        "type": "0",  # Template type: text SMS.
    }
).encode("utf-8")
request = Request(
    "https://api.ghasedaksms.com/v2/sms/otp/create",
    data=payload,
    headers={
        "apikey": API_KEY,
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    },
    method="POST",
)

try:
    with urlopen(request, timeout=TIMEOUT) as response:
        http_status = response.status
        raw_body = response.read().decode("utf-8", errors="replace")
except HTTPError as exc:
    http_status = exc.code
    raw_body = exc.read().decode("utf-8", errors="replace")
except (URLError, TimeoutError, OSError) as exc:
    print(f"Could not connect to Ghasedak: {type(exc).__name__}")
    sys.exit(2)

print("HTTP status:", http_status)
try:
    result = json.loads(raw_body)
except json.JSONDecodeError:
    print("Ghasedak returned a non-JSON response; body omitted for safety.")
    sys.exit(3)

if not isinstance(result, dict):
    print("Unexpected Ghasedak response type:", type(result).__name__)
    sys.exit(3)

# These fields are safe operational metadata. Do not dump headers or settings.
print("Ghasedak result:", result.get("result"))
if result.get("message"):
    print("Ghasedak message:", result.get("message"))
if str(result.get("result", "")).strip().lower() != "success":
    print("Template creation was not confirmed. Do not update .env yet.")
    sys.exit(4)

template_id = result.get("templateid")
print("Template creation confirmed.")
print("Template name:", TEMPLATE_NAME)
print("Template ID:", template_id if template_id is not None else "not returned")
print("Required suffix included: لغو11")
print("Next .env value:")
print(f"GHASEDAK_OTP_TEMPLATE={TEMPLATE_NAME}")
print("Use the new template name only after confirming this template is active/available for OTP send.")
