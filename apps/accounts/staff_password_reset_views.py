from __future__ import annotations

import hashlib
import hmac
import logging

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .rate_limits import get_client_ip
from .staff_password_reset_services import (
    StaffPasswordResetInvalid,
    StaffPasswordResetLocked,
    StaffPasswordResetRateLimited,
    get_verified_staff_password_reset_challenge,
    issue_staff_password_reset_code,
    reset_staff_password,
    verify_staff_password_reset_code,
)

logger = logging.getLogger(__name__)

REQUEST_SESSION_KEY = "staff_password_reset_challenge_id"
VERIFIED_SESSION_KEY = "staff_password_reset_verified_id"
PUBLIC_NOTICE = (
    "اگر حساب کارکنان فعال و شماره موبایل ثبت‌شده داشته باشد، "
    "کد بازیابی برای آن ارسال می‌شود. در غیر این صورت با مدیر سامانه تماس بگیرید."
)


def _session_digest(request) -> str:
    key = request.session.session_key or ""
    return hmac.new(
        str(settings.SECRET_KEY).encode("utf-8"),
        key.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _consume_ip_budget(request) -> bool:
    """Five recovery requests per IP per 15 minutes; fail closed on cache errors."""
    ip = get_client_ip(request)
    digest = hmac.new(
        str(settings.SECRET_KEY).encode("utf-8"),
        ip.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    key = f"accounts:staff-password-reset-ip:v1:{digest}"
    try:
        if cache.add(key, 1, timeout=900):
            count = 1
        else:
            try:
                count = int(cache.incr(key))
            except ValueError:
                if cache.add(key, 1, timeout=900):
                    count = 1
                else:
                    count = int(cache.incr(key))
    except Exception as exc:
        raise RuntimeError("Password-reset rate-limit cache unavailable") from exc
    return count <= 5


def _no_store(response):
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    return response


@never_cache
@require_http_methods(["GET", "POST"])
def staff_password_reset_request(request):
    if request.method == "GET":
        return _no_store(render(request, "accounts/staff_password_reset_request.html"))

    request.session.pop(REQUEST_SESSION_KEY, None)
    request.session.pop(VERIFIED_SESSION_KEY, None)

    try:
        allowed = _consume_ip_budget(request)
    except RuntimeError:
        logger.error("Staff password reset blocked because the shared rate-limit cache is unavailable")
        return _no_store(
            render(
                request,
                "accounts/staff_password_reset_request.html",
                {"error_message": "در حال حاضر امکان بررسی امنیتی درخواست وجود ندارد. کمی بعد دوباره تلاش کنید."},
                status=503,
            )
        )

    if not allowed:
        return _no_store(
            render(
                request,
                "accounts/staff_password_reset_request.html",
                {"error_message": "تعداد درخواست‌ها بیش از حد مجاز است. ۱۵ دقیقه دیگر دوباره تلاش کنید."},
                status=429,
            )
        )

    # A fresh session key prevents an attacker from planting a known session
    # identifier before the password-reset challenge is issued.
    request.session.cycle_key()
    try:
        challenge_id = issue_staff_password_reset_code(
            username=request.POST.get("username", ""),
            session_digest=_session_digest(request),
        )
    except StaffPasswordResetRateLimited:
        challenge_id = None

    if challenge_id is not None:
        request.session[REQUEST_SESSION_KEY] = challenge_id
        request.session.set_expiry(600)

    return _no_store(redirect("accounts:staff_password_reset_verify"))


@never_cache
@require_http_methods(["GET", "POST"])
def staff_password_reset_verify(request):
    challenge_id = request.session.get(REQUEST_SESSION_KEY)
    if request.method == "GET":
        return _no_store(
            render(
                request,
                "accounts/staff_password_reset_verify.html",
                {"challenge_available": challenge_id is not None},
            )
        )

    if challenge_id is None:
        return _no_store(
            render(
                request,
                "accounts/staff_password_reset_verify.html",
                {
                    "challenge_available": False,
                    "error_message": "کد صحیح نیست یا اعتبار آن پایان یافته است. درخواست بازیابی را دوباره آغاز کنید.",
                },
                status=400,
            )
        )

    try:
        verified = verify_staff_password_reset_code(
            challenge_id=challenge_id,
            code=request.POST.get("code", ""),
            session_digest=_session_digest(request),
        )
    except StaffPasswordResetLocked:
        verified = False
        error_message = "کد صحیح نیست یا اعتبار آن پایان یافته است. درخواست بازیابی را دوباره آغاز کنید."
    else:
        error_message = "کد صحیح نیست یا اعتبار آن پایان یافته است. درخواست بازیابی را دوباره آغاز کنید."

    if not verified:
        return _no_store(
            render(
                request,
                "accounts/staff_password_reset_verify.html",
                {"challenge_available": True, "error_message": error_message},
                status=400,
            )
        )

    request.session[VERIFIED_SESSION_KEY] = challenge_id
    request.session.set_expiry(600)
    return _no_store(redirect("accounts:staff_password_reset_new_password"))


@never_cache
@require_http_methods(["GET", "POST"])
def staff_password_reset_new_password(request):
    challenge_id = request.session.get(VERIFIED_SESSION_KEY)
    if challenge_id is None:
        return _no_store(
            render(
                request,
                "accounts/staff_password_reset_request.html",
                {"error_message": "ابتدا باید کد بازیابی را تأیید کنید."},
                status=400,
            )
        )

    challenge = get_verified_staff_password_reset_challenge(
        challenge_id=challenge_id,
        session_digest=_session_digest(request),
    )
    if challenge is None:
        request.session.pop(REQUEST_SESSION_KEY, None)
        request.session.pop(VERIFIED_SESSION_KEY, None)
        return _no_store(
            render(
                request,
                "accounts/staff_password_reset_request.html",
                {"error_message": "مهلت تأیید پایان یافته است. درخواست بازیابی را دوباره آغاز کنید."},
                status=400,
            )
        )

    if request.method == "GET":
        return _no_store(render(request, "accounts/staff_password_reset_new_password.html"))

    password1 = request.POST.get("new_password1", "")
    password2 = request.POST.get("new_password2", "")
    if password1 != password2:
        return _no_store(
            render(
                request,
                "accounts/staff_password_reset_new_password.html",
                {"error_message": "تکرار رمز عبور با رمز جدید مطابقت ندارد."},
                status=400,
            )
        )

    try:
        reset_staff_password(
            challenge_id=challenge_id,
            session_digest=_session_digest(request),
            new_password=password1,
        )
    except ValidationError as exc:
        return _no_store(
            render(
                request,
                "accounts/staff_password_reset_new_password.html",
                {"error_message": " ".join(exc.messages)},
                status=400,
            )
        )
    except StaffPasswordResetInvalid:
        request.session.pop(REQUEST_SESSION_KEY, None)
        request.session.pop(VERIFIED_SESSION_KEY, None)
        return _no_store(
            render(
                request,
                "accounts/staff_password_reset_request.html",
                {"error_message": "درخواست بازیابی معتبر نیست یا مهلت آن پایان یافته است."},
                status=400,
            )
        )

    # Changing the password changes Django's session auth hash, invalidating
    # existing authenticated sessions. Flush this anonymous recovery session too.
    request.session.flush()
    return _no_store(render(request, "accounts/staff_password_reset_done.html"))
