from __future__ import annotations

import ast
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT = Path.cwd().resolve()
MARKER = "HMB_LAWYER_NOTIFICATIONS_RETURN_SMS_V1"


def fail(message: str) -> None:
    raise RuntimeError(message)


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        fail(f"خواندن فایل {path.relative_to(ROOT)} ناموفق بود: {exc}")


def replace_once(source: str, old: str, new: str, label: str) -> str:
    count = source.count(old)
    if count != 1:
        fail(f"نقطه تغییر {label} باید دقیقاً یک‌بار وجود داشته باشد؛ تعداد فعلی: {count}")
    return source.replace(old, new, 1)


def function_block(source: str, function_name: str) -> tuple[int, int, str]:
    match = re.search(rf"(?m)^def {re.escape(function_name)}\(.*?(?=^def |\Z)", source, re.S)
    if not match:
        fail(f"تابع {function_name} پیدا نشد.")
    return match.start(), match.end(), match.group(0)


def patch_member_notification_model(source: str) -> str:
    if "REQUEST_RETURNED = \"request_returned\"" in source:
        return source
    source = replace_once(
        source,
        '        REQUEST_REJECTED = "request_rejected", "رد درخواست"\n',
        '        REQUEST_REJECTED = "request_rejected", "رد درخواست"\n'
        '        REQUEST_RETURNED = "request_returned", "عودت برای رفع نقص"\n',
        "افزودن نوع اعلان عودت وکیل",
    )
    return source


def patch_member_notification_service(source: str) -> str:
    if (
        "status == online_request.Status.RETURNED" in source
        and 'return_event_id = getattr(event, "pk", None)' in source
    ):
        return source

    if "def notify_online_request_status(online_request):" in source:
        source = replace_once(
            source,
            "def notify_online_request_status(online_request):\n",
            "def notify_online_request_status(online_request, *, event=None):\n",
            "افزودن شناسه رویداد اختیاری به اعلان وضعیت درخواست",
        )
    elif "def notify_online_request_status(online_request, *, event=None):" not in source:
        fail("امضای تابع notify_online_request_status با نسخه مورد انتظار سازگار نیست.")

    anchor = '''    elif status == online_request.Status.REJECTED:
        kind = MemberNotification.Kind.REQUEST_REJECTED
        title = "نتیجه بررسی درخواست شما مشخص شد"
        message = f"درخواست «{online_request.subject}» رد شده است. برای مشاهده توضیحات وارد سامانه شوید."
    else:
        return None
'''
    replacement = '''    elif status == online_request.Status.REJECTED:
        kind = MemberNotification.Kind.REQUEST_REJECTED
        title = "نتیجه بررسی درخواست شما مشخص شد"
        message = f"درخواست «{online_request.subject}» رد شده است. برای مشاهده توضیحات وارد سامانه شوید."
    elif status == online_request.Status.RETURNED:
        kind = MemberNotification.Kind.REQUEST_RETURNED
        title = "درخواست شما برای رفع نقص عودت شد"
        message = (
            f"درخواست «{online_request.subject}» برای رفع نقص به شما عودت شد. "
            "برای مشاهده توضیحات و تکمیل مدارک وارد سامانه شوید."
        )
    else:
        return None
'''
    source = replace_once(source, anchor, replacement, "افزودن اعلان وضعیت عودت")

    old_create = '''    return MemberNotification.objects.get_or_create(
        dedupe_key=f"online-request:{online_request.pk}:{status}",
        defaults={
'''
    new_create = '''    dedupe_key = f"online-request:{online_request.pk}:{status}"
    if status == online_request.Status.RETURNED:
        return_event_id = getattr(event, "pk", None)
        if return_event_id is None:
            event_manager = getattr(online_request, "events", None)
            if event_manager is not None:
                latest_return = event_manager.filter(
                    event_type="returned"
                ).order_by("-occurred_at", "-pk").first()
                return_event_id = getattr(latest_return, "pk", None)
        if return_event_id is not None:
            dedupe_key = f"online-request:{online_request.pk}:returned:{return_event_id}"

    return MemberNotification.objects.get_or_create(
        dedupe_key=dedupe_key,
        defaults={
'''
    return replace_once(source, old_create, new_create, "کلید یکتای اعلان برای هر نوبت عودت")


