"""Branded, safe error pages for the staff and lawyer portals."""
from __future__ import annotations

from django.conf import settings
from django.shortcuts import render


_ERROR_CONTENT = {
    403: {
        "title": "دسترسی به این بخش مجاز نیست",
        "message": "حساب کاربری شما مجوز لازم برای مشاهده این صفحه را ندارد.",
        "hint": "برای حفظ محرمانگی اطلاعات، دسترسی فقط برای کاربران مجاز امکان‌پذیر است.",
        "eyebrow": "دسترسی محدود شده است",
    },
    404: {
        "title": "صفحه موردنظر پیدا نشد",
        "message": "نشانی واردشده معتبر نیست یا این صفحه جابه‌جا شده است.",
        "hint": "نشانی را بررسی کنید یا از مسیر اصلی پنل وارد بخش موردنظر شوید.",
        "eyebrow": "نشانی ناموجود است",
    },
    500: {
        "title": "در انجام درخواست مشکلی پیش آمد",
        "message": "سامانه در پردازش درخواست با یک خطای داخلی روبه‌رو شد.",
        "hint": "اطلاعات شما محفوظ است؛ لطفاً چند لحظه بعد دوباره تلاش کنید.",
        "eyebrow": "اختلال موقت سامانه",
    },
}


def _error_context(request, status_code: int) -> dict:
    """Build a safe context without querying the database during error handling."""
    path = (getattr(request, "path_info", "") or "").lower()

    if path.startswith(("/secretariat/", "/accounts/staff/")):
        portal_type = "staff"
        portal_name = "پنل دبیرخانه"
        home_url = "/secretariat/"
        home_label = "بازگشت به میز کار"
    elif path.startswith("/accounts/"):
        portal_type = "lawyer"
        portal_name = "کارتابل الکترونیکی وکلا"
        home_url = getattr(settings, "LAWYER_LOGIN_REDIRECT_URL", "/accounts/dashboard/")
        home_label = "بازگشت به کارتابل من"
    else:
        portal_type = "general"
        portal_name = "سامانه ابلاغ کانون"
        home_url = getattr(settings, "LOGIN_URL", "/accounts/staff/login/")
        home_label = "بازگشت به صفحه ورود"

    details = _ERROR_CONTENT[status_code]
    return {
        "error_code": status_code,
        "portal_type": portal_type,
        "portal_name": portal_name,
        "home_url": home_url,
        "home_label": home_label,
        **details,
    }


def permission_denied(request, exception=None):
    return render(request, "errors/error_page.html", _error_context(request, 403), status=403)


def page_not_found(request, exception=None):
    return render(request, "errors/error_page.html", _error_context(request, 404), status=404)


def server_error(request):
    # Do not expose exception details, stack traces, or database state to visitors.
    return render(request, "errors/error_page.html", _error_context(request, 500), status=500)
