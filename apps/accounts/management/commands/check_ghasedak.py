from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        "Check reachability of the legacy Ghasedak simple-SMS endpoint without sending an SMS. "
        "An empty request cannot validate an API key."
    )

    def handle(self, *args, **options):
        api_key = str(getattr(settings, "GHASEDAK_API_KEY", "") or "").strip()
        if not api_key or api_key.startswith("REPLACE_WITH"):
            raise CommandError("GHASEDAK_API_KEY در محیط اجرای Django تنظیم نشده است.")

        request = Request(
            "https://api.ghasedaksms.com/v2/sms/send/simple",
            data=urlencode({"message": "", "receptor": ""}).encode("utf-8"),
            headers={
                "apikey": api_key,
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
                "Cache-Control": "no-cache",
            },
            method="POST",
        )
        timeout = float(getattr(settings, "GHASEDAK_TIMEOUT", 15))

        try:
            with urlopen(request, timeout=timeout) as response:
                http_status = getattr(response, "status", None)
                if http_status is None:
                    http_status = response.getcode()
                body = response.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            http_status = exc.code
            body = exc.read().decode("utf-8", errors="replace")
        except (URLError, TimeoutError, OSError) as exc:
            raise CommandError(
                "ارتباط HTTPS از کانتینر web با endpoint قدیمی قاصدک برقرار نشد؛ "
                "DNS، مسیر خروجی، TLS و فایروال VPS باید بررسی شوند."
            ) from exc

        try:
            parsed = json.loads(body)
        except (json.JSONDecodeError, TypeError) as exc:
            raise CommandError(
                f"پاسخ endpoint قاصدک JSON معتبر نیست؛ HTTP {http_status}."
            ) from exc

        # No empty-payload probe can establish that the API key is accepted.
        # It only confirms that the endpoint answered and returned JSON.
        self.stdout.write(
            self.style.SUCCESS(
                f"Endpoint قدیمی قاصدک پاسخ JSON داد؛ HTTP {http_status}. "
                "این بررسی اعتبار API Key یا امکان ارسال پیامک را تأیید نمی‌کند و پیامکی ارسال نشده است."
            )
        )