def patch_record_event(source: str) -> str:
    start, end, block = function_block(source, "_record_event")
    if "return OnlineRequestEvent.objects.create(" in block:
        return source
    updated = replace_once(
        block,
        "    OnlineRequestEvent.objects.create(\n",
        "    return OnlineRequestEvent.objects.create(\n",
        "بازگرداندن OnlineRequestEvent از _record_event",
    )
    return source[:start] + updated + source[end:]


def patch_return_service(source: str) -> str:
    start, end, block = function_block(source, "return_online_request_for_correction")
    if "ensure_online_request_returned_sms_outbox" in block:
        return source
    block = replace_once(
        block,
        "    _record_event(\n",
        "    return_event = _record_event(\n",
        "دریافت رویداد عودت",
    )
    notify_anchor = "    notify_online_request_status(online_request)\n"
    notify_replacement = "    notify_online_request_status(online_request, event=return_event)\n"
    sms_call = '''    from .online_request_returned_sms_services import ensure_online_request_returned_sms_outbox

    ensure_online_request_returned_sms_outbox(
        online_request=online_request,
        event=return_event,
    )

'''
    block = replace_once(block, notify_anchor, notify_replacement + "\n" + sms_call, "اتصال اعلان و پیامک عودت")
    return source[:start] + block + source[end:]


def returned_sms_backend_function() -> str:
    return r'''

# HMB_LAWYER_NOTIFICATIONS_RETURN_SMS_V1

def send_ghasedak_returned_sms(*, mobile: str, tracking_code: str, member_type: str) -> dict:
    """Send a short SMS when an online request is returned for correction."""
    salutations = {
        "lawyer": "وکیل محترم",
        "trainee": "کارآموز محترم",
    }
    member_type = str(member_type or "").strip().lower()
    salutation = salutations.get(member_type)
    if not salutation:
        raise ValueError("نوع عضو برای ارسال پیامک معتبر نیست.")

    mobile = str(mobile or "").strip()
    tracking_code = str(tracking_code or "").strip()
    if not mobile:
        raise ValueError("شماره موبایل گیرنده مشخص نشده است.")
    if not tracking_code:
        raise ValueError("کد پیگیری درخواست مشخص نشده است.")

    api_key = str(getattr(settings, "GHASEDAK_API_KEY", "") or "").strip()
    sender_number = str(os.environ.get("GHASEDAK_SENDER_NUMBER", "") or "").strip()
    try:
        timeout = float(getattr(settings, "GHASEDAK_TIMEOUT", 15))
    except (TypeError, ValueError) as exc:
        raise ImproperlyConfigured("مقدار GHASEDAK_TIMEOUT معتبر نیست.") from exc
    if not api_key:
        raise ImproperlyConfigured("GHASEDAK_API_KEY تنظیم نشده است.")
    if not sender_number:
        raise ImproperlyConfigured("GHASEDAK_SENDER_NUMBER تنظیم نشده است.")
    if timeout <= 0:
        raise ImproperlyConfigured("مقدار GHASEDAK_TIMEOUT باید مثبت باشد.")

    # Do not include the return reason or any sensitive request content in SMS.
    message = (
        f"{salutation}، درخواست شما با کد پیگیری {tracking_code} برای رفع نقص عودت شد.\n"
        "برای مشاهده توضیحات و تکمیل مدارک وارد سامانه ابلاغ کانون وکلای دادگستری همدان شوید.\n"
        "لغو11"
    )
    endpoint = "https://api.ghasedaksms.com/v2/sms/send/simple"
    form_data = urlencode({
        "message": message,
        "sender": sender_number,
        "receptor": mobile,
    }).encode("utf-8")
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
        for secret in (api_key, mobile, tracking_code, sender_number, message):
            if secret:
                diagnostic = diagnostic.replace(secret, "[REDACTED]")
        return diagnostic[:1000]

    try:
        with urlopen(request, timeout=timeout) as response:
            http_status = getattr(response, "status", None)
            if http_status is None:
                http_status = response.getcode()
            response_body = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        try:
            provider_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            provider_body = ""
        diagnostic = safe_text(provider_body)
        if 400 <= exc.code < 500 and exc.code != 408:
            raise GhasedakRejectedError(
                f"قاصدک ارسال پیامک عودت را با HTTP {exc.code} رد کرد؛ پاسخ: {diagnostic}"
            ) from exc
        raise RuntimeError(f"خطای HTTP از وب‌سرویس پیامک عودت: {exc.code}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("ارتباط با وب‌سرویس پیامک قاصدک برقرار نشد.") from exc

    if not 200 <= http_status < 300:
        if 400 <= http_status < 500 and http_status != 408:
            raise GhasedakRejectedError(f"قاصدک ارسال پیامک عودت را با HTTP {http_status} رد کرد.")
        raise RuntimeError(f"قاصدک پیامک عودت را با HTTP {http_status} پاسخ داد.")

    try:
        result = json.loads(response_body)
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError("پاسخ JSON وب‌سرویس پیامک عودت معتبر نیست: " + safe_text(response_body)) from exc
    if not isinstance(result, dict):
        raise RuntimeError("ساختار پاسخ وب‌سرویس پیامک عودت نامعتبر است.")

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
        raise GhasedakRejectedError(
            "قاصدک ارسال پیامک عودت را تأیید نکرد؛ پاسخ غیرحساس: "
            + safe_text(json.dumps(diagnostic, ensure_ascii=False, default=str))
        )
    return {"message_id": str(message_id)}
'''


