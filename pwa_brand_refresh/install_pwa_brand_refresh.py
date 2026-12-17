from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
ASSET_SOURCE = SCRIPT_DIR / "apps" / "secretariat" / "static" / "secretariat" / "pwa"
STATIC_REL = Path("apps/secretariat/static/secretariat/pwa")
SW_REL = STATIC_REL / "service-worker.js"
MANIFEST_REL = STATIC_REL / "manifest.webmanifest"

ASSET_FILES = (
    "icons/icon-192-v5.png",
    "icons/icon-512-v5.png",
    "icons/icon-maskable-192-v5.png",
    "icons/icon-maskable-512-v5.png",
    "icons/badge-96-v5.png",
    "notification-banner-v5.png",
)

TEMPLATES = (
    Path("apps/secretariat/templates/secretariat/base.html"),
    Path("apps/accounts/templates/accounts/base_lawyer.html"),
    Path("templates/base.html"),
)

NEW_DISPLAY_FUNCTION = r'''async function displayPushNotification(payload) {
  const eventTitle = String(payload.title || "رویداد جدید در کارتابل").trim().slice(0, 82);
  const title = `سامانه ابلاغ | ${eventTitle || "رویداد جدید"}`.slice(0, 100);
  const body = String(
    payload.body || "یک رویداد جدید در کارتابل شما ثبت شده است. برای مشاهده، اعلان را باز کنید."
  ).trim().slice(0, 180);
  const target = safeNotificationUrl(payload.url);
  const tag = String(payload.tag || `hmb-${Date.now()}`).slice(0, 120);
  const icon = new URL(HMB_NOTIFICATION_ICON, self.location.origin).href;
  const badge = new URL(HMB_NOTIFICATION_BADGE, self.location.origin).href;
  const image = new URL(HMB_NOTIFICATION_IMAGE, self.location.origin).href;

  const options = {
    body,
    icon,
    badge,
    image,
    tag,
    renotify: true,
    requireInteraction: true,
    silent: false,
    dir: "rtl",
    lang: "fa",
    timestamp: Number(payload.timestamp) || Date.now(),
    data: { url: target, tag },
    // Android supports vibration; desktop platforms safely ignore it.
    vibrate: [120, 60, 120],
    // Native action buttons are rendered only on platforms that support them.
    actions: [{ action: "open", title: "مشاهده ابلاغ" }]
  };

  await self.registration.showNotification(title, options);
  console.info("[HMB PWA] Branded notification displayed", { title, tag });

  const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  for (const client of windows) {
    client.postMessage({ type: "HMB_PUSH_RECEIVED", title, body, tag, url: target });
  }
}'''


def fail(message: str) -> None:
    raise SystemExit(message)


def find_root() -> Path:
    for candidate in (Path.cwd(), SCRIPT_DIR, *SCRIPT_DIR.parents):
        if (candidate / "manage.py").is_file() and (candidate / SW_REL).is_file():
            return candidate
    fail("ریشه پروژه پیدا نشد. پوشه pwa_brand_refresh را کنار manage.py استخراج و از ریشه پروژه اجرا کنید.")


