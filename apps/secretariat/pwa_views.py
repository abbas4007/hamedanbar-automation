from __future__ import annotations

import base64
import binascii
import json
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.templatetags.static import static
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST
from django.shortcuts import redirect
from django.utils import timezone
from django.db import IntegrityError

from .pwa_models import WebPushSubscription

_ALLOWED_PUSH_HOSTS = (
    "fcm.googleapis.com",
    "updates.push.services.mozilla.com",
    "push.services.mozilla.com",
    "web.push.apple.com",
    "notify.windows.com",
)


def _valid_push_key(value, expected_length):
    try:
        if not isinstance(value, str) or not value or len(value) > 255:
            return False
        padded = value + ("=" * ((4 - len(value) % 4) % 4))
        decoded = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
        return len(decoded) == expected_length
    except (ValueError, UnicodeEncodeError, binascii.Error):
        return False


def _valid_push_endpoint(endpoint):
    try:
        parsed = urlsplit(endpoint)
        host = (parsed.hostname or "").lower().rstrip(".")
        return (
            parsed.scheme == "https"
            and bool(host)
            and host in _ALLOWED_PUSH_HOSTS
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and not parsed.fragment
            and bool(parsed.path)
            and len(endpoint) <= 2048
        )
    except (TypeError, ValueError):
        return False


@require_GET
def app_entry(request):
    """Role-aware root landing path so the single PWA manifest works for staff and members."""
    if not request.user.is_authenticated:
        return redirect("accounts:lawyer_login")
    # MemberProfile is authoritative: a member who was accidentally added
    # to a staff group must never land in the staff application.
    from apps.members.models import MemberProfile
    if MemberProfile.objects.filter(user_id=request.user.pk).exists():
        return redirect("lawyer_dashboard")
    if request.user.groups.filter(name__in=("Employees", "Managers")).exists():
        return redirect("secretariat:dashboard")
    return redirect("/accounts/")


def manifest(request):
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


@require_GET
def service_worker(request):
    # Served at the origin root to grant the app-wide scope. It intentionally
    # has no fetch/cache handler: authenticated letters and private pages are
    # never cached by this service worker.
    path = Path(__file__).parent / "static" / "secretariat" / "pwa" / "service-worker.js"
    if not path.is_file():
        return HttpResponse("Service worker asset missing", status=404)
    response = HttpResponse(path.read_text(encoding="utf-8"), content_type="application/javascript; charset=utf-8")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


@login_required
@ensure_csrf_cookie
@require_GET
def config(request):
    private_path = str(getattr(settings, "WEBPUSH_VAPID_PRIVATE_KEY_PATH", "") or "").strip()
    public_key = str(getattr(settings, "WEBPUSH_VAPID_PUBLIC_KEY", "") or "").strip()
    enabled = bool(
        public_key
        and private_path
        and Path(private_path).is_file()
        and str(getattr(settings, "WEBPUSH_VAPID_SUBJECT", "") or "").strip()
    )
    return JsonResponse({"enabled": enabled, "publicKey": public_key if enabled else ""})


@login_required
@require_POST
def subscribe(request):
    if len(request.body) > 12000:
        return JsonResponse({"ok": False, "error": "payload_too_large"}, status=413)
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({"ok": False, "error": "invalid_subscription"}, status=400)
    endpoint = str(data.get("endpoint", "") or "").strip()
    keys = data.get("keys")
    if not isinstance(keys, dict):
        return JsonResponse({"ok": False, "error": "invalid_subscription_keys"}, status=400)
    p256dh = str(keys.get("p256dh", "") or "").strip()
    auth = str(keys.get("auth", "") or "").strip()
    if not _valid_push_endpoint(endpoint):
        return JsonResponse({"ok": False, "error": "invalid_subscription"}, status=400)
    if not _valid_push_key(p256dh, 65) or not _valid_push_key(auth, 16):
        return JsonResponse({"ok": False, "error": "invalid_subscription_keys"}, status=400)
    # A Push endpoint is globally unique and must never be reassigned to a
    # different account merely because another authenticated session submits
    # the same endpoint. get_or_create handles the concurrent first-registration
    # race on the unique endpoint constraint without transferring ownership.
    try:
        subscription, created = WebPushSubscription.objects.get_or_create(
            endpoint=endpoint,
            defaults={
                "user": request.user,
                "p256dh": p256dh,
                "auth": auth,
                "user_agent": request.META.get("HTTP_USER_AGENT", "")[:512],
                "is_active": True,
            },
        )
    except IntegrityError:
        return JsonResponse({"ok": False, "error": "subscription_conflict"}, status=409)

    if subscription.user_id != request.user.pk:
        return JsonResponse({"ok": False, "error": "subscription_conflict"}, status=409)

    if not created:
        subscription.p256dh = p256dh
        subscription.auth = auth
        subscription.user_agent = request.META.get("HTTP_USER_AGENT", "")[:512]
        subscription.is_active = True
        subscription.last_seen_at = timezone.now()
        subscription.save(update_fields=(
            "p256dh", "auth", "user_agent", "is_active", "last_seen_at", "updated_at"
        ))
    return JsonResponse({"ok": True})


@login_required
@require_POST
def unsubscribe(request):
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({"ok": False, "error": "invalid_subscription"}, status=400)
    endpoint = str(data.get("endpoint", "") or "").strip()
    if not endpoint or len(endpoint) > 2048:
        return JsonResponse({"ok": False, "error": "endpoint_required"}, status=400)
    WebPushSubscription.objects.filter(user=request.user, endpoint=endpoint).update(is_active=False)
    return JsonResponse({"ok": True})

# HMB_PWA_UX_ICON_V2: force manifest refresh when app icons change