def migration_source(migration_name: str, dependency: str) -> str:
    return f'''# {MARKER}: durable SMS outbox for each returned-for-correction event.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("secretariat", "{dependency}"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OnlineRequestReturnedSMSOutbox",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("destination_mobile", models.CharField(blank=True, default="", max_length=20, verbose_name="شماره مقصد")),
                ("tracking_code", models.CharField(max_length=32, verbose_name="کد پیگیری")),
                ("member_type", models.CharField(max_length=16, verbose_name="نوع عضو")),
                ("status", models.CharField(choices=[("pending", "در انتظار ارسال"), ("sending", "در حال ارسال"), ("sent", "ارسال تأییدشده"), ("failed", "ارسال ناموفق"), ("unknown", "نتیجه ارسال نامشخص")], db_index=True, default="pending", max_length=12, verbose_name="وضعیت ارسال")),
                ("attempt_count", models.PositiveSmallIntegerField(default=0, verbose_name="تعداد تلاش ارسال")),
                ("provider_message_id", models.CharField(blank=True, default="", max_length=100, verbose_name="شناسه پیامک قاصدک")),
                ("last_error", models.CharField(blank=True, default="", max_length=500, verbose_name="آخرین خطا")),
                ("started_at", models.DateTimeField(blank=True, null=True, verbose_name="زمان شروع ارسال")),
                ("sent_at", models.DateTimeField(blank=True, null=True, verbose_name="زمان تأیید ارسال")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="زمان ایجاد")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="آخرین تغییر")),
                ("last_enqueued_at", models.DateTimeField(blank=True, null=True, verbose_name="آخرین زمان ورود به صف")),
                ("last_retried_at", models.DateTimeField(blank=True, null=True, verbose_name="آخرین زمان تلاش مجدد")),
                ("last_retried_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="retried_online_request_returned_sms", to=settings.AUTH_USER_MODEL, verbose_name="عامل آخرین تلاش مجدد")),
                ("online_request", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="returned_sms_outboxes", to="secretariat.onlinerequest", verbose_name="درخواست آنلاین")),
                ("return_event", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="returned_sms_outbox", to="secretariat.onlinerequestevent", verbose_name="رویداد عودت")),
            ],
            options={{
                "verbose_name": "پیامک عودت درخواست آنلاین",
                "verbose_name_plural": "پیامک‌های عودت درخواست آنلاین",
                "ordering": ("-created_at", "-pk"),
            }},
        ),
        migrations.AddIndex(
            model_name="onlinerequestreturnedsmsoutbox",
            index=models.Index(fields=["status", "created_at"], name="onreq_ret_sms_status_idx"),
        ),
        migrations.AddIndex(
            model_name="onlinerequestreturnedsmsoutbox",
            index=models.Index(fields=["status", "last_enqueued_at"], name="onreq_ret_sms_queue_idx"),
        ),
        migrations.AddIndex(
            model_name="onlinerequestreturnedsmsoutbox",
            index=models.Index(fields=["online_request", "created_at"], name="onreq_ret_sms_req_idx"),
        ),
    ]
'''


