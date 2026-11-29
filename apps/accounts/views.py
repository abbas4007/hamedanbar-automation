import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render, resolve_url
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST, require_http_methods

from .managers import (
    EMPLOYEES_GROUP_NAME,
    LEGACY_LAWYERS_GROUP_NAME,
    LAWYERS_GROUP_NAME,
    MANAGERS_GROUP_NAME,
)
from .rate_limits import (
    RateLimitBackendUnavailable,
    check_lawyer_otp_issue,
    check_lawyer_otp_verify,
    check_staff_login,
    clear_staff_login_identity,
)
from .services import (
    OTPAttemptLimitExceeded,
    OTPDeliveryError,
    OTPExpired,
    OTPInvalidCode,
    OTPRateLimitExceeded,
    OTPUserNotFound,
    issue_login_otp,
    verify_login_otp,
)
from .utils import normalize_mobile

logger = logging.getLogger(__name__)

OTP_MOBILE_SESSION_KEY = "accounts_otp_mobile"
OTP_NEXT_SESSION_KEY = "accounts_otp_next_url"
STAFF_GROUP_NAMES = (EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
DEFAULT_MODEL_BACKEND = "django.contrib.auth.backends.ModelBackend"
STAFF_LOGIN_ERROR = "نام کاربری یا رمز عبور نادرست است."
RATE_LIMIT_ERROR = "تعداد درخواست‌ها بیش از حد مجاز است. لطفاً پس از مدتی دوباره تلاش کنید."
RATE_LIMIT_UNAVAILABLE = "در حال حاضر امکان بررسی امنیت ورود وجود ندارد. لطفاً کمی بعد دوباره تلاش کنید."


def _is_json_request(request):
    accept = request.headers.get("Accept", "")
    requested_with = request.headers.get("X-Requested-With", "")
    return "application/json" in accept or requested_with.lower() == "xmlhttprequest"


def _is_safe_next_url(request, candidate):
    if not candidate:
        return None
    if url_has_allowed_host_and_scheme(
        url=candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return None


def _redirect_after_login(request, setting_name, candidate=None):
    safe_candidate = _is_safe_next_url(request, candidate)
    if safe_candidate:
        return redirect(safe_candidate)

    destination = getattr(settings, setting_name, None)
    if destination is None:
        destination = getattr(settings, "LOGIN_REDIRECT_URL", "/")
    return redirect(resolve_url(destination))


def _login_verified_lawyer(request, user):
    """Start a Django session after OTP has already been verified."""
    configured_backends = getattr(
        settings,
        "AUTHENTICATION_BACKENDS",
        [DEFAULT_MODEL_BACKEND],
    )
    if DEFAULT_MODEL_BACKEND not in configured_backends:
        raise ImproperlyConfigured(
            "برای ورود OTP باید django.contrib.auth.backends.ModelBackend "
            "در AUTHENTICATION_BACKENDS فعال باشد."
        )

    login(request, user, backend=DEFAULT_MODEL_BACKEND)


def _rate_limited_response(
    request,
    *,
    template_name=None,
    context=None,
    message=RATE_LIMIT_ERROR,
    retry_after=60,
    json_response=False,
):
    retry_after = max(1, int(retry_after or 1))
    if json_response or _is_json_request(request):
        response = JsonResponse(
            {"ok": False, "detail": message, "retry_after": retry_after},
            status=429,
        )
    else:
        messages.error(request, message)
        response = render(request, template_name, context or {}, status=429)

    response["Retry-After"] = str(retry_after)
    response["Cache-Control"] = "no-store"
    return response


def _rate_limit_backend_error():
    logger.exception("Authentication rate-limit cache is unavailable")
    response = HttpResponse(RATE_LIMIT_UNAVAILABLE, status=503)
    response["Cache-Control"] = "no-store"
    return response


@require_http_methods(["GET", "POST"])
def staff_login(request):
    """Authenticate staff with username/password, protected by IP throttles."""
    if request.method == "GET":
        return render(
            request,
            "accounts/staff_login.html",
            {"next": _is_safe_next_url(request, request.GET.get("next")) or ""},
        )

    username = (request.POST.get("username") or "").strip()
    password = request.POST.get("password") or ""

    try:
        decision = check_staff_login(request, username)
    except RateLimitBackendUnavailable:
        return _rate_limit_backend_error()

    if not decision.allowed:
        return _rate_limited_response(
            request,
            template_name="accounts/staff_login.html",
            context={
                "username": username,
                "next": _is_safe_next_url(request, request.POST.get("next")) or "",
            },
            retry_after=decision.retry_after,
        )

    user = authenticate(request, username=username, password=password)
    belongs_to_staff_group = (
        user is not None
        and user.groups.filter(name__in=STAFF_GROUP_NAMES).exists()
    )
    is_allowed_staff = (
        user is not None
        and user.is_active
        and (belongs_to_staff_group or user.is_staff or user.is_superuser)
    )

    if not is_allowed_staff:
        if _is_json_request(request):
            response = JsonResponse(
                {"ok": False, "detail": STAFF_LOGIN_ERROR},
                status=400,
            )
            response["Cache-Control"] = "no-store"
            return response
        return render(
            request,
            "accounts/staff_login.html",
            {
                "username": username,
                "next": _is_safe_next_url(request, request.POST.get("next")) or "",
                "error_message": STAFF_LOGIN_ERROR,
            },
            status=400,
        )

    # Clear only the per-IP+username bucket after success. The IP-wide bucket
    # remains in force to protect other accounts on the same source address.
    try:
        clear_staff_login_identity(request, username)
    except RateLimitBackendUnavailable:
        logger.warning("Could not clear successful staff login identity counter")

    # authenticate() sets user.backend, allowing login() to select the backend.
    login(request, user)
    response = _redirect_after_login(
        request,
        "STAFF_LOGIN_REDIRECT_URL",
        request.POST.get("next") or request.GET.get("next"),
    )
    if _is_json_request(request):
        response = JsonResponse({"ok": True, "redirect_url": response.url})
        response["Cache-Control"] = "no-store"
    return response


@require_http_methods(["GET", "POST"])
def lawyer_login(request):
    """Start a lawyer OTP challenge using the mobile number in the POST body."""
    if request.method == "GET":
        return render(
            request,
            "accounts/login.html",
            {"next": _is_safe_next_url(request, request.GET.get("next")) or ""},
        )

    # This IP budget is shared with resend_otp so callers cannot bypass it by
    # alternating between the initial-request and resend endpoints.
    try:
        decision = check_lawyer_otp_issue(request)
    except RateLimitBackendUnavailable:
        return _rate_limit_backend_error()
    if not decision.allowed:
        return _rate_limited_response(
            request,
            template_name="accounts/login.html",
            retry_after=decision.retry_after,
        )

    try:
        mobile = normalize_mobile(request.POST.get("mobile"))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return render(
            request,
            "accounts/login.html",
            {
                "mobile": request.POST.get("mobile", ""),
                "next": _is_safe_next_url(request, request.POST.get("next")) or "",
            },
            status=400,
        )

    if not mobile:
        messages.error(request, "شماره موبایل را وارد کنید.")
        return render(request, "accounts/login.html", status=400)

    next_url = _is_safe_next_url(
        request,
        request.POST.get("next") or request.GET.get("next"),
    )
    request.session[OTP_MOBILE_SESSION_KEY] = mobile
    if next_url:
        request.session[OTP_NEXT_SESSION_KEY] = next_url
    else:
        request.session.pop(OTP_NEXT_SESSION_KEY, None)

    try:
        issue_login_otp(mobile)
    except OTPUserNotFound:
        # Same outward response as a known account to reduce account enumeration.
        pass
    except OTPRateLimitExceeded:
        # Keep the public response generic; the service enforces the per-mobile limit.
        pass
    except OTPDeliveryError:
        # Do not log the mobile number or OTP. The exception itself contains no code.
        logger.exception("OTP delivery failed")
    except ValidationError:
        messages.error(request, "شماره موبایل معتبر نیست.")
        request.session.pop(OTP_MOBILE_SESSION_KEY, None)
        return render(request, "accounts/login.html", status=400)

    messages.info(
        request,
        "اگر این شماره در سامانه ثبت و فعال باشد، کد تأیید برای آن ارسال می‌شود.",
    )
    response = redirect("accounts:verify_otp")
    response["Cache-Control"] = "no-store"
    return response


@require_http_methods(["GET", "POST"])
def verify_otp(request):
    """Verify the session-bound OTP with both per-code and per-IP limits."""
    mobile = request.session.get(OTP_MOBILE_SESSION_KEY)
    if not mobile:
        messages.error(request, "درخواست ورود معتبر نیست؛ دوباره شماره موبایل را وارد کنید.")
        return redirect("accounts:lawyer_login")

    if request.method == "GET":
        masked_mobile = f"{mobile[:4]}*****{mobile[-2:]}"
        return render(
            request,
            "accounts/verify_otp.html",
            {"masked_mobile": masked_mobile},
        )

    try:
        decision = check_lawyer_otp_verify(request)
    except RateLimitBackendUnavailable:
        return _rate_limit_backend_error()
    if not decision.allowed:
        masked_mobile = f"{mobile[:4]}*****{mobile[-2:]}"
        return _rate_limited_response(
            request,
            template_name="accounts/verify_otp.html",
            context={"masked_mobile": masked_mobile},
            retry_after=decision.retry_after,
        )

    submitted_code = request.POST.get("otp") or request.POST.get("code")
    try:
        user = verify_login_otp(mobile, submitted_code)
    except OTPExpired:
        request.session.pop(OTP_MOBILE_SESSION_KEY, None)
        request.session.pop(OTP_NEXT_SESSION_KEY, None)
        messages.error(request, "کد تأیید منقضی شده است؛ دوباره درخواست کد کنید.")
        return redirect("accounts:lawyer_login")
    except OTPAttemptLimitExceeded:
        request.session.pop(OTP_MOBILE_SESSION_KEY, None)
        request.session.pop(OTP_NEXT_SESSION_KEY, None)
        messages.error(request, "تعداد تلاش‌های مجاز به پایان رسیده است؛ دوباره درخواست کد کنید.")
        return redirect("accounts:lawyer_login")
    except OTPInvalidCode:
        messages.error(request, "کد تأیید صحیح نیست یا اعتبار ندارد.")
        return redirect("accounts:verify_otp")

    next_url = request.session.pop(OTP_NEXT_SESSION_KEY, None)
    request.session.pop(OTP_MOBILE_SESSION_KEY, None)
    _login_verified_lawyer(request, user)

    # Preserve a safe requested destination, but always use the dedicated
    # lawyer dashboard as the default destination after OTP login.  Do not
    # let a stale LAWYER_LOGIN_REDIRECT_URL send lawyers to the inbox.
    safe_next_url = _is_safe_next_url(request, next_url)
    response = redirect(safe_next_url or "accounts:lawyer_portal_home")
    response["Cache-Control"] = "no-store"
    return response


@require_POST
def resend_otp(request):
    """Resend the session-bound OTP under the same IP budget as initial sends."""
    mobile = request.session.get(OTP_MOBILE_SESSION_KEY)
    if not mobile:
        return JsonResponse(
            {"ok": False, "detail": "درخواست ورود معتبر نیست."},
            status=400,
        )

    try:
        decision = check_lawyer_otp_issue(request)
    except RateLimitBackendUnavailable:
        return _rate_limit_backend_error()
    if not decision.allowed:
        return _rate_limited_response(
            request,
            message=RATE_LIMIT_ERROR,
            retry_after=decision.retry_after,
            json_response=True,
        )

    try:
        issue_login_otp(mobile)
    except (OTPUserNotFound, OTPRateLimitExceeded, OTPDeliveryError):
        # Same response for all cases to avoid revealing account existence.
        pass
    except ValidationError:
        request.session.pop(OTP_MOBILE_SESSION_KEY, None)
        return JsonResponse(
            {"ok": False, "detail": "شماره موبایل معتبر نیست."},
            status=400,
        )

    response = JsonResponse(
        {
            "ok": True,
            "detail": "در صورت ثبت و فعال بودن حساب، کد جدید ارسال می‌شود.",
            "retry_after": 120,
        }
    )
    response["Cache-Control"] = "no-store"
    return response


@require_POST
def logout_view(request):
    """Log out and return each account type to its own login page."""
    user = request.user
    is_authenticated = user.is_authenticated

    is_lawyer = (
        is_authenticated
        and user.groups.filter(
            name__in=(LAWYERS_GROUP_NAME, LEGACY_LAWYERS_GROUP_NAME)
        ).exists()
    )
    is_staff_user = (
        is_authenticated
        and (
            user.is_staff
            or user.is_superuser
            or user.groups.filter(name__in=STAFF_GROUP_NAMES).exists()
        )
    )

    destination = (
        "accounts:lawyer_login"
        if is_lawyer and not is_staff_user
        else "accounts:staff_login"
    )

    logout(request)
    return redirect(destination)
