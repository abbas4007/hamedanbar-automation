from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.members.models import ProfilePhotoEditWindow

from .profile_photo_window_forms import ProfilePhotoEditWindowForm


def _require_main_admin(request):
    if not request.user.is_active or not request.user.is_superuser:
        raise PermissionDenied("این بخش فقط برای ابرمدیر قابل استفاده است.")


@login_required(login_url="accounts:staff_login")
@require_http_methods(["GET", "POST"])
def profile_photo_window_list(request):
    _require_main_admin(request)
    form = ProfilePhotoEditWindowForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        window = form.save(commit=False)
        window.created_by = request.user
        window.save()
        messages.success(request, "بازه مجاز ویرایش تصویر با تاریخ شمسی ثبت شد.")
        return redirect("accounts:profile_photo_windows")

    now = timezone.now()
    windows = ProfilePhotoEditWindow.objects.select_related("created_by").all()
    return render(request, "accounts/staff_profile_photo_windows.html", {
        "form": form,
        "windows": windows,
        "now": now,
        "page_title": "مدیریت بازه ویرایش عکس وکلا",
    })


@login_required(login_url="accounts:staff_login")
@require_http_methods(["GET", "POST"])
def profile_photo_window_edit(request, pk):
    _require_main_admin(request)
    window = get_object_or_404(ProfilePhotoEditWindow, pk=pk)
    form = ProfilePhotoEditWindowForm(request.POST or None, instance=window)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "بازه ویرایش عکس با موفقیت به‌روزرسانی شد.")
        return redirect("accounts:profile_photo_windows")
    return render(request, "accounts/staff_profile_photo_window_form.html", {
        "form": form,
        "window": window,
        "page_title": "ویرایش بازه ویرایش عکس وکلا",
        "submit_label": "ذخیره تغییرات",
    })


@login_required(login_url="accounts:staff_login")
@require_POST
def profile_photo_window_delete(request, pk):
    _require_main_admin(request)
    window = get_object_or_404(ProfilePhotoEditWindow, pk=pk)
    window.delete()
    messages.success(request, "بازه انتخاب‌شده حذف شد.")
    return redirect("accounts:profile_photo_windows")