def patch_lawyer_base(source: str) -> str:
    if "HMB_LAWYER_PWA_WIDGET_V1" in source:
        return source
    if "</head>" not in source or "</body>" not in source:
        fail("ساختار lawyer_portal_base.html قابل تشخیص نیست.")

    head_parts = []
    if 'rel="manifest"' not in source and "rel='manifest'" not in source:
        head_parts.append('<link rel="manifest" href="/pwa/manifest.webmanifest">')
    if "secretariat/pwa/pwa.css" not in source:
        head_parts.append('<link rel="stylesheet" href="{% static \'secretariat/pwa/pwa.css\' %}">')
    if "apple-touch-icon" not in source:
        head_parts.append('<link rel="apple-touch-icon" href="{% static \'secretariat/pwa/icons/icon-192-v5.png\' %}">')
    if 'name="csrf-token"' not in source:
        head_parts.append('<meta name="csrf-token" content="{{ csrf_token }}">')
    if "in-app-toast.css" not in source:
        head_parts.append('<link rel="stylesheet" href="{% static \'secretariat/pwa/in-app-toast.css\' %}?v=in-app-toast-v2">')
    if head_parts:
        source = source.replace("</head>", "\n    " + "\n    ".join(head_parts) + "\n</head>", 1)

    tail_parts = [
        "<!-- HMB_LAWYER_PWA_WIDGET_V1 -->",
        '<div class="pwa-controls" data-pwa-controls data-authenticated="{% if request.user.is_authenticated %}1{% else %}0{% endif %}" hidden>',
        '    <button type="button" data-pwa-install hidden>نصب سامانه</button>',
        '    <button type="button" data-pwa-enable hidden>فعال‌سازی اعلان‌ها</button>',
        '    <button type="button" data-pwa-disable hidden>غیرفعال‌سازی اعلان‌ها</button>',
        '    <small data-pwa-status role="status" aria-live="polite"></small>',
        '</div>',
    ]
    if "secretariat/pwa/pwa.js" not in source:
        tail_parts.append('<script src="{% static \'secretariat/pwa/pwa.js\' %}?v=lawyer-pwa-v1" defer></script>')
    if "in-app-toast.js" not in source:
        tail_parts.append('<script src="{% static \'secretariat/pwa/in-app-toast.js\' %}?v=in-app-toast-v2" defer></script>')
    source = source.replace("</body>", "\n" + "\n".join(tail_parts) + "\n</body>", 1)
    return source


