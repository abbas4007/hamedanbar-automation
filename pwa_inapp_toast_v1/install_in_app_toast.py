from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
import shutil
import sys

PACKAGE_DIR = Path(__file__).resolve().parent
APP_STATIC = Path("apps/secretariat/static/secretariat/pwa")
SW_REL = APP_STATIC / "service-worker.js"
CSS_REL = APP_STATIC / "in-app-toast.css"
JS_REL = APP_STATIC / "in-app-toast.js"
FONT_REL = APP_STATIC / "fonts/Vazirmatn-Variable.woff2"
VERSION = "2026-12-08-in-app-toast-v1"
MARKER = "HMB_IN_APP_TOAST_V1"

TEMPLATES = (
    Path("templates/base.html"),
    Path("apps/secretariat/templates/secretariat/base.html"),
    Path("apps/members/templates/members/lawyer_portal_base.html"),
    Path("apps/accounts/templates/accounts/staff_management_base.html"),
)

CSS_INCLUDE = '''\n    {% if request.user.is_authenticated %}\n    <!-- HMB_IN_APP_TOAST_V1_CSS -->\n    <link rel="stylesheet" href="{% static 'secretariat/pwa/in-app-toast.css' %}?v=in-app-toast-v1">\n    {% endif %}\n'''
JS_INCLUDE = '''\n{% if request.user.is_authenticated %}\n<!-- HMB_IN_APP_TOAST_V1_JS -->\n<script src="{% static 'secretariat/pwa/in-app-toast.js' %}?v=in-app-toast-v1" defer></script>\n{% endif %}\n'''


def fail(message: str) -> None:
    raise SystemExit(message)


