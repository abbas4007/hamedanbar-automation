from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.accounts.utils import normalize_mobile, validate_mobile
from apps.members.models import MemberProfile

from .models import Association, OrganizationalUnit, StaffMembership, UnitAssignment
from .services import (
    appoint_unit_manager,
    assign_staff_to_unit,
    create_staff_membership,
)
from .staff_unit_policy import staff_assignable_unit_queryset

# HMB_STAFF_UNIT_SCOPE_V1

User = get_user_model()


class EmployeeManagementForm(forms.Form):
    """One-screen workflow for creating staff and assigning them to units."""

    OPERATION_CHOICES = (
        ("new_account", "ساخت حساب جدید و ثبت کارمند"),
        ("existing_account", "استفاده از حساب موجود و ثبت کارمند در کانون"),
        ("existing_membership", "افزودن واحد به کارمند فعلی کانون"),
    )

    operation = forms.ChoiceField(
        label="نوع عملیات",
        choices=OPERATION_CHOICES,
        initial="new_account",
        widget=forms.Select(attrs={"class": "vSelect"}),
    )
    association = forms.ModelChoiceField(
        label="کانون",
        queryset=Association.objects.filter(is_active=True).order_by("name"),
    )

    existing_user = forms.ModelChoiceField(
        label="حساب کاربری موجود",
        queryset=User.objects.none(),
        required=False,
        help_text="فقط حساب فعالِ گروه کارکنان/مدیران که هنوز در این کانون پرونده کارمندی ندارد.",
    )
    existing_membership = forms.ModelChoiceField(
        label="کارمند فعلی",
        queryset=StaffMembership.objects.none(),
        required=False,
    )

    username = forms.CharField(label="نام کاربری", max_length=150, required=False)
    first_name = forms.CharField(label="نام", max_length=150, required=False)
    last_name = forms.CharField(label="نام خانوادگی", max_length=150, required=False)
    mobile = forms.CharField(label="شماره موبایل", max_length=20, required=False)
    password = forms.CharField(
        label="رمز عبور اولیه",
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="رمز عبور را به‌صورت امن در اختیار کارمند قرار دهید.",
    )

    employee_number = forms.CharField(
        label="شماره پرسنلی",
        max_length=50,
        required=False,
    )
    joined_at = forms.DateField(
        label="تاریخ شروع همکاری",
        required=False,
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    primary_unit = forms.ModelChoiceField(
        label="واحد اصلی",
        queryset=OrganizationalUnit.objects.none(),
        required=False,
    )
    title = forms.CharField(
        label="عنوان شغلی/سمت در واحد",
        max_length=150,
        required=False,
        help_text="مثلاً کارشناس دبیرخانه یا مسئول واحد.",
    )
    primary_role = forms.ChoiceField(
        label="نقش در واحد اصلی",
        choices=UnitAssignment.Role.choices,
        required=False,
        initial=UnitAssignment.Role.STAFF,
    )
    additional_units = forms.ModelMultipleChoiceField(
        label="واحدهای اضافی",
        queryset=OrganizationalUnit.objects.none(),
        required=False,
        help_text="این واحدها به‌صورت انتساب غیر اصلی ثبت می‌شوند.",
    )
    manager_units = forms.ModelMultipleChoiceField(
        label="واحدهایی که در آن‌ها مسئول باشد",
        queryset=OrganizationalUnit.objects.none(),
        required=False,
        help_text="این گزینه فقط برای واحدهای انتخاب‌شده در بخش واحدهای اضافی اعمال می‌شود. مسئول فعلی بدون تأیید جایگزین نمی‌شود.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        association_id = None
        if self.is_bound:
            association_id = self.data.get(self.add_prefix("association"))
        if not association_id:
            initial_association = self.initial.get("association")
            association_id = getattr(initial_association, "pk", initial_association)
        if not association_id:
            default_association = Association.objects.filter(
                code="ham", is_active=True
            ).only("pk").first()
            association_id = default_association.pk if default_association else None
            if default_association:
                self.initial["association"] = default_association.pk

        active_units = OrganizationalUnit.objects.filter(
            is_active=True,
            is_routable=True,
            association__is_active=True,
        ).select_related("association").order_by("name")
        if association_id:
            active_units = active_units.filter(association_id=association_id)
        else:
            active_units = active_units.none()

        staff_units = staff_assignable_unit_queryset(active_units, association_id=association_id)
        self.fields["primary_unit"].queryset = staff_units
        self.fields["additional_units"].queryset = staff_units
        self.fields["manager_units"].queryset = staff_units
        help_text = "واحدهای اداری و اجرایی قابل انتخاب هستند؛ هیئت‌مدیره و کمیسیون‌ها و زیرواحدهای آن‌ها برای انتساب کارکنان نیستند."
        for field_name in ("primary_unit", "additional_units", "manager_units"):
            self.fields[field_name].help_text = help_text

        if association_id:
            self.fields["existing_membership"].queryset = (
                StaffMembership.objects.filter(
                    association_id=association_id,
                    status=StaffMembership.Status.ACTIVE,
                    ended_at__isnull=True,
                    user__is_active=True,
                    association__is_active=True,
                )
                .select_related("user", "association")
                .order_by("user__last_name", "user__first_name", "user__username")
            )
            eligible_users = (
                User.objects.filter(
                    is_active=True,
                    groups__name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME),
                )
                .exclude(pk__in=MemberProfile.objects.values("user_id"))
                .exclude(staff_memberships__association_id=association_id)
                .distinct()
                .order_by("last_name", "first_name", "username")
            )
            self.fields["existing_user"].queryset = eligible_users
        else:
            self.fields["existing_membership"].queryset = StaffMembership.objects.none()
            self.fields["existing_user"].queryset = User.objects.none()

        if not self.is_bound:
            self.fields["joined_at"].initial = timezone.localdate()

    def clean(self):
        cleaned = super().clean()
        operation = cleaned.get("operation")
        association = cleaned.get("association")
        if not operation or association is None:
            return cleaned

        if operation == "new_account":
            username = (cleaned.get("username") or "").strip()
            password = cleaned.get("password") or ""
            if not username:
                self.add_error("username", "نام کاربری الزامی است.")
            elif User.objects.filter(username__iexact=username).exists():
                self.add_error("username", "این نام کاربری قبلاً ثبت شده است.")
            if not (cleaned.get("first_name") or "").strip():
                self.add_error("first_name", "نام الزامی است.")
            if not (cleaned.get("last_name") or "").strip():
                self.add_error("last_name", "نام خانوادگی الزامی است.")
            if len(password) < 10:
                self.add_error("password", "رمز عبور باید حداقل ۱۰ نویسه داشته باشد.")
            mobile = cleaned.get("mobile") or ""
            if mobile:
                try:
                    normalized_mobile = normalize_mobile(mobile)
                    validate_mobile(normalized_mobile)
                except ValidationError as exc:
                    self.add_error("mobile", exc)
                else:
                    cleaned["mobile"] = normalized_mobile
                    if User.objects.filter(mobile=normalized_mobile).exists():
                        self.add_error("mobile", "این شماره موبایل قبلاً ثبت شده است.")

        elif operation == "existing_account":
            user = cleaned.get("existing_user")
            if user is None:
                self.add_error("existing_user", "یک حساب کاربری موجود انتخاب کنید.")
            elif StaffMembership.objects.filter(
                association=association, user=user
            ).exists():
                self.add_error(
                    "existing_user",
                    "این حساب قبلاً برای این کانون سابقه عضویت کارمندی دارد؛ از بخش کارمند فعلی استفاده کنید.",
                )

        elif operation == "existing_membership":
            membership = cleaned.get("existing_membership")
            if membership is None:
                self.add_error("existing_membership", "کارمند فعلی را انتخاب کنید.")
            elif membership.association_id != association.pk:
                self.add_error("existing_membership", "کارمند متعلق به کانون انتخابی نیست.")
            if not cleaned.get("additional_units"):
                self.add_error("additional_units", "حداقل یک واحد برای انتساب انتخاب کنید.")

        else:
            self.add_error("operation", "نوع عملیات معتبر نیست.")

        if operation in ("new_account", "existing_account"):
            if cleaned.get("primary_unit") is None:
                self.add_error("primary_unit", "واحد اصلی را انتخاب کنید.")
            if cleaned.get("joined_at") is None:
                self.add_error("joined_at", "تاریخ شروع همکاری الزامی است.")
            if cleaned.get("primary_role") not in (
                UnitAssignment.Role.STAFF,
                UnitAssignment.Role.UNIT_MANAGER,
            ):
                self.add_error("primary_role", "نقش واحد اصلی معتبر نیست.")

        primary_unit = cleaned.get("primary_unit")
        additional_units = list(cleaned.get("additional_units") or [])
        if primary_unit and any(unit.pk == primary_unit.pk for unit in additional_units):
            self.add_error("additional_units", "واحد اصلی را دوباره در فهرست واحدهای اضافی انتخاب نکنید.")

        selected_additional_ids = {unit.pk for unit in additional_units}
        manager_units = list(cleaned.get("manager_units") or [])
        if any(unit.pk not in selected_additional_ids for unit in manager_units):
            self.add_error("manager_units", "مسئولیت فقط برای واحدهای انتخاب‌شده در فهرست واحدهای اضافی قابل تعیین است.")

        return cleaned


class EmployeeManagementAdminMixin:
    """Adds a permission-checked employee onboarding screen to StaffMembershipAdmin."""

    change_list_template = "admin/organizations/staffmembership/change_list.html"
    employee_manage_template = "admin/organizations/staffmembership/quick_manage.html"

    def _can_use_employee_manager(self, request):
        if request.user.is_superuser:
            return True
        return request.user.has_perms((
            "organizations.add_staffmembership",
            "organizations.add_unitassignment",
        ))

    def get_urls(self):
        custom_urls = [
            path(
                "quick-manage/",
                self.admin_site.admin_view(self.quick_manage_view),
                name="organizations_staffmembership_quick_manage",
            ),
        ]
        return custom_urls + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context["can_use_employee_manager"] = self._can_use_employee_manager(request)
        extra_context["employee_manager_url"] = reverse(
            "admin:organizations_staffmembership_quick_manage"
        )
        return super().changelist_view(request, extra_context=extra_context)

    def _apply_employee_management(self, request, form):
        data = form.cleaned_data
        operation = data["operation"]
        association = data["association"]
        title = (data.get("title") or "").strip()
        today = timezone.localdate()

        with transaction.atomic():
            association = Association.objects.select_for_update().get(pk=association.pk)
            if not association.is_active:
                raise ValidationError("کانون انتخاب‌شده غیرفعال است.")

            if operation == "existing_membership":
                membership = (
                    StaffMembership.objects.select_for_update()
                    .select_related("user", "association")
                    .get(pk=data["existing_membership"].pk)
                )
                if (
                    membership.association_id != association.pk
                    or membership.status != StaffMembership.Status.ACTIVE
                    or membership.ended_at is not None
                    or not membership.user.is_active
                ):
                    raise ValidationError("همکاری انتخاب‌شده فعال یا متعلق به این کانون نیست.")
            else:
                if operation == "new_account":
                    username = data["username"].strip()
                    mobile = data.get("mobile") or None
                    user = User(
                        username=username,
                        first_name=data["first_name"].strip(),
                        last_name=data["last_name"].strip(),
                        mobile=mobile,
                        is_active=True,
                        is_staff=False,
                        is_superuser=False,
                    )
                    user.full_clean(exclude=("password",))
                    validate_password(data["password"], user=user)
                    user.set_password(data["password"])
                    user.save()
                    employees_group, _ = Group.objects.get_or_create(
                        name=EMPLOYEES_GROUP_NAME
                    )
                    user.groups.add(employees_group)
                else:
                    user = data["existing_user"]
                    if not user.is_active:
                        raise ValidationError("حساب کاربری انتخاب‌شده غیرفعال است.")
                    if MemberProfile.objects.filter(user_id=user.pk).exists():
                        raise ValidationError("حساب دارای پرونده وکالت یا کارآموزی است و نمی‌تواند کارمند شود.")
                    if not user.groups.filter(
                        name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
                    ).exists():
                        raise ValidationError("حساب باید عضو گروه کارکنان یا مدیران باشد.")
                    if StaffMembership.objects.filter(
                        association=association, user=user
                    ).exists():
                        raise ValidationError("برای این حساب در این کانون سابقه عضویت کارمندی وجود دارد.")

                membership = create_staff_membership(
                    user_id=user.pk,
                    association_id=association.pk,
                    employee_number=data.get("employee_number") or "",
                    joined_at=data["joined_at"],
                )

            if operation in ("new_account", "existing_account"):
                primary_unit = data["primary_unit"]
                primary_role = data["primary_role"]
                self._create_assignment_safely(
                    membership=membership,
                    unit=primary_unit,
                    role=primary_role,
                    title=title,
                    is_primary=True,
                    started_at=data["joined_at"],
                )

            manager_unit_ids = {unit.pk for unit in data.get("manager_units", [])}
            assignment_date = (
                data["joined_at"]
                if operation in ("new_account", "existing_account")
                else today
            )
            for unit in data.get("additional_units", []):
                role = (
                    UnitAssignment.Role.UNIT_MANAGER
                    if unit.pk in manager_unit_ids
                    else UnitAssignment.Role.STAFF
                )
                self._create_assignment_safely(
                    membership=membership,
                    unit=unit,
                    role=role,
                    title=title,
                    is_primary=False,
                    started_at=assignment_date,
                )

        return membership

    @staticmethod
    def _create_assignment_safely(*, membership, unit, role, title, is_primary, started_at):
        if role == UnitAssignment.Role.UNIT_MANAGER:
            # Lock the target unit before checking its manager slot. This serializes
            # competing manager appointments even when no manager row exists yet.
            unit = OrganizationalUnit.objects.select_for_update().get(pk=unit.pk)
            current_manager = (
                UnitAssignment.objects.select_for_update()
                .filter(
                    unit=unit,
                    is_active=True,
                    ended_at__isnull=True,
                    role=UnitAssignment.Role.UNIT_MANAGER,
                )
                .exclude(membership=membership)
                .select_related("membership__user")
                .first()
            )
            if current_manager:
                raise ValidationError(
                    f"واحد «{unit.name}» اکنون مسئول فعال دارد ({current_manager.membership.user}). "
                    "برای جلوگیری از جابه‌جایی ناخواسته، ابتدا مسئول فعلی را از مسیر مدیریت انتصاب‌ها تغییر دهید."
                )
            return appoint_unit_manager(
                membership_id=membership.pk,
                unit_id=unit.pk,
                title=title or "مسئول واحد",
                effective_date=started_at,
            )

        return assign_staff_to_unit(
            membership_id=membership.pk,
            unit_id=unit.pk,
            title=title or "کارمند واحد",
            role=UnitAssignment.Role.STAFF,
            is_primary=is_primary,
            started_at=started_at,
        )

    def quick_manage_view(self, request):
        if not self._can_use_employee_manager(request):
            raise PermissionDenied("برای ثبت و انتساب کارمند، مجوزهای ایجاد عضویت و انتساب سازمانی لازم است.")

        if request.method == "POST":
            form = EmployeeManagementForm(request.POST)
            if form.is_valid():
                operation = form.cleaned_data["operation"]
                if operation == "new_account" and not (
                    request.user.is_superuser or request.user.has_perm("accounts.add_user")
                ):
                    form.add_error(None, "برای ساخت حساب جدید، مجوز افزودن کاربر در بخش Accounts لازم است.")
                else:
                    try:
                        membership = self._apply_employee_management(request, form)
                    except ValidationError as exc:
                        form.add_error(None, " ".join(exc.messages))
                    except IntegrityError:
                        form.add_error(None, "ثبت اطلاعات به دلیل تداخل یا محدودیت داده‌ای انجام نشد؛ اطلاعات فعلی تغییری نکرده است.")
                    else:
                        user_label = membership.user.get_full_name() or membership.user.username
                        self.message_user(
                            request,
                            f"اطلاعات «{user_label}» و انتساب‌های انتخاب‌شده با موفقیت ثبت شد.",
                            level=messages.SUCCESS,
                        )
                        return redirect(
                            reverse(
                                "admin:organizations_staffmembership_change",
                                args=(membership.pk,),
                            )
                        )
        else:
            form = EmployeeManagementForm()

        context = {
            **self.admin_site.each_context(request),
            "title": "ثبت و مدیریت کارمند",
            "opts": self.model._meta,
            "form": form,
            "has_view_permission": self.has_view_permission(request),
            "back_url": reverse("admin:organizations_staffmembership_changelist"),
        }
        return render(request, self.employee_manage_template, context)