def build_migration_path(migrations_dir: Path) -> tuple[Path, str]:
    numbered = []
    for path in migrations_dir.glob("[0-9][0-9][0-9][0-9]_*.py"):
        try:
            number = int(path.name.split("_", 1)[0])
        except ValueError:
            continue
        numbered.append((number, path.stem))
    if not numbered:
        fail("مهاجرت‌های دبیرخانه پیدا نشدند.")
    latest_number, latest_name = max(numbered)
    next_number = latest_number + 1
    target = migrations_dir / f"{next_number:04d}_onlinerequestreturnedsmsoutbox.py"
    if target.exists():
        fail(f"فایل مهاجرت مقصد از قبل وجود دارد: {target.name}")
    return target, latest_name


def build_member_migration_path(migrations_dir: Path) -> tuple[Path, str]:
    numbered = []
    for path in migrations_dir.glob("[0-9][0-9][0-9][0-9]_*.py"):
        try:
            number = int(path.name.split("_", 1)[0])
        except ValueError:
            continue
        numbered.append((number, path.stem))
    if not numbered:
        fail("مهاجرت‌های برنامه members پیدا نشدند.")
    latest_number, latest_name = max(numbered)
    target = migrations_dir / f"{latest_number + 1:04d}_membernotification_returned_kind.py"
    if target.exists():
        fail(f"فایل مهاجرت مقصد members از قبل وجود دارد: {target.name}")
    return target, latest_name


def member_notification_migration_source(dependency: str) -> str:
    return f'''# {MARKER}: add the returned-for-correction member notification kind.
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("members", "{dependency}"),
    ]

    operations = [
        migrations.AlterField(
            model_name="membernotification",
            name="kind",
            field=models.CharField(
                choices=[
                    ("delivery_received", "ابلاغ جدید"),
                    ("request_in_review", "شروع بررسی درخواست"),
                    ("request_registered", "ثبت درخواست در دبیرخانه"),
                    ("request_rejected", "رد درخواست"),
                    ("request_returned", "عودت برای رفع نقص"),
                ],
                db_index=True,
                max_length=32,
            ),
        ),
    ]
'''


def syntax_check(path: Path, source: str) -> None:
    try:
        compile(source, str(path), "exec")
    except SyntaxError as exc:
        fail(f"Syntax فایل {path} نامعتبر است: {exc}")