def read_utf8(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        fail(f"خواندن فایل {path} با UTF-8 ناموفق بود: {exc}")


def patch_service_worker(source: str) -> str:
    if MARKER in source and VERSION in source:
        return source

    if "function safeNotificationUrl(value)" not in source:
        fail("ساختار Service Worker با نسخه فعال پروژه مطابقت ندارد؛ هیچ فایلی تغییر نکرد.")
    if 'self.addEventListener("push"' not in source or "async function displayPushNotification(payload)" not in source:
        fail("Push handler در Service Worker پیدا نشد؛ هیچ فایلی تغییر نکرد.")

    block = re.compile(
        r'''(?m)^  const windows = await self\.clients\.matchAll\(\{ type: "window", includeUncontrolled: true \}\);\n'''
        r'''  for \(const client of windows\) \{\n'''
        r'''    client\.postMessage\(\{ type: "HMB_PUSH_RECEIVED", title, body, tag, url: target \}\);\n'''
        r'''  \}'''
    )
    replacement = f'''  // {MARKER}: forward to one visible/focused page to avoid duplicate in-page toasts across tabs.
  const windows = await self.clients.matchAll({{ type: "window", includeUncontrolled: true }});
  const visibleWindows = windows.filter((client) => client.visibilityState === "visible");
  const toastClient = visibleWindows.find((client) => client.focused) || visibleWindows[0];
  if (toastClient) {{
    toastClient.postMessage({{ type: "HMB_PUSH_RECEIVED", title, body, tag, url: target, receivedAt: Date.now() }});
  }}'''

    if MARKER not in source:
        source, count = block.subn(replacement, source, count=1)
        if count != 1:
            fail("بلوک ارسال پیام از Service Worker به صفحه پیدا نشد؛ هیچ فایلی تغییر نکرد.")
    else:
        if 'client.postMessage({ type: "HMB_PUSH_RECEIVED"' not in source:
            fail("نشانگر Toast موجود است اما پیام‌رسانی Service Worker ناقص است.")

    version_re = re.compile(r'(?m)^const HMB_SW_VERSION = ["\'][^"\']+["\'];$')
    source, version_count = version_re.subn(f'const HMB_SW_VERSION = "{VERSION}";', source, count=1)
    if version_count != 1:
        fail("ثابت نسخه Service Worker پیدا نشد؛ هیچ فایلی تغییر نکرد.")

    required = (MARKER, VERSION, 'type: "HMB_PUSH_RECEIVED"', "showNotification")
    if not all(token in source for token in required):
        fail("اعتبارسنجی Service Worker بعد از اصلاح ناموفق بود.")
    return source


def patch_template(source: str, relative: Path) -> str:
    if "{% load static" not in source and "{% load" not in source:
        source = "{% load static %}\n" + source
    elif "{% load static" not in source:
        # Preserve existing libraries while adding Django's static tag library.
        first_tag_end = source.find("%}")
        if first_tag_end < 0:
            fail(f"تگ load در {relative} قابل اصلاح نیست.")
        first_tag = source[: first_tag_end + 2]
        if "static" not in first_tag.split():
            source = source[: first_tag_end + 2] + "\n{% load static %}" + source[first_tag_end + 2 :]

    if "HMB_IN_APP_TOAST_V1_CSS" not in source:
        if "</head>" not in source.lower():
            fail(f"تگ </head> در {relative} پیدا نشد.")
        match = re.search(r"</head\s*>", source, flags=re.IGNORECASE)
        source = source[: match.start()] + CSS_INCLUDE + source[match.start() :]

    if "HMB_IN_APP_TOAST_V1_JS" not in source:
        match = list(re.finditer(r"</body\s*>", source, flags=re.IGNORECASE))
        if not match:
            fail(f"تگ </body> در {relative} پیدا نشد.")
        last = match[-1]
        source = source[: last.start()] + JS_INCLUDE + source[last.start() :]

    if source.count("HMB_IN_APP_TOAST_V1_CSS") != 1 or source.count("HMB_IN_APP_TOAST_V1_JS") != 1:
        fail(f"اتصال Toast در {relative} تکراری یا ناقص است.")
    return source


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def main() -> int:
    root = Path.cwd().resolve()
    if not (root / "manage.py").is_file():
        fail("این دستور را از ریشه پروژه، کنار manage.py اجرا کن.")

    sw_path = root / SW_REL
    if not sw_path.is_file():
        fail(f"Service Worker پیدا نشد: {SW_REL}")

    assets = PACKAGE_DIR / "assets"
    for name in ("in-app-toast.js", "in-app-toast.css", "Vazirmatn-Variable.woff2"):
        if not (assets / name).is_file():
            fail(f"فایل بسته ناقص است: {name}")

    found_templates = [root / rel for rel in TEMPLATES if (root / rel).is_file()]
    if not found_templates:
        fail("هیچ‌یک از قالب‌های پایه سامانه پیدا نشد.")

    # Transform all text sources before making any change.
    original_sw = read_utf8(sw_path)
    updated_sw = patch_service_worker(original_sw)
    template_updates: dict[Path, bytes] = {}
    for path in found_templates:
        rel = path.relative_to(root)
        original = read_utf8(path)
        updated = patch_template(original, rel)
        if updated != original:
            template_updates[path] = updated.encode("utf-8")

    targets: dict[Path, bytes] = {
        sw_path: updated_sw.encode("utf-8"),
        root / CSS_REL: (assets / "in-app-toast.css").read_bytes(),
        root / JS_REL: (assets / "in-app-toast.js").read_bytes(),
        root / FONT_REL: (assets / "Vazirmatn-Variable.woff2").read_bytes(),
        **template_updates,
    }

    changed = {path: data for path, data in targets.items() if not path.exists() or path.read_bytes() != data}
    if not changed:
        print(f"{VERSION} is already installed; no files changed.")
        return 0

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_root = root / ".notification-pwa-fixes" / f"in-app-toast-{stamp}"
    backed_up = 0
    for path in changed:
        if path.is_file():
            backup_path = backup_root / path.relative_to(root)
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup_path)
            backed_up += 1

    try:
        for path, data in changed.items():
            write_atomic(path, data)
        # Post-write verification.
        sw_check = read_utf8(sw_path)
        if VERSION not in sw_check or MARKER not in sw_check:
            raise RuntimeError("Service Worker version/message forwarding validation failed.")
        for path in found_templates:
            check = read_utf8(path)
            if "HMB_IN_APP_TOAST_V1_CSS" not in check or "HMB_IN_APP_TOAST_V1_JS" not in check:
                raise RuntimeError(f"Template integration validation failed: {path.relative_to(root)}")
        js_check = read_utf8(root / JS_REL)
        if "HMB_PUSH_RECEIVED" not in js_check or "showNotification" in js_check:
            raise RuntimeError("In-app toast JavaScript validation failed.")
    except Exception:
        # Restore the complete set of modified pre-existing files on failure.
        for path in changed:
            backup_path = backup_root / path.relative_to(root)
            if backup_path.exists():
                shutil.copy2(backup_path, path)
            elif path.exists():
                path.unlink()
        raise

    print("Hamedan Bar In-App Toast installed.")
    print(f"Backup: {backup_root if backed_up else 'no pre-existing files'}")
    print(f"Updated templates: {len(template_updates)}")
    print("Installed: Persian toast JS/CSS, local Vazirmatn font, and visible-client Service Worker messaging.")
    print("No migration. SMS, notification models, and letter workflow were not changed.")
    print("Next: python manage.py check && python manage.py collectstatic --noinput")
    print("Then restart Django and hard-refresh the browser. Celery restart is not required.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
