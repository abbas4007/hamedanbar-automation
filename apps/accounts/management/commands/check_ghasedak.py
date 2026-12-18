from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        "Check Ghasedak API credentials and outbound-IP authorization "
        "without sending an SMS."
    )

    def handle(self, *args, **options):
        api_key = str(getattr(settings, "GHASEDAK_API_KEY", "") or "").strip()
        if not api_key or api_key.startswith("REPLACE_WITH"):
            raise CommandError(
                "GHASEDAK_API_KEY در محیط اجرای Django تنظیم نشده است."
            )

        endpoint = (
            "https://gateway.ghasedak.me/rest/api/v1/WebService/"
            "GetAccountInformation"
        )
        request = Request(
            endpoint,
            headers={"ApiKey": api_key, "Accept": "application/json"},
            method="GET",
        )
        timeout = float(getattr(settings, "GHASEDAK_TIMEOUT", 15))

        try:
            with urlopen(request, timeout=timeout) as response:
                http_status = getattr(response, "status", response.getcode())
                body = response.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            provider = self._parse(body)
            code = provider.get("statuscode")
            message = str(provider.get("message") or "").replace(api_key, "[REDACTED]")[:300]
            raise CommandError(
                self._failure_message(exc.code, code, message)
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise CommandError(
                "اتصال HTTPS از کانتینر web به درگاه قاصدک برقرار نشد؛ "
                "DNS، مسیر خروجی، TLS و فایروال VPS باید بررسی شوند."
            ) from exc

        if not 200 <= http_status < 300:
            raise CommandError(
                f"درگاه قاصدک پاسخ HTTP {http_status} برگرداند."
            )

        provider = self._parse(body)
        code = provider.get("statuscode")
        message = str(provider.get("message") or "").replace(api_key, "[REDACTED]")[:300]
        if provider.get("issuccess") is not True or str(code) != "200":
            raise CommandError(self._failure_message(http_status, code, message))

        data = provider.get("data")
        data = (
            {str(key).casefold(): value for key, value in data.items()}
            if isinstance(data, dict) else {}
        )
        plan = str(data.get("plan") or "")
        suffix = f"؛ پلن: {plan}" if plan else ""
        self.stdout.write(
            self.style.SUCCESS(
                f"اتصال قاصدک موفق است؛ HTTP {http_status}، StatusCode {code}{suffix}. "
                "این بررسی هیچ پیامکی ارسال نکرد."
            )
        )

    @staticmethod
    def _parse(body):
        try:
            parsed = json.loads(body)
        except (json.JSONDecodeError, TypeError):
            return {}
        if not isinstance(parsed, dict):
            return {}
        return {str(key).casefold(): value for key, value in parsed.items()}

    @staticmethod
    def _failure_message(http_status, provider_code, provider_message):
        try:
            code = int(provider_code)
        except (TypeError, ValueError):
            code = None
        if code == 416:
            explanation = (
                "IP عمومی خروجی VPS که قاصدک می‌بیند با فهرست IPهای مجاز "
                "مطابقت ندارد؛ IP خروجی را از داخل همان کانتینر بررسی کنید."
            )
        elif code == 401:
            explanation = "API Key نامعتبر است یا حساب وب‌سرویس قاصدک فعال نیست."
        elif code == 412:
            explanation = "حساب به سرویس اطلاعات حساب یا وب‌سرویس دسترسی ندارد."
        else:
            explanation = "قاصدک درخواست بررسی حساب را نپذیرفت."
        details = "; ".join(
            item for item in (
                f"HTTP {http_status}",
                f"StatusCode {provider_code}" if provider_code is not None else "",
                explanation,
                provider_message,
            ) if item
        )
        return details
