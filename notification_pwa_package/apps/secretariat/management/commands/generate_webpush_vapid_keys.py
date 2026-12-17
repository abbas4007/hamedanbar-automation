from __future__ import annotations

import base64
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Generate a VAPID P-256 key pair for Web Push. The private key is written outside static files."

    def add_arguments(self, parser):
        parser.add_argument("--rotate", action="store_true", help="Replace an existing VAPID private key.")

    def handle(self, *args, **options):
        try:
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import ec
        except ImportError as exc:
            raise CommandError("ابتدا بسته pywebpush را نصب کنید: pip install pywebpush") from exc

        raw_path = str(getattr(settings, "WEBPUSH_VAPID_PRIVATE_KEY_PATH", "") or "").strip()
        path = Path(raw_path) if raw_path else Path(settings.BASE_DIR) / ".secrets" / "webpush-vapid-private.pem"
        if not path.is_absolute():
            path = Path(settings.BASE_DIR) / path
        if path.exists() and not options["rotate"]:
            raise CommandError(f"کلید خصوصی از قبل وجود دارد: {path} (برای جایگزینی --rotate را بدهید.)")

        private_key = ec.generate_private_key(ec.SECP256R1())
        private_pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        public_bytes = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.X962,
            format=serialization.PublicFormat.UncompressedPoint,
        )
        public_key = base64.urlsafe_b64encode(public_bytes).rstrip(b"=").decode("ascii")

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(private_pem)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

        self.stdout.write(self.style.SUCCESS("کلیدهای VAPID ساخته شدند."))
        self.stdout.write(f"Private key path: {path}")
        self.stdout.write("مقدار عمومی زیر را در متغیر WEBPUSH_VAPID_PUBLIC_KEY قرار دهید:")
        self.stdout.write(public_key)
        self.stdout.write("متغیرهای محیطی لازم:")
        self.stdout.write(f'WEBPUSH_VAPID_PRIVATE_KEY_PATH="{path}"')
        self.stdout.write('WEBPUSH_VAPID_SUBJECT="mailto:آدرس-مسئول-سامانه"')
        self.stdout.write("کلید خصوصی را به هیچ‌کس ارسال نکنید و وارد Git نکنید.")
