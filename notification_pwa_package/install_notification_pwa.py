from __future__ import annotations

import shutil
import sys
from datetime import datetime
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = Path.cwd().resolve()
MARKER = "# HMB_NOTIFICATION_PWA_V1"

REQUIRED = [
    "manage.py",
    "hmdbareblagh/urls.py",
    "hmdbareblagh/settings.py",
    "apps/secretariat/models.py",
    "apps/secretariat/tasks.py",
    "apps/secretariat/urls.py",
    "apps/secretariat/notification_signals.py",
    "apps/secretariat/notification_services.py",
    "apps/secretariat/views.py",
    "apps/organizations/models.py",
    "apps/organizations/leadership_models.py",
    "apps/secretariat/migrations/0026_onlinerequestrejectionsmsoutbox.py",
    "apps/secretariat/templates/secretariat/base.html",
    "apps/members/notification_models.py",
    "apps/members/notification_services.py",
    "templates/base.html",
    "apps/accounts/templates/accounts/base_lawyer.html",
]


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def backup(path: Path, backup_root: Path) -> None:
    if not path.exists():
        return
    relative = path.relative_to(PROJECT_ROOT)
    destination = backup_root / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, destination)


def insert_before_last(text: str, needle: str, addition: str, label: str) -> str:
    if label in text:
        return text
    index = text.rfind(needle)
    if index < 0:
        raise RuntimeError(f"نقطه درج {label} پیدا نشد؛ فایل بدون تغییر باقی می‌ماند.")
    return text[:index] + addition + "\n" + text[index:]


def patch_base_template(path: Path, is_secretariat: bool) -> str:
    text = read(path)
    if "HMB_PWA_WIDGET_V1" in text:
        return text
    if "</head>" not in text or "</body>" not in text:
        raise RuntimeError(f"ساختار قالب قابل شناسایی نیست: {path}")
    if is_secretariat:
        head_addition = '''\n    <link rel="manifest" href="/pwa/manifest.webmanifest">\n    <link rel="apple-touch-icon" href="{% static 'secretariat/pwa/icons/icon-192.png' %}">\n    <link rel="stylesheet" href="{% static 'secretariat/pwa/pwa.css' %}">\n    <meta name="csrf-token" content="{{ csrf_token }}">\n'''
        authenticated = "{% if request.user.is_authenticated %}1{% else %}0{% endif %}"
    else:
        head_addition = '''\n  <link rel="manifest" href="/pwa/manifest.webmanifest">\n  <link rel="apple-touch-icon" href="{% static 'secretariat/pwa/icons/icon-192.png' %}">\n  <link rel="stylesheet" href="{% static 'secretariat/pwa/pwa.css' %}">\n  <meta name="csrf-token" content="{{ csrf_token }}">\n'''
        authenticated = "{% if request.user.is_authenticated %}1{% else %}0{% endif %}"
    widget = f'''\n<!-- HMB_PWA_WIDGET_V1 -->\n<div class="pwa-controls" data-pwa-controls data-authenticated="{authenticated}" hidden>\n    <button type="button" data-pwa-install hidden>نصب سامانه</button>\n    <button type="button" data-pwa-enable hidden>فعال‌سازی اعلان‌ها</button>\n    <button type="button" data-pwa-disable hidden>غیرفعال‌سازی اعلان‌ها</button>\n    <small data-pwa-status role="status" aria-live="polite"></small>\n</div>\n<script src="{{% static 'secretariat/pwa/pwa.js' %}}" defer></script>\n'''
    text = text.replace("</head>", head_addition + "</head>", 1)
    index = text.rfind("</body>")
    if index < 0:
        raise RuntimeError(f"پایان body در قالب پیدا نشد: {path}")
    text = text[:index] + widget + text[index:]
    return text


