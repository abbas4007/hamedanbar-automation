from __future__ import annotations

from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.secretariat.pwa_models import WebPushOutbox, WebPushSubscription
from apps.secretariat.pwa_tasks import send_webpush_outbox
from apps.secretariat.pwa_services import webpush_is_configured


class Command(BaseCommand):
    help = "Send a visible Web Push test notification to every active device for one user."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True, help="Exact Django username to receive the test push")

    def handle(self, *args, **options):
        username = options["username"]
        User = get_user_model()
        user = User.objects.filter(username=username, is_active=True).first()
        if user is None:
            raise CommandError(f"کاربر فعال با نام {username!r} پیدا نشد.")
        if not webpush_is_configured():
            raise CommandError("تنظیمات VAPID در همین پردازش Django کامل نیست.")

        subscription_count = WebPushSubscription.objects.filter(user=user, is_active=True).count()
        if not subscription_count:
            raise CommandError("این کاربر هیچ دستگاه Push فعالی ندارد؛ ابتدا روی همان دستگاه اعلان را فعال کنید.")

        outbox = WebPushOutbox.objects.create(
            recipient=user,
            source_key=f"manual-test:{user.pk}:{uuid4().hex}",
            title="آزمایش اعلان سامانه ابلاغ",
            body="اعلان آزمایشی؛ نمایش پیام روی این دستگاه بررسی می‌شود.",
            target_url="/",
        )

        # Run synchronously on purpose: this command is a diagnostic tool and
        # reports the provider result immediately, without relying on Beat.
        result = send_webpush_outbox.run(outbox.pk)
        outbox.refresh_from_db()

        self.stdout.write(f"User: {user.username}")
        self.stdout.write(f"Active device subscriptions: {subscription_count}")
        self.stdout.write(f"Outbox: {outbox.pk}")
        self.stdout.write(f"Task result: {result}")
        self.stdout.write(f"Outbox status: {outbox.status}")
        if outbox.last_error:
            self.stdout.write(f"Provider error: {outbox.last_error}")

        if outbox.status != WebPushOutbox.Status.SENT:
            raise CommandError("سرویس Push ارسال را تأیید نکرد؛ جزئیات بالا را بررسی کنید.")

        self.stdout.write(self.style.SUCCESS(
            "درخواست Push توسط سرویس پوش پذیرفته شد. اکنون بنر سیستم‌عامل و لاگ Service Worker را بررسی کنید."
        ))
