from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import ValidationError

from apps.secretariat.clamav import (
    ClamAVUnavailable,
    MalwareDetected,
    ping_clamav,
    scan_uploaded_file,
)


# EICAR is a harmless industry-standard antivirus test signature, not a
# functioning virus. It is used only in this in-memory scanner self-test.
_EICAR_TEST_STRING = (
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
)


class Command(BaseCommand):
    help = "بررسی اتصال به ClamAV و در صورت درخواست، آزمایش تشخیص امضای EICAR"

    def add_arguments(self, parser):
        parser.add_argument(
            "--self-test",
            action="store_true",
            help="ارسال امضای بی‌خطر EICAR به اسکنر و تأیید تشخیص آن؛ هیچ فایلی ذخیره نمی‌شود.",
        )

    def handle(self, *args, **options):
        if not getattr(settings, "CLAMAV_ENABLED", False):
            raise CommandError("CLAMAV_ENABLED فعال نیست؛ ابتدا تنظیمات ضدویروس را فعال کنید.")

        try:
            ping_clamav()
        except ClamAVUnavailable as exc:
            raise CommandError("اتصال به ClamAV برقرار نشد: " + "; ".join(exc.messages)) from exc

        self.stdout.write(self.style.SUCCESS("اتصال clamd برقرار است (PING/PONG موفق)."))
        if not options["self_test"]:
            return

        test_upload = SimpleUploadedFile(
            "clamav-eicar-self-test.txt",
            _EICAR_TEST_STRING,
            content_type="text/plain",
        )
        try:
            scan_uploaded_file(
                test_upload,
                expected_size=len(_EICAR_TEST_STRING),
                original_name=test_upload.name,
            )
        except MalwareDetected:
            self.stdout.write(self.style.SUCCESS("آزمایش EICAR موفق بود؛ ضدویروس امضای آزمایشی را تشخیص داد."))
            return
        except ValidationError as exc:
            raise CommandError(
                "آزمایش EICAR کامل نشد: " + "; ".join(exc.messages)
            ) from exc

        raise CommandError(
            "اسکنر امضای آزمایشی EICAR را تشخیص نداد؛ دیتابیس امضاها یا پیکربندی را بررسی کنید."
        )
