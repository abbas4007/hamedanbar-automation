from __future__ import annotations

import ast
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
APP_STATIC = Path('apps/secretariat/static/secretariat/pwa')
SW_REL = APP_STATIC / 'service-worker.js'
PWA_VIEWS_REL = Path('apps/secretariat/pwa_views.py')
MANIFEST_REL = APP_STATIC / 'manifest.webmanifest'
VERSION = '2026-12-08-compact-v7'
ASSET_NAMES = (
    'icon-192-v5.png',
    'icon-512-v5.png',
    'icon-maskable-192-v5.png',
    'icon-maskable-512-v5.png',
    'badge-96-v5.png',
)

NEW_CONSTANTS = '''const HMB_SW_VERSION = "2026-12-08-compact-v7";
const HMB_NOTIFICATION_ICON = "/static/secretariat/pwa/icons/icon-192-v5.png";
const HMB_NOTIFICATION_BADGE = "/static/secretariat/pwa/icons/badge-96-v5.png";'''

NEW_DISPLAY_FUNCTION = r'''async function displayPushNotification(payload) {
  // Keep the content concise. The operating system controls toast dimensions,
  // native font and text alignment; the web notification API exposes no CSS.
  const title = "سامانه ابلاغ کانون";
  const body = String(
    payload.title || payload.body || "رویداد جدیدی در کارتابل شما ثبت شد."
  ).replace(/\s+/g, " ").trim().slice(0, 76);
  const target = safeNotificationUrl(payload.url);
  const tag = String(payload.tag || `hmb-${Date.now()}`).slice(0, 120);

  await self.registration.showNotification(title, {
    body,
    icon: HMB_NOTIFICATION_ICON,
    badge: HMB_NOTIFICATION_BADGE,
    tag,
    renotify: false,
    requireInteraction: false,
    silent: false,
    dir: "rtl",
    lang: "fa-IR",
    timestamp: Number(payload.timestamp) || Date.now(),
    data: { url: target, tag }
  });

  console.info("[HMB PWA] Compact notification displayed", { tag });
  const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  for (const client of windows) {
    client.postMessage({ type: "HMB_PUSH_RECEIVED", title, body, tag, url: target });
  }
}'''


def fail(message: str) -> None:
    raise SystemExit(message)


