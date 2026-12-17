from __future__ import annotations

import ast
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path.cwd()
PACKAGE = Path(__file__).resolve().parent / "internal_sms_package"
MARKER = "HMB_INTERNAL_SMS_BACKEND_V1"


def fail(message: str) -> None:
    raise SystemExit(message)


def read(rel: str) -> str:
    path = ROOT / rel
    if not path.is_file():
        fail(f"فایل مورد نیاز پیدا نشد: {rel}")
    return path.read_text(encoding="utf-8-sig")


def write_atomic(path: Path, source: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".hmbtmp")
    temp.write_text(source, encoding="utf-8", newline="\n")
    temp.replace(path)


def syntax(label: str, source: str) -> None:
    try:
        compile(source, label, "exec")
    except SyntaxError as exc:
        fail(f"Syntax نامعتبر در {label}: {exc}")


def patch_models(source: str) -> str:
    line = "from .development_sms_models import DevelopmentSMSMessage  # noqa: F401"
    if line in source:
        return source
    return source.rstrip() + "\n\n# " + MARKER + "\n" + line + "\n"


def patch_admin(source: str) -> str:
    if MARKER in source:
        return source
    block = '''

# HMB_INTERNAL_SMS_BACKEND_V1
from django.conf import settings as _hmb_sms_settings
from django.utils import timezone as _hmb_sms_timezone
from django.utils.html import format_html as _hmb_sms_format_html
from .development_sms_models import DevelopmentSMSMessage as _HMBDevelopmentSMSMessage


@admin.register(_HMBDevelopmentSMSMessage)
class DevelopmentSMSMessageAdmin(admin.ModelAdmin):
    list_display = ("created_at", "kind", "destination_mobile", "recipient", "transport", "is_sensitive")
    list_filter = ("kind", "is_sensitive", "created_at")
    search_fields = ("destination_mobile", "recipient__username", "recipient__first_name", "recipient__last_name", "message")
    ordering = ("-created_at", "-pk")
    fields = ("created_at", "kind", "recipient", "destination_mobile", "message_preview", "transport", "is_sensitive", "expires_at")
    readonly_fields = fields

    def has_module_permission(self, request):
        return bool(_hmb_sms_settings.DEBUG and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return bool(_hmb_sms_settings.DEBUG and request.user.is_superuser)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if not (_hmb_sms_settings.DEBUG and request.user.is_superuser):
            return queryset.none()
        return queryset.select_related("recipient")

    @admin.display(description="متن پیامک")
    def message_preview(self, obj):
        if obj.is_sensitive and obj.expires_at and obj.expires_at <= _hmb_sms_timezone.now():
            return "محتوای کد به دلیل انقضا پنهان شده است."
        return _hmb_sms_format_html("<pre style='white-space:pre-wrap;direction:rtl;text-align:right'>{}</pre>", obj.message)
'''
    return source.rstrip() + block + "\n"


def patch_settings(source: str) -> str:
    line = 'SMS_DELIVERY_MODE = os.environ.get("SMS_DELIVERY_MODE", "ghasedak").strip().lower()'
    if "SMS_DELIVERY_MODE" in source:
        return source
    anchor = 'OTP_SMS_BACKEND = "apps.accounts.sms_backends.send_ghasedak_single_sms"'
    if source.count(anchor) != 1:
        fail("محل تنظیم OTP_SMS_BACKEND دقیقاً یک‌بار پیدا نشد؛ هیچ تغییری اعمال نشد.")
    return source.replace(anchor, line + "  # ghasedak | internal (DEBUG only)\n" + anchor, 1)


def patch_sms_backends(source: str) -> str:
    import_block = '''\n\n# HMB_INTERNAL_SMS_BACKEND_V1\nfrom .internal_sms_backends import install_internal_sms_wrappers as _hmb_install_internal_sms_wrappers\n_hmb_install_internal_sms_wrappers(globals())\n'''
    if MARKER in source:
        return source
    return source.rstrip() + import_block