def read_utf8(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        fail(f"خواندن فایل {path} با UTF-8 ناموفق بود: {exc}")


def patch_service_worker(source: str) -> str:
    if 'const HMB_SW_VERSION = "2026-12-08-brand-v5";' in source:
        return source

    old_version = 'const HMB_SW_VERSION = "2026-12-08-push-v4";'
    old_icon = 'const HMB_NOTIFICATION_ICON = "/static/secretariat/pwa/icons/icon-192.png";'
    if old_version not in source:
        fail("نسخه Service Worker با v4 مورد انتظار مطابقت ندارد؛ برای جلوگیری از جایگزینی اشتباه، نصب متوقف شد.")
    if old_icon not in source:
        fail("مسیر آیکون Service Worker پیدا نشد؛ هیچ تغییری اعمال نشد.")

    updated = source.replace(old_version, 'const HMB_SW_VERSION = "2026-12-08-brand-v5";', 1)
    updated = updated.replace(
        old_icon,
        '''const HMB_NOTIFICATION_ICON = "/static/secretariat/pwa/icons/icon-192-v5.png";
const HMB_NOTIFICATION_BADGE = "/static/secretariat/pwa/icons/badge-96-v5.png";
const HMB_NOTIFICATION_IMAGE = "/static/secretariat/pwa/notification-banner-v5.png";''',
        1,
    )

    start_marker = "async function displayPushNotification(payload) {"
    end_marker = "\n}\n\nself.addEventListener(\"push\""
    start = updated.find(start_marker)
    if start < 0:
        fail("تابع نمایش Push پیدا نشد؛ هیچ تغییری اعمال نشد.")
    end = updated.find(end_marker, start)
    if end < 0:
        fail("انتهای تابع نمایش Push پیدا نشد؛ هیچ تغییری اعمال نشد.")
    updated = updated[:start] + NEW_DISPLAY_FUNCTION + updated[end + 2:]

    # Keep native action-button and ordinary notification clicks on the same safe route.
    click_old = '''self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = safeNotificationUrl(event.notification?.data?.url);'''
    click_new = '''self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  if (event.action === "dismiss") return;
  const target = safeNotificationUrl(event.notification?.data?.url);'''
    if click_old in updated:
        updated = updated.replace(click_old, click_new, 1)

    if "HMB_NOTIFICATION_BADGE" not in updated or "HMB_NOTIFICATION_IMAGE" not in updated:
        fail("ثابت‌های برند اعلان پس از Patch پیدا نشدند.")
    old_fallback = '''      await self.registration.showNotification(
        String(payload.title || "اعلان جدید از سامانه ابلاغ").slice(0, 100),
        { body: String(payload.body || "یک رویداد جدید در کارتابل شما ثبت شده است.").slice(0, 180) }
      );'''
    new_fallback = '''      const fallbackTag = String(payload.tag || `hmb-${Date.now()}`).slice(0, 120);
      const fallbackTitle = `سامانه ابلاغ | ${String(payload.title || "رویداد جدید").slice(0, 82)}`.slice(0, 100);
      await self.registration.showNotification(fallbackTitle, {
        body: String(payload.body || "یک رویداد جدید در کارتابل شما ثبت شده است.").slice(0, 180),
        icon: new URL(HMB_NOTIFICATION_ICON, self.location.origin).href,
        badge: new URL(HMB_NOTIFICATION_BADGE, self.location.origin).href,
        tag: fallbackTag,
        dir: "rtl",
        lang: "fa",
        data: { url: safeNotificationUrl(payload.url), tag: fallbackTag }
      });
      console.info("[HMB PWA] Branded fallback notification displayed", { tag: fallbackTag });'''
    if old_fallback not in updated:
        fail("بلوک fallback اعلان در Service Worker نسخه v4 پیدا نشد؛ هیچ تغییری اعمال نشد.")
    updated = updated.replace(old_fallback, new_fallback, 1)

    if "Branded notification displayed" not in updated or "Branded fallback notification displayed" not in updated or "actions:" not in updated:
        fail("تابع اعلان برندشده کامل نشد.")
    return updated


def patch_manifest(source: str) -> str:
    try:
        manifest = json.loads(source)
    except json.JSONDecodeError as exc:
        fail(f"manifest.webmanifest معتبر نیست: {exc}")
    manifest["name"] = "سامانه ابلاغ کانون وکلای دادگستری استان همدان"
    manifest["short_name"] = "سامانه ابلاغ"
    manifest["description"] = "سامانه رسمی ابلاغ الکترونیکی کانون وکلای دادگستری استان همدان"
    manifest["lang"] = "fa"
    manifest["dir"] = "rtl"
    manifest["theme_color"] = "#0b1f38"
    manifest["background_color"] = "#0b1f38"
    manifest["icons"] = [
        {
            "src": "/static/secretariat/pwa/icons/icon-192-v5.png",
            "sizes": "192x192",
            "type": "image/png",
            "purpose": "any",
        },
        {
            "src": "/static/secretariat/pwa/icons/icon-512-v5.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "any",
        },
        {
            "src": "/static/secretariat/pwa/icons/icon-maskable-192-v5.png",
            "sizes": "192x192",
            "type": "image/png",
            "purpose": "maskable",
        },
        {
            "src": "/static/secretariat/pwa/icons/icon-maskable-512-v5.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "maskable",
        },
    ]
    return json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"


def patch_template(source: str) -> str:
    marker = "icon-192-v5.png"
    if marker in source:
        return source
    if "{% load static" not in source:
        source = "{% load static %}\n" + source
    link = '''    <link rel="icon" type="image/png" sizes="192x192" href="{% static 'secretariat/pwa/icons/icon-192-v5.png' %}">
    <link rel="apple-touch-icon" sizes="192x192" href="{% static 'secretariat/pwa/icons/icon-192-v5.png' %}">
'''
    if "</head>" not in source:
        # Some role templates inherit a shared base and do not own a document head.
        return source
    return source.replace("</head>", link + "</head>", 1)


def main() -> int:
    root = find_root()
    sw_path = root / SW_REL
    manifest_path = root / MANIFEST_REL
    if not sw_path.is_file() or not manifest_path.is_file():
        fail("فایل Service Worker یا manifest.webmanifest پیدا نشد.")

    for name in ASSET_FILES:
        if not (ASSET_SOURCE / name).is_file():
            fail(f"فایل دارایی بسته پیدا نشد: {ASSET_SOURCE / name}")

    changes: dict[Path, bytes] = {}
    sw_source = read_utf8(sw_path)
    changes[sw_path] = patch_service_worker(sw_source).encode("utf-8")
    manifest_source = read_utf8(manifest_path)
    changes[manifest_path] = patch_manifest(manifest_source).encode("utf-8")

    for rel in TEMPLATES:
        path = root / rel
        if path.is_file():
            source = read_utf8(path)
            updated = patch_template(source)
            if updated != source:
                changes[path] = updated.encode("utf-8")

    asset_destinations: dict[Path, bytes] = {}
    for name in ASSET_FILES:
        source = ASSET_SOURCE / name
        destination = root / STATIC_REL / name
        asset_destinations[destination] = source.read_bytes()

    all_targets = list(changes) + list(asset_destinations)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_root = root / ".notification-pwa-fixes" / f"brand-refresh-{stamp}"
    backed_up = 0
    for target in all_targets:
        if target.is_file():
            backup_path = backup_root / target.relative_to(root)
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup_path)
            backed_up += 1

    # Write only after all inputs and transformations have passed validation.
    for target, content in changes.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    for target, content in asset_destinations.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    # Syntax sanity checks for the installed manifest and service worker.
    json.loads(manifest_path.read_text(encoding="utf-8"))
    installed_sw = sw_path.read_text(encoding="utf-8")
    for required in ("2026-12-08-brand-v5", "HMB_NOTIFICATION_BADGE", "HMB_NOTIFICATION_IMAGE", "showNotification"):
        if required not in installed_sw:
            fail(f"اعتبارسنجی پس از نصب ناموفق بود: {required}")

    print("Hamedan Bar PWA brand refresh installed.")
    print(f"Backup: {backup_root if backed_up else 'no pre-existing target files'}")
    print(f"Updated source files: {len(changes)}")
    print(f"Installed branded assets: {len(asset_destinations)}")
    print("No database migration is required.")
    print("Next: python manage.py check")
    print("Next: python manage.py collectstatic --noinput")
    print("Then restart Django; a Celery restart is not required for this static/UI-only change.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