def read_utf8(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8-sig')
    except UnicodeDecodeError as exc:
        fail(f'خواندن {path} با UTF-8 ناموفق بود: {exc}')


def replace_worker(source: str) -> str:
    if VERSION in source:
        return source
    if 'function safeNotificationUrl(value)' not in source or 'self.addEventListener("push"' not in source:
        fail('ساختار Service Worker با نسخه مورد انتظار سازگار نیست؛ هیچ تغییری اعمال نشد.')
    if 'async function displayPushNotification(payload)' not in source:
        fail('تابع نمایش اعلان در Service Worker پیدا نشد؛ هیچ تغییری اعمال نشد.')

    # Replace the version/icon/badge/image constants as a single known block.
    const_pattern = re.compile(
        r'(?m)^const HMB_SW_VERSION = [^\n]+;\n(?:const HMB_NOTIFICATION_[A-Z_]+ = [^\n]+;\n)*'
    )
    source, count = const_pattern.subn(NEW_CONSTANTS + '\n', source, count=1)
    if count != 1:
        fail('بلوک ثابت‌های نسخه/آیکون Service Worker پیدا نشد؛ هیچ تغییری اعمال نشد.')

    function_start = source.find("async function displayPushNotification(payload) {")
    push_listener = source.find('self.addEventListener("push"', function_start + 1)
    function_end = source.rfind("\n}", function_start, push_listener)
    if function_start < 0 or push_listener < 0 or function_end < 0:
        fail('بدنه تابع نمایش اعلان قابل جایگزینی امن نبود؛ هیچ تغییری اعمال نشد.')
    source = source[:function_start] + NEW_DISPLAY_FUNCTION + source[function_end + 2:]

    # Ensure no rich/large notification options remain in the push handler.
    if VERSION not in source or 'image:' in source or 'actions:' in source or 'HMB_NOTIFICATION_IMAGE' in source:
        fail('اعتبارسنجی اعلان جمع‌وجور ناموفق بود؛ هیچ تغییری اعمال نشد.')
    if 'requireInteraction: false' not in source or 'dir: "rtl"' not in source or 'lang: "fa-IR"' not in source:
        fail('گزینه‌های زبان و رفتار اعلان کامل نیستند؛ هیچ تغییری اعمال نشد.')
    return source


def manifest_payload() -> dict:
    return {
        'id': '/',
        'name': 'سامانه ابلاغ کانون وکلای دادگستری استان همدان',
        'short_name': 'سامانه ابلاغ',
        'description': 'سامانه رسمی ابلاغ الکترونیکی کانون وکلای دادگستری استان همدان',
        'lang': 'fa',
        'dir': 'rtl',
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'background_color': '#0b1f38',
        'theme_color': '#0b1f38',
        'icons': [
            {'src': '/static/secretariat/pwa/icons/icon-192-v5.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/static/secretariat/pwa/icons/icon-512-v5.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/static/secretariat/pwa/icons/icon-maskable-192-v5.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'maskable'},
            {'src': '/static/secretariat/pwa/icons/icon-maskable-512-v5.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
    }


def replace_manifest_view(source: str) -> str:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        fail(f'pwa_views.py از نظر Python معتبر نیست: {exc}')
    funcs = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == 'manifest']
    if len(funcs) != 1 or not isinstance(funcs[0], ast.FunctionDef):
        fail('تابع manifest در pwa_views.py دقیقاً یک‌بار پیدا نشد؛ هیچ تغییری اعمال نشد.')
    node = funcs[0]
    if node.decorator_list:
        fail('تابع manifest دارای decorator غیرمنتظره است؛ از جایگزینی خودکار صرف‌نظر شد.')

    replacement = '''def manifest(request):
    payload = {
        "id": "/",
        "name": "سامانه ابلاغ کانون وکلای دادگستری استان همدان",
        "short_name": "سامانه ابلاغ",
        "description": "سامانه رسمی ابلاغ الکترونیکی کانون وکلای دادگستری استان همدان",
        "lang": "fa",
        "dir": "rtl",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#0b1f38",
        "theme_color": "#0b1f38",
        "icons": [
            {"src": static("secretariat/pwa/icons/icon-192-v5.png"), "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": static("secretariat/pwa/icons/icon-512-v5.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": static("secretariat/pwa/icons/icon-maskable-192-v5.png"), "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
            {"src": static("secretariat/pwa/icons/icon-maskable-512-v5.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    response = JsonResponse(payload)
    response["Content-Type"] = "application/manifest+json; charset=utf-8"
    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response
'''
    lines = source.splitlines(keepends=True)
    start = node.lineno - 1
    end = node.end_lineno
    updated = ''.join(lines[:start]) + replacement + ''.join(lines[end:])
    try:
        ast.parse(updated)
    except SyntaxError as exc:
        fail(f'نسخه جدید pwa_views.py معتبر نیست: {exc}')
    return updated


def main() -> int:
    root = Path.cwd().resolve()
    if not (root / 'manage.py').is_file():
        fail('این دستور را از ریشه پروژه، کنار manage.py اجرا کن.')

    sw_path = root / SW_REL
    views_path = root / PWA_VIEWS_REL
    if not sw_path.is_file() or not views_path.is_file():
        fail('service-worker.js یا apps/secretariat/pwa_views.py پیدا نشد؛ هیچ تغییری اعمال نشد.')

    asset_source = PACKAGE_DIR / 'assets'
    for name in ASSET_NAMES:
        if not (asset_source / name).is_file():
            fail(f'فایل آیکون بسته ناقص است: {name}')

    original_sw = read_utf8(sw_path)
    original_views = read_utf8(views_path)
    updated_sw = replace_worker(original_sw)
    updated_views = replace_manifest_view(original_views)
    manifest_file = json.dumps(manifest_payload(), ensure_ascii=False, indent=2) + '\n'

    targets: dict[Path, bytes] = {
        sw_path: updated_sw.encode('utf-8'),
        views_path: updated_views.encode('utf-8'),
        root / MANIFEST_REL: manifest_file.encode('utf-8'),
    }
    for name in ASSET_NAMES:
        targets[root / APP_STATIC / 'icons' / name] = (asset_source / name).read_bytes()

    changed = {path: data for path, data in targets.items() if not path.exists() or path.read_bytes() != data}
    if not changed:
        print(f'{VERSION} is already installed; no files changed.')
        return 0

    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    backup_root = root / '.notification-pwa-fixes' / f'compact-v7-{stamp}'
    for path in changed:
        if path.is_file():
            backup_path = backup_root / path.relative_to(root)
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup_path)

    for path, data in changed.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + '.tmp')
        temp.write_bytes(data)
        temp.replace(path)

    # Post-write checks; restore all changed existing files if validation fails.
    try:
        ast.parse(views_path.read_text(encoding='utf-8'))
        check_sw = sw_path.read_text(encoding='utf-8')
        if VERSION not in check_sw or 'image:' in check_sw or 'actions:' in check_sw:
            raise RuntimeError('Service Worker compact validation failed')
        check_manifest = json.loads((root / MANIFEST_REL).read_text(encoding='utf-8'))
        if not any('icon-192-v5.png' in x.get('src', '') for x in check_manifest.get('icons', [])):
            raise RuntimeError('Static manifest icon validation failed')
    except Exception:
        if backup_root.exists():
            for path in changed:
                backup_path = backup_root / path.relative_to(root)
                if backup_path.exists():
                    shutil.copy2(backup_path, path)
                elif path.exists():
                    path.unlink()
        raise

    print('Hamedan Bar compact notification v7 installed.')
    print(f'Backup: {backup_root}')
    print('Updated: actual dynamic /pwa/manifest.webmanifest view, static manifest, Service Worker, and v5 icon assets.')
    print('Notification content is shorter; image/actions/requireInteraction were removed.')
    print('No database migration. Restart Django, collectstatic, then update the browser Service Worker.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
