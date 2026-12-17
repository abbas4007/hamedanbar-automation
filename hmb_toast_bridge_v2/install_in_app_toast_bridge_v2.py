from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
import shutil
import subprocess
import sys

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT = Path.cwd().resolve()
APP_STATIC = Path("apps/secretariat/static/secretariat/pwa")
SW_REL = APP_STATIC / "service-worker.js"
JS_REL = APP_STATIC / "in-app-toast.js"
CSS_REL = APP_STATIC / "in-app-toast.css"
FONT_REL = APP_STATIC / "fonts/Vazirmatn-Variable.woff2"
VERSION = "2026-12-08-in-app-toast-bridge-v2"
MARKER = "HMB_IN_APP_TOAST_BRIDGE_V2"
TEMPLATES = (
    Path("templates/base.html"),
    Path("apps/secretariat/templates/secretariat/base.html"),
    Path("apps/members/templates/members/lawyer_portal_base.html"),
    Path("apps/accounts/templates/accounts/staff_management_base.html"),
)


def fail(message: str) -> None:
    raise SystemExit(f"خطا: {message}\nبرای جلوگیری از تغییر ناقص، هیچ تغییری اعمال نشد.")


def read_utf8(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        fail(f"خواندن فایل {path} با UTF-8 ناموفق بود: {exc}")


def patch_service_worker(source: str) -> str:
    if MARKER in source and VERSION in source:
        return source
    if "function safeNotificationUrl(value)" not in source:
        fail("ساختار Service Worker با نسخه نصب‌شده مطابقت ندارد.")
    if 'self.addEventListener("push"' not in source or "async function displayPushNotification(payload)" not in source:
        fail("Push handler در Service Worker پیدا نشد.")

    # V1 selected only one WindowClient based on WindowClient.visibilityState.
    # That can miss the actual staff inbox when Chrome/PWA has several windows
    # or reports a different focused/visible client. V2 forwards to all same-
    # origin clients; the page-level listener chooses visibility and dedupes.
    pattern = re.compile(
        r"(?ms)^  // HMB_IN_APP_TOAST_V1: forward.*?"
        r"^  if \(toastClient\) \{\n"
        r"    toastClient\.postMessage\(.*?\);\n"
        r"  \}"
    )
    replacement = f'''  // {MARKER}: relay to all same-origin windows; each page handles visibility.
  const windows = await self.clients.matchAll({{ type: "window", includeUncontrolled: true }});
  const pageMessage = {{ type: "HMB_PUSH_RECEIVED", title, body, tag, url: target, receivedAt: Date.now() }};
  console.info("[HMB PWA] Relaying push to page clients", {{ windowCount: windows.length, tag }});
  for (const client of windows) {{
    try {{
      client.postMessage(pageMessage);
    }} catch (error) {{
      console.warn("[HMB PWA] Could not relay push to a page client", error);
    }}
  }}'''
    updated, count = pattern.subn(replacement, source, count=1)
    if count != 1:
        # Do not guess at an unknown service-worker layout.
        fail("بلوک انتخاب یک پنجره در Service Worker پیدا نشد؛ نسخه V1 مورد انتظار نصب نیست.")

    version_pattern = re.compile(r'(?m)^const HMB_SW_VERSION = ["\'][^"\']+["\'];$')
    updated, version_count = version_pattern.subn(f'const HMB_SW_VERSION = "{VERSION}";', updated, count=1)
    if version_count != 1:
        fail("ثابت نسخه Service Worker پیدا نشد.")
    if MARKER not in updated or VERSION not in updated or "client.postMessage(pageMessage)" not in updated:
        fail("اعتبارسنجی Service Worker نسخه ۲ ناموفق بود.")
    return updated


def patch_templates() -> dict[Path, str]:
    updates: dict[Path, str] = {}
    for rel in TEMPLATES:
        path = ROOT / rel
        if not path.is_file():
            continue
        source = read_utf8(path)
        updated = source.replace("?v=in-app-toast-v1", "?v=in-app-toast-v2")
        # Also migrate a previously bumped cache token if present.
        updated = updated.replace("?v=in-app-toast-v1.1", "?v=in-app-toast-v2")
        if "HMB_IN_APP_TOAST_V1_JS" in updated and "in-app-toast.js" in updated:
            if "?v=in-app-toast-v2" not in updated:
                fail(f"نسخه cache فایل JS در {rel} قابل تشخیص نیست.")
        if "HMB_IN_APP_TOAST_V1_CSS" in updated and "in-app-toast.css" in updated:
            if "?v=in-app-toast-v2" not in updated:
                fail(f"نسخه cache فایل CSS در {rel} قابل تشخیص نیست.")
        if updated != source:
            updates[path] = updated
    if not updates:
        # Idempotent repeat is okay only if every found template already points to v2.
        found = [ROOT / rel for rel in TEMPLATES if (ROOT / rel).is_file()]
        if not found:
            fail("هیچ قالب پایه پشتیبانی‌شده‌ای پیدا نشد.")
        stale = [p for p in found if "HMB_IN_APP_TOAST_V1_JS" in read_utf8(p) and "?v=in-app-toast-v2" not in read_utf8(p)]
        if stale:
            fail("قالب‌ها به نسخه JS قدیمی اشاره می‌کنند؛ اتصال امن قابل اصلاح خودکار نیست.")
    return updates


def syntax_check(path: Path) -> None:
    node = shutil.which("node")
    if not node:
        return
    result = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
    if result.returncode:
        fail(f"Syntax جاوااسکریپت نامعتبر است: {path.name}\n{result.stderr}")


def main() -> int:
    if not (ROOT / "manage.py").is_file():
        fail("اسکریپت را از ریشه پروژه، کنار manage.py اجرا کن.")
    sw_path = ROOT / SW_REL
    js_path = ROOT / JS_REL
    if not sw_path.is_file() or not js_path.is_file():
        fail("service-worker.js یا in-app-toast.js پیدا نشد؛ ابتدا نسخه Toast V1 را نصب کن.")

    sw_source = read_utf8(sw_path)
    js_source = read_utf8(js_path)
    if "HMB_IN_APP_TOAST_V1__" not in js_source or "function onServiceWorkerMessage(event)" not in js_source:
        fail("in-app-toast.js با نسخه V1 مورد انتظار مطابقت ندارد.")

    assets = PACKAGE_DIR / "assets"
    for filename in ("in-app-toast.js", "in-app-toast.css", "Vazirmatn-Variable.woff2"):
        if not (assets / filename).is_file():
            fail(f"فایل بسته ناقص است: {filename}")

    sw_updated = patch_service_worker(sw_source)
    template_updates = patch_templates()
    if not template_updates and MARKER not in sw_source:
        # A V1 template must exist; it is unsafe to patch only the worker.
        fail("هیچ قالبی برای تغییر cache-busting نسخه Toast پیدا نشد.")

    js_updated = (assets / "in-app-toast.js").read_text(encoding="utf-8")
    if "HMB_IN_APP_TOAST_V2__" not in js_updated or "Page received push relay" not in js_updated:
        fail("فایل JS نسخه ۲ فاقد marker یا logging تشخیصی است.")

    targets: dict[Path, bytes] = {
        sw_path: sw_updated.encode("utf-8"),
        js_path: js_updated.encode("utf-8"),
        ROOT / CSS_REL: (assets / "in-app-toast.css").read_bytes(),
        ROOT / FONT_REL: (assets / "Vazirmatn-Variable.woff2").read_bytes(),
    }
    for path, source in template_updates.items():
        targets[path] = source.encode("utf-8")

    # Validate JavaScript before writing anything.
    temp_js = PACKAGE_DIR / ".validate-in-app-toast.js"
    temp_sw = PACKAGE_DIR / ".validate-service-worker.js"
    try:
        temp_js.write_text(js_updated, encoding="utf-8")
        temp_sw.write_text(sw_updated, encoding="utf-8")
        syntax_check(temp_js)
        syntax_check(temp_sw)
    finally:
        temp_js.unlink(missing_ok=True)
        temp_sw.unlink(missing_ok=True)

    changed = {p: b for p, b in targets.items() if not p.is_file() or p.read_bytes() != b}
    if not changed:
        print(f"{VERSION} is already installed; no files changed.")
        return 0

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_root = ROOT / ".notification-pwa-fixes" / f"in-app-toast-bridge-v2-{stamp}"
    for path in changed:
        if path.is_file():
            backup = backup_root / path.relative_to(ROOT)
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup)

    written: list[Path] = []
    try:
        for path, content in changed.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(path.suffix + ".tmp")
            temp.write_bytes(content)
            temp.replace(path)
            written.append(path)
        final_sw = read_utf8(sw_path)
        final_js = read_utf8(js_path)
        if MARKER not in final_sw or VERSION not in final_sw:
            raise RuntimeError("Service Worker post-write verification failed.")
        if "HMB_IN_APP_TOAST_V2__" not in final_js or "Page received push relay" not in final_js:
            raise RuntimeError("Toast JS post-write verification failed.")
    except Exception:
        for path in reversed(written):
            backup = backup_root / path.relative_to(ROOT)
            if backup.is_file():
                shutil.copy2(backup, path)
            else:
                path.unlink(missing_ok=True)
        raise

    print("Hamedan Bar in-app Toast bridge V2 installed.")
    print(f"Backup: {backup_root}")
    print(f"Updated templates: {len(template_updates)}")
    print("Service Worker now relays each push to all same-origin windows; page JS shows it only when visible and deduplicates across tabs.")
    print("Hidden pages briefly queue a push relay and display it when they become visible (max age: 2 minutes).")
    print("No database migration; SMS and letter workflow unchanged.")
    print("Next: python manage.py check && python manage.py collectstatic --noinput")
    print("Restart Django, then hard-refresh the staff inbox. Celery restart is not required.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