def verify_backend_functions(source: str) -> None:
    tree = ast.parse(source)
    names = {node.name for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    required = {
        "send_ghasedak_otp_sms",
        "send_ghasedak_single_sms",
        "send_ghasedak_staff_password_reset_sms",
        "send_ghasedak_tracking_sms",
        "send_ghasedak_rejection_sms",
        "send_ghasedak_returned_sms",
    }
    missing = sorted(required - names)
    if missing:
        fail("توابع ارسال پیامک مورد انتظار پیدا نشدند؛ نسخه sms_backends.py با این بسته هم‌خوان نیست: " + ", ".join(missing))


def patch_ghasedak_test_file(source: str) -> str:
    # Gateway unit tests must explicitly exercise Ghasedak even when a developer
    # has selected the internal SMS inbox in their local environment.
    return source.replace(
        "@override_settings(",
        '@override_settings(SMS_DELIVERY_MODE="ghasedak", ',
    )


def patch_tracking_backend_test(source: str) -> str:
    old = 'with override_settings(GHASEDAK_API_KEY="test-api-key"):'
    new = 'with override_settings(SMS_DELIVERY_MODE="ghasedak", GHASEDAK_API_KEY="test-api-key"):'
    return source.replace(old, new)


def main() -> int:
    if not (ROOT / "manage.py").is_file():
        fail("این نصاب را از ریشه پروژه، کنار manage.py اجرا کنید.")
    required = ["apps/accounts/models.py", "apps/accounts/admin.py", "apps/accounts/sms_backends.py", "hmdbareblagh/settings.py", "apps/accounts/migrations/__init__.py"]
    missing = [item for item in required if not (ROOT / item).is_file()]
    if missing:
        fail("فایل‌های لازم پروژه موجود نیستند:\n- " + "\n- ".join(missing))

    sms = read("apps/accounts/sms_backends.py")
    if MARKER in sms:
        print("Internal SMS backend is already installed; no files changed.")
        return 0
    verify_backend_functions(sms)

    updates = {
        "apps/accounts/models.py": patch_models(read("apps/accounts/models.py")),
        "apps/accounts/admin.py": patch_admin(read("apps/accounts/admin.py")),
        "apps/accounts/sms_backends.py": patch_sms_backends(sms),
        "hmdbareblagh/settings.py": patch_settings(read("hmdbareblagh/settings.py")),
    }
    for test_rel in (
        "apps/accounts/test_ghasedak_single_sms.py",
        "apps/accounts/test_ghasedak_staff_reset_sms.py",
        "apps/accounts/test_sms_backends.py",
    ):
        if (ROOT / test_rel).is_file():
            updates[test_rel] = patch_ghasedak_test_file(read(test_rel))
    tracking_test = "apps/secretariat/test_online_requests.py"
    if (ROOT / tracking_test).is_file():
        updates[tracking_test] = patch_tracking_backend_test(read(tracking_test))
    new_files = {
        "apps/accounts/development_sms_models.py": (PACKAGE / "development_sms_models.py").read_text(encoding="utf-8"),
        "apps/accounts/internal_sms_backends.py": (PACKAGE / "internal_sms_backends.py").read_text(encoding="utf-8"),
        "apps/accounts/test_internal_sms_backends.py": (PACKAGE / "test_internal_sms_backends.py").read_text(encoding="utf-8"),
    }
    for rel in new_files:
        if (ROOT / rel).exists():
            fail(f"فایل مقصد از قبل وجود دارد؛ نصب متوقف شد تا چیزی بازنویسی نشود: {rel}")

    for rel, content in {**updates, **new_files}.items():
        if rel.endswith(".py"):
            syntax(str(ROOT / rel), content)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_root = ROOT / ".internal-sms-backups" / stamp
    changed = [rel for rel, content in updates.items() if not (ROOT / rel).is_file() or read(rel) != content]
    for rel in changed:
        dest = backup_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)

    written: list[str] = []
    try:
        for rel, content in updates.items():
            if read(rel) == content:
                continue
            write_atomic(ROOT / rel, content)
            written.append(rel)
        for rel, content in new_files.items():
            write_atomic(ROOT / rel, content)
            written.append(rel)
    except Exception as exc:
        for rel in reversed(written):
            backup = backup_root / rel
            target = ROOT / rel
            if backup.exists():
                shutil.copy2(backup, target)
            else:
                target.unlink(missing_ok=True)
        fail(f"نصب ناموفق بود؛ بازیابی تا حد ممکن انجام شد: {type(exc).__name__}: {exc}")

    print("Internal development SMS inbox installed.")
    print(f"Backup: {backup_root}")
    print("Added read-only superuser-only inbox in Django admin: /admin/accounts/developmentsmsmessage/")
    print("Ghasedak remains the default. Internal mode works only with DEBUG=True and never contacts a carrier.")
    print("Next: python manage.py makemigrations accounts && python manage.py migrate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