def main() -> int:
    if not (ROOT / "manage.py").is_file():
        fail("اسکریپت باید از ریشه پروژه، کنار manage.py اجرا شود.")

    required = [
        "apps/members/notification_models.py",
        "apps/members/notification_services.py",
        "apps/members/templates/members/lawyer_portal_base.html",
        "apps/secretariat/online_request_correction_services.py",
        "apps/secretariat/online_request_services.py",
        "apps/secretariat/online_request_models.py",
        "apps/secretariat/models.py",
        "apps/secretariat/tasks.py",
        "apps/secretariat/notification_pwa_signals.py",
        "apps/secretariat/pwa_models.py",
        "apps/secretariat/online_request_rejection_sms_services.py",
        "apps/secretariat/rejection_sms_outbox_models.py",
        "apps/accounts/sms_backends.py",
        "hmdbareblagh/settings.py",
        "apps/secretariat/static/secretariat/pwa/pwa.js",
        "apps/secretariat/static/secretariat/pwa/service-worker.js",
    ]
    missing = [item for item in required if not (ROOT / item).is_file()]
    if missing:
        fail("این نسخه پروژه با زیرساخت قبلی پیامک/PWA تطبیق ندارد؛ هیچ تغییری اعمال نشد:\n - " + "\n - ".join(missing))

    # Verify the previous rejection-SMS and PWA layers are present before extending them.
    sms_source = read(ROOT / "apps/accounts/sms_backends.py")
    if "def send_ghasedak_rejection_sms(" not in sms_source or "api.ghasedaksms.com/v2/sms/send/simple" not in sms_source:
        fail("نسخه هماهنگ‌شده درگاه قاصدک/پیامک رد درخواست پیدا نشد.")
    pwa_signals = read(ROOT / "apps/secretariat/notification_pwa_signals.py")
    if "_member_notification_created" not in pwa_signals or "create_push_outbox" not in pwa_signals:
        fail("اتصال MemberNotification به Push در نسخه فعلی پیدا نشد.")
    lawyer_base = read(ROOT / "apps/members/templates/members/lawyer_portal_base.html")
    if "in-app-toast.js" not in lawyer_base:
        fail("قالب اصلی پنل وکیل به Toast V2 متصل نیست؛ نصب متوقف شد تا اعلان موازی ایجاد نشود.")

    new_files = {
        "apps/secretariat/online_request_returned_sms_outbox_models.py": (PACKAGE_DIR / "online_request_returned_sms_outbox_models.py").read_text(encoding="utf-8"),
        "apps/secretariat/online_request_returned_sms_services.py": (PACKAGE_DIR / "online_request_returned_sms_services.py").read_text(encoding="utf-8"),
        "apps/secretariat/online_request_returned_sms_tasks.py": (PACKAGE_DIR / "online_request_returned_sms_tasks.py").read_text(encoding="utf-8"),
        "apps/secretariat/test_online_request_returned_sms.py": (PACKAGE_DIR / "test_online_request_returned_sms.py").read_text(encoding="utf-8"),
    }

    # If the feature was already installed, make the installer safely repeatable.
    if MARKER in sms_source:
        print("Lawyer notifications and returned-request SMS are already installed; no changes made.")
        return 0
    for rel in new_files:
        if (ROOT / rel).exists():
            fail(f"فایل مقصد از قبل وجود دارد و متعلق به این نصب اثبات نشده است: {rel}")

    updates: dict[str, str] = {}
    updates["apps/members/notification_models.py"] = patch_member_notification_model(
        read(ROOT / "apps/members/notification_models.py")
    )
    updates["apps/members/notification_services.py"] = patch_member_notification_service(
        read(ROOT / "apps/members/notification_services.py")
    )
    updates["apps/secretariat/online_request_services.py"] = patch_record_event(
        read(ROOT / "apps/secretariat/online_request_services.py")
    )
    updates["apps/secretariat/online_request_correction_services.py"] = patch_return_service(
        read(ROOT / "apps/secretariat/online_request_correction_services.py")
    )

    backend = sms_source
    if "def send_ghasedak_returned_sms(" not in backend:
        backend += returned_sms_backend_function()
    updates["apps/accounts/sms_backends.py"] = backend

    model_registry = read(ROOT / "apps/secretariat/models.py")
    if "OnlineRequestReturnedSMSOutbox" not in model_registry:
        model_registry += (
            "\n\n# HMB_LAWYER_NOTIFICATIONS_RETURN_SMS_V1\n"
            "from .online_request_returned_sms_outbox_models import OnlineRequestReturnedSMSOutbox  # noqa: F401\n"
        )
    updates["apps/secretariat/models.py"] = model_registry

    task_registry = read(ROOT / "apps/secretariat/tasks.py")
    if "online_request_returned_sms_tasks" not in task_registry:
        task_registry += (
            "\n\n# HMB_LAWYER_NOTIFICATIONS_RETURN_SMS_V1\n"
            "from . import online_request_returned_sms_tasks as _online_request_returned_sms_tasks  # noqa: F401\n"
        )
    updates["apps/secretariat/tasks.py"] = task_registry

    settings = read(ROOT / "hmdbareblagh/settings.py")
    if '"dispatch-pending-online-request-returned-sms"' not in settings:
        schedule_anchor = '    "cleanup-expired-otp-codes" : {'
        schedule_entry = '''    "dispatch-pending-online-request-returned-sms" : {
        "task" : "apps.secretariat.dispatch_pending_online_request_returned_sms",
        "schedule" : 60.0,
        "options" : {"expires" : 55},
    },
'''
        settings = replace_once(settings, schedule_anchor, schedule_entry + schedule_anchor, "افزودن زمان‌بندی پیامک عودت به Celery Beat")
    updates["hmdbareblagh/settings.py"] = settings

    updates["apps/members/templates/members/lawyer_portal_base.html"] = patch_lawyer_base(lawyer_base)

    migrations_dir = ROOT / "apps/secretariat/migrations"
    migration_path, dependency = build_migration_path(migrations_dir)
    migration_rel = migration_path.relative_to(ROOT).as_posix()
    new_files[migration_rel] = migration_source(migration_path.stem, dependency)

    member_migrations_dir = ROOT / "apps/members/migrations"
    member_migration_path, member_dependency = build_member_migration_path(member_migrations_dir)
    member_migration_rel = member_migration_path.relative_to(ROOT).as_posix()
    new_files[member_migration_rel] = member_notification_migration_source(member_dependency)

    for rel, content in new_files.items():
        syntax_check(ROOT / rel, content)
    for rel, content in updates.items():
        if rel.endswith(".py"):
            syntax_check(ROOT / rel, content)

    # Validate that the exact migration dependency selected by the installer exists.
    if not (migrations_dir / f"{dependency}.py").is_file():
        fail(f"وابستگی مهاجرت دبیرخانه پیدا نشد: {dependency}")
    if not (member_migrations_dir / f"{member_dependency}.py").is_file():
        fail(f"وابستگی مهاجرت members پیدا نشد: {member_dependency}")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_root = ROOT / ".lawyer-notifications-return-sms-backups" / stamp
    changed_paths = [rel for rel, content in updates.items() if not (ROOT / rel).is_file() or read(ROOT / rel) != content]
    for rel in changed_paths:
        destination = backup_root / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, destination)

    written: list[str] = []
    try:
        for rel, content in updates.items():
            path = ROOT / rel
            if path.exists() and read(path) == content:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(path.suffix + ".hmbtmp")
            temp.write_text(content, encoding="utf-8", newline="\n")
            temp.replace(path)
            written.append(rel)
        for rel, content in new_files.items():
            path = ROOT / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
            written.append(rel)
    except Exception as exc:
        for rel in reversed(written):
            path = ROOT / rel
            backup = backup_root / rel
            if backup.exists():
                shutil.copy2(backup, path)
            else:
                path.unlink(missing_ok=True)
        fail(f"نصب ناموفق بود؛ فایل‌های قبلی تا حد ممکن بازیابی شدند: {type(exc).__name__}: {exc}")

    print("Hamedan Bar lawyer PWA notifications + returned-request SMS installed.")
    print(f"Backup: {backup_root}")
    print(f"Created migration: {migration_rel} (depends on {dependency})")
    print(f"Created migration: {member_migration_rel} (depends on {member_dependency})")
    print("Lawyer/trainee Push and in-app Toast now use the existing MemberNotification + PWA pipeline.")
    print("Returned requests create one SMS outbox per immutable RETURNED event; SMS is queued after DB commit via Celery.")
    print("Return SMS contains tracking code and the portal instruction only; no correction reason or private request content is sent.")
    print("SMS ambiguous outcomes are marked UNKNOWN and are not automatically resent to prevent duplicates.")
    print("Lawyer portal now includes PWA install/Push controls and the existing Toast assets.")
    print("Next: python manage.py check && python manage.py makemigrations --check --dry-run && python manage.py migrate")
    print("Then: python manage.py test apps.secretariat.test_online_request_returned_sms")
    print("Restart Django, Celery Worker and Beat after migration; run collectstatic.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"PRE-FLIGHT/INSTALL FAILED: {exc}", file=sys.stderr)
        print("هیچ تغییر جدیدی نباید به‌صورت ناقص اعمال شود.", file=sys.stderr)
        raise SystemExit(2)
