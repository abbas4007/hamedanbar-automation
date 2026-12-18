from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        "Validate Ghasedak V2 API-key authentication without sending an SMS. "
        "An empty request is expected to fail field validation."
    )

    def handle(self, *args, **options):
        api_key = str(getattr(settings, "GHASEDAK_API_KEY", "") or "").strip()
        if not api_key or api_key.startswith("REPLACE_WITH"):
            raise CommandError("GHASEDAK_API_KEY در محیط اجرای Django تنظیم نشده است.")

        request = Request(
            "https://api.ghasedak.me/v2/sms/send/simple",
            data=urlencode({}).encode("utf-8"),
            headers={
                "apikey": api_key,
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            method="POST",
        )
        timeout = float(getattr(settings, "GHASEDAK_TIMEOUT", 15))

        try:
            with urlopen(request, timeout=timeout) as response:
                http_status = getattr(response, "status", response.getcode())
                body = response.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            http_status = exc.code
            body = exc.read().decode("utf-8", errors="replace")
        except (URLError, TimeoutError, OSError) as exc:
            raise CommandError(
                "اتصال HTTPS از کانتینر web به API نسخه ۲ قاصدک برقرار نشد؛ "
                "DNS، مسیر خروجی، TLS و فایروال VPS باید بررسی شوند."
            ) from exc

        try:
            parsed = json.loads(body)
        except (json.JSONDecodeError, TypeError) as exc:
            raise CommandError(
                f"پاسخ API قاصدک JSON معتبر نیست؛ HTTP {http_status}."
            ) from exc

        outer = {str(key).casefold(): value for key, value in parsed.items()} if isinstance(parsed, dict) else {}
        result = outer.get("result")
        result = {str(key).casefold(): value for key, value in result.items()} if isinstance(result, dict) else {}
        code = result.get("code")
        message = str(result.get("message") or "")[:300]
        normalized_message = message.casefold()

        try:
            provider_code = int(code)
        except (TypeError, ValueError):
            provider_code = None

        # A 400 response naming both missing required fields proves that the
        # V2 endpoint processed the request and reached request validation.
        expected_validation = (
            http_status == 400
            and provider_code == 400
            and "message" in normalized_message
            and "receptor" in normalized_message
        )
        if expected_validation:
            self.stdout.write(
                self.style.SUCCESS(
                    "API Key توسط endpoint نسخه ۲ رد نشد و درخواست به اعتبارسنجی "
                    "پارامترها رسید؛ HTTP 400 / Validation Error. "
                    "هیچ پیامکی ارسال نشد. این تست مجوز خط فرستنده یا تحویل پیامک را بررسی نمی‌کند."
                )
            )
            return

        if provider_code in {401, 403} or http_status in {401, 403}:
            raise CommandError(
                f"قاصدک احراز هویت API Key را رد کرد؛ HTTP {http_status}, "
                f"ProviderCode {provider_code}: {message}"
            )

        raise CommandError(
            f"پاسخ مورد انتظار برای اعتبارسنجی خالی دریافت نشد؛ "
            f"HTTP {http_status}, ProviderCode {provider_code}: {message}"
        )