def main() -> int:
    if not (PROJECT_ROOT / "manage.py").is_file():
        print("خطا: اسکریپت باید از ریشه پروژه، کنار manage.py اجرا شود.")
        return 2

    missing = [item for item in REQUIRED if not (PROJECT_ROOT / item).is_file()]
    if missing:
        print("ساختار پروژه با نسخه بررسی‌شده منطبق نیست؛ هیچ تغییری اعمال نشد:")
        for item in missing:
            print(" -", item)
        return 2

    migration_target = PROJECT_ROOT / "apps/secretariat/migrations/0027_notification_pwa.py"
    if migration_target.exists() and MARKER not in read(migration_target):
        print("خطا: migration شماره 0027 از قبل وجود دارد و متعلق به این بسته نیست؛ هیچ تغییری اعمال نشد.")
        return 2

    targets = [
        PROJECT_ROOT / "apps/secretariat/models.py",
        PROJECT_ROOT / "apps/secretariat/tasks.py",
        PROJECT_ROOT / "apps/secretariat/urls.py",
        PROJECT_ROOT / "hmdbareblagh/urls.py",
        PROJECT_ROOT / "hmdbareblagh/settings.py",
        PROJECT_ROOT / "apps/secretariat/templates/secretariat/base.html",
        PROJECT_ROOT / "templates/base.html",
        PROJECT_ROOT / "apps/accounts/templates/accounts/base_lawyer.html",
        PROJECT_ROOT / "apps/secretariat/notification_signals.py",
        PROJECT_ROOT / "apps/secretariat/notification_services.py",
        PROJECT_ROOT / "apps/secretariat/migrations/0027_notification_pwa.py",
        PROJECT_ROOT / "apps/secretariat/pwa_models.py",
        PROJECT_ROOT / "apps/secretariat/pwa_services.py",
        PROJECT_ROOT / "apps/secretariat/pwa_notifications.py",
        PROJECT_ROOT / "apps/secretariat/notification_pwa_signals.py",
        PROJECT_ROOT / "apps/secretariat/pwa_tasks.py",
        PROJECT_ROOT / "apps/secretariat/pwa_views.py",
        PROJECT_ROOT / "apps/secretariat/staff_delivery_notification_views.py",
        PROJECT_ROOT / "apps/secretariat/templatetags/staff_delivery_notifications.py",
        PROJECT_ROOT / "apps/secretariat/templates/secretariat/staff_delivery_notifications.html",
        PROJECT_ROOT / "apps/secretariat/test_pwa_notifications.py",
        PROJECT_ROOT / "apps/secretariat/management/commands/generate_webpush_vapid_keys.py",
        PROJECT_ROOT / "requirements-pwa.txt",
        PROJECT_ROOT / ".gitignore",
    ]
    for rel in [
        "apps/secretariat/static/secretariat/pwa/manifest.webmanifest",
        "apps/secretariat/static/secretariat/pwa/service-worker.js",
        "apps/secretariat/static/secretariat/pwa/pwa.js",
        "apps/secretariat/static/secretariat/pwa/pwa.css",
        "apps/secretariat/static/secretariat/pwa/icons/icon-192.png",
        "apps/secretariat/static/secretariat/pwa/icons/icon-512.png",
    ]:
        targets.append(PROJECT_ROOT / rel)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_root = PROJECT_ROOT / ".notification-pwa-backups" / stamp
    for path in targets:
        backup(path, backup_root)

    # Copy new source/asset files. Existing unrelated source files are never overwritten.
    package_files = [
        p for p in PACKAGE_ROOT.rglob("*")
        if p.is_file()
        and p.suffix.lower() != ".pyc"
        and "__pycache__" not in p.relative_to(PACKAGE_ROOT).parts
        and p.name not in {Path(__file__).name, "README_FA.md", "requirements-pwa.txt", "__init__.py"}
    ]
    copied = []
    try:
        for source in package_files:
            relative = source.relative_to(PACKAGE_ROOT)
            if relative.parts[0] not in {"apps"}:
                continue
            destination = PROJECT_ROOT / relative
            if destination.exists():
                if destination.read_bytes() == source.read_bytes():
                    continue
                raise RuntimeError(f"فایل مقصد از قبل وجود دارد و متفاوت است: {relative}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            copied.append(destination)

        req_src = PACKAGE_ROOT / "requirements-pwa.txt"
        req_dst = PROJECT_ROOT / "requirements-pwa.txt"
        if not req_dst.exists():
            shutil.copy2(req_src, req_dst)
            copied.append(req_dst)

        # Register models and durable signals only after DeliveryEvent and the existing notification models exist.
        models_path = PROJECT_ROOT / "apps/secretariat/models.py"
        text = read(models_path)
        if "# HMB_PWA_MODELS_V1" not in text:
            text += '''\n\n# HMB_PWA_MODELS_V1\nfrom .pwa_models import StaffDeliveryNotification, WebPushSubscription, WebPushOutbox  # noqa: F401\nfrom . import notification_pwa_signals  # noqa: F401\n'''
            write(models_path, text)

        tasks_path = PROJECT_ROOT / "apps/secretariat/tasks.py"
        text = read(tasks_path)
        if "# HMB_PWA_TASKS_V1" not in text:
            text += '''\n\n# HMB_PWA_TASKS_V1\nfrom . import pwa_tasks as _pwa_tasks  # noqa: F401  (register shared Celery tasks)\n'''
            write(tasks_path, text)

        root_urls = PROJECT_ROOT / "hmdbareblagh/urls.py"
        text = read(root_urls)
        if "# HMB_PWA_URLS_V1" not in text:
            if "from django.urls import path, include" not in text:
                raise RuntimeError("import path/include در hmdbareblagh/urls.py پیدا نشد.")
            text = text.replace(
                "from django.urls import path, include",
                "from django.urls import path, include\nfrom apps.secretariat import pwa_views",
                1,
            )
            text = insert_before_last(
                text,
                "]",
                '''    # HMB_PWA_URLS_V1\n    path("", pwa_views.app_entry, name="pwa_app_entry"),\n    path("service-worker.js", pwa_views.service_worker, name="pwa_service_worker"),\n    path("pwa/manifest.webmanifest", pwa_views.manifest, name="pwa_manifest"),\n    path("pwa/config/", pwa_views.config, name="pwa_config"),\n    path("pwa/subscriptions/", pwa_views.subscribe, name="pwa_subscribe"),\n    path("pwa/subscriptions/delete/", pwa_views.unsubscribe, name="pwa_unsubscribe"),\n''',
                "# HMB_PWA_URLS_V1",
            )
            write(root_urls, text)

        secretariat_urls = PROJECT_ROOT / "apps/secretariat/urls.py"
        text = read(secretariat_urls)
        if "# HMB_PWA_STAFF_NOTIFICATION_URLS_V1" not in text:
            text = text.replace(
                "from . import online_request_template_management_views",
                "from . import online_request_template_management_views\nfrom . import staff_delivery_notification_views",
                1,
            )
            text = insert_before_last(
                text,
                "]",
                '''    # HMB_PWA_STAFF_NOTIFICATION_URLS_V1\n    path("staff-notifications/", staff_delivery_notification_views.notifications_list, name="staff_delivery_notifications"),\n    path("staff-notifications/<int:pk>/open/", staff_delivery_notification_views.open_notification, name="staff_delivery_notification_open"),\n    path("staff-notifications/mark-all-read/", staff_delivery_notification_views.mark_all_read, name="staff_delivery_notifications_mark_all_read"),\n''',
                "# HMB_PWA_STAFF_NOTIFICATION_URLS_V1",
            )
            write(secretariat_urls, text)

        # Notify association leadership when assignment automation has no active receptionist.
        notification_services_path = PROJECT_ROOT / "apps/secretariat/notification_services.py"
        text = read(notification_services_path)
        if "# HMB_PWA_ASSIGNMENT_PENDING_V1" not in text:
            insertion_point = "\n\ndef _active_receptionist_ids("
            if insertion_point not in text:
                raise RuntimeError("نقطه توسعه اعلان انتظار تخصیص در notification_services.py پیدا نشد.")
            addition = (
                "\n\n# HMB_PWA_ASSIGNMENT_PENDING_V1\n"
                "_EVENT_CONFIG.setdefault(\n"
                "    OnlineRequestEvent.Type.ASSIGNMENT_PENDING,\n"
                "    (\n"
                "        SecretariatNotification.Kind.REQUEST_SUBMITTED,\n"
                "        \"درخواست در انتظار تعیین مسئول پذیرش است\",\n"
                "        \"برای این درخواست مسئول پذیرش فعالی تعیین نشده است؛ لطفاً وضعیت تخصیص را بررسی کنید.\",\n"
                "    ),\n"
                ")\n"
            )
            text = text.replace(insertion_point, addition + insertion_point, 1)
            write(notification_services_path, text)

        settings_path = PROJECT_ROOT / "hmdbareblagh/settings.py"
        text = read(settings_path)
        if "# HMB_PWA_SETTINGS_V1" not in text:
            text += '''\n\n# HMB_PWA_SETTINGS_V1\nWEBPUSH_VAPID_PUBLIC_KEY = os.environ.get("WEBPUSH_VAPID_PUBLIC_KEY", "").strip()\nWEBPUSH_VAPID_PRIVATE_KEY_PATH = os.environ.get("WEBPUSH_VAPID_PRIVATE_KEY_PATH", str(BASE_DIR / ".secrets" / "webpush-vapid-private.pem")).strip()\nWEBPUSH_VAPID_SUBJECT = os.environ.get("WEBPUSH_VAPID_SUBJECT", "").strip()\nCELERY_BEAT_SCHEDULE.setdefault("dispatch-pending-webpush-outbox", {\n    "task": "apps.secretariat.dispatch_pending_webpush_outbox",\n    "schedule": 60.0,\n    "options": {"expires": 55},\n})\n'''
            write(settings_path, text)

        secretariat_base = PROJECT_ROOT / "apps/secretariat/templates/secretariat/base.html"
        write(secretariat_base, patch_base_template(secretariat_base, True))
        public_base = PROJECT_ROOT / "templates/base.html"
        write(public_base, patch_base_template(public_base, False))

        # Wire the existing lawyer bell to the persistent MemberNotification inbox.
        lawyer_base = PROJECT_ROOT / "apps/accounts/templates/accounts/base_lawyer.html"
        lawyer_text = read(lawyer_base)
        if "HMB_LAWYER_NOTIFICATION_BELL_V1" not in lawyer_text:
            if "{% extends 'base.html' %}" not in lawyer_text and '{% extends "base.html" %}' not in lawyer_text:
                raise RuntimeError("قالب پایه وکیل از base.html ارث‌بری نمی‌کند؛ نصب متوقف شد.")
            if "{% load member_notifications %}" not in lawyer_text:
                lawyer_text = lawyer_text.replace("{% block body_class %}", "{% load member_notifications %}\n{% block body_class %}", 1)
            old_bell = """<button class=\"lawyer-icon-button\" aria-label=\"اعلان‌ها\"><i class=\"bi bi-bell\"></i><span></span>
                </button>"""
            new_bell = """{% member_notification_summary request.user as member_summary %}
                <!-- HMB_LAWYER_NOTIFICATION_BELL_V1 -->
                <a class=\"lawyer-icon-button\" href=\"{% url 'accounts:lawyer_notifications' %}\" aria-label=\"اعلان‌ها، {{ member_summary.unread_count }} خوانده‌نشده\" title=\"اعلان‌ها\">
                    <i class=\"bi bi-bell\"></i>
                    {% if member_summary.unread_count %}<span class=\"lawyer-notification-count\">{{ member_summary.unread_count }}</span>{% endif %}
                </a>"""
            if old_bell not in lawyer_text:
                raise RuntimeError("دکمه اعلان موجود در قالب پایه وکیل پیدا نشد؛ قالب را دستی بررسی کنید.")
            lawyer_text = lawyer_text.replace(old_bell, new_bell, 1)
            write(lawyer_base, lawyer_text)

        # Add a second, dedicated staff-delivery bell without replacing the existing online-request bell.
        text = read(secretariat_base)
        if "HMB_STAFF_DELIVERY_BELL_V1" not in text:
            text = text.replace(
                "{% load static secretariat_notifications %}",
                "{% load static secretariat_notifications staff_delivery_notifications %}",
                1,
            )
            bell = '''\n                    <!-- HMB_STAFF_DELIVERY_BELL_V1 -->\n                    {% staff_delivery_notification_summary request.user as staff_delivery_summary %}\n                    <div class="dropdown secretariat-notification-menu">\n                        <button class="secretariat-notification-trigger" type="button" data-bs-toggle="dropdown" aria-expanded="false" aria-label="اعلان‌های گردش نامه کارکنان" title="اعلان‌های گردش نامه کارکنان">\n                            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"/></svg>\n                            {% if staff_delivery_summary.unread_count %}<span class="secretariat-notification-badge">{{ staff_delivery_summary.unread_count }}</span>{% endif %}\n                        </button>\n                        <div class="dropdown-menu dropdown-menu-end secretariat-notification-dropdown">\n                            <div class="secretariat-notification-dropdown-head"><strong>اعلان‌های کارتابل</strong><a href="{% url 'secretariat:staff_delivery_notifications' %}">مشاهده همه</a></div>\n                            {% for notification in staff_delivery_summary.items %}\n                                <a class="secretariat-notification-dropdown-item {% if not notification.is_read %}is-unread{% endif %}" href="{% url 'secretariat:staff_delivery_notification_open' notification.pk %}">\n                                    <span class="secretariat-notification-dropdown-copy"><strong>{{ notification.title }}</strong>{% if notification.message %}<span>{{ notification.message }}</span>{% endif %}<small>{{ notification.created_at|date:"Y/m/d - H:i" }}</small></span>\n                                </a>\n                            {% empty %}<div class="secretariat-notification-dropdown-empty">اعلان جدیدی ندارید.</div>{% endfor %}\n                            <div class="secretariat-notification-dropdown-foot"><a href="{% url 'secretariat:staff_delivery_notifications' %}">ورود به مرکز اعلان‌های کارتابل</a></div>\n                        </div>\n                    </div>\n'''
            text = text.replace('<div class="topbar-actions">', '<div class="topbar-actions">' + bell, 1)
            write(secretariat_base, text)

        gitignore = PROJECT_ROOT / ".gitignore"
        existing = read(gitignore) if gitignore.exists() else ""
        if ".secrets/" not in existing:
            write(gitignore, existing.rstrip() + "\n\n# Private PWA VAPID keys\n.secrets/\n")

    except Exception as exc:
        # Roll back only files created during this install and restore backed-up files.
        for path in copied:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        for backup_file in backup_root.rglob("*"):
            if backup_file.is_file():
                rel = backup_file.relative_to(backup_root)
                destination = PROJECT_ROOT / rel
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup_file, destination)
        print(f"نصب متوقف شد و فایل‌های پشتیبان بازیابی شدند: {type(exc).__name__}: {exc}")
        print(f"Backup: {backup_root}")
        return 1

    print("Notification + PWA layer installed.")
    print(f"Backup: {backup_root}")
    print("Next steps:")
    print("  python -m pip install -r requirements-pwa.txt")
    print("  python manage.py check")
    print("  python manage.py makemigrations --check --dry-run")
    print("  python manage.py migrate")
    print("  python manage.py test apps.secretariat.test_pwa_notifications")
    print("  python manage.py generate_webpush_vapid_keys")
    print("Then configure WEBPUSH_VAPID_PUBLIC_KEY, WEBPUSH_VAPID_PRIVATE_KEY_PATH and WEBPUSH_VAPID_SUBJECT.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
