from uuid import uuid4

from django.contrib.auth.models import Group
from django.contrib.auth.models import UserManager as DjangoUserManager

from .utils import normalize_mobile


MEMBERS_GROUP_NAME = "Members"

# فقط برای سازگاری با حساب‌های قدیمی
LEGACY_LAWYERS_GROUP_NAME = "Lawyers"

# نام قدیمی ثابت برای جلوگیری از شکستن کدهای قبلی
LAWYERS_GROUP_NAME = MEMBERS_GROUP_NAME

EMPLOYEES_GROUP_NAME = "Employees"
MANAGERS_GROUP_NAME = "Managers"


class CustomUserManager(DjangoUserManager):
    """Manager for shared staff/admin users and OTP-only lawyer accounts."""

    use_in_migrations = True

    @staticmethod
    def _normalize_mobile_field(extra_fields):
        extra_fields["mobile"] = normalize_mobile(
            extra_fields.get("mobile")
        )
        return extra_fields

    def create_user(self, username, email=None, password=None, **extra_fields):
        extra_fields = self._normalize_mobile_field(extra_fields)

        return super().create_user(
            username=username,
            email=email,
            password=password,
            **extra_fields,
        )

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields = self._normalize_mobile_field(extra_fields)

        return super().create_superuser(
            username=username,
            email=email,
            password=password,
            **extra_fields,
        )

    def create_lawyer(self, mobile, **extra_fields):
        """Create an OTP-only lawyer account in the canonical Members group."""

        normalized_mobile = normalize_mobile(mobile)

        if not normalized_mobile:
            raise ValueError(
                "شماره موبایل برای ایجاد حساب وکیل الزامی است."
            )

        username = (
            extra_fields.pop("username", None)
            or f"lawyer_{uuid4().hex}"
        )

        email = extra_fields.pop("email", None)

        # حساب وکیل نباید دسترسی مدیریتی Django داشته باشد.
        extra_fields["mobile"] = normalized_mobile
        extra_fields["is_staff"] = False
        extra_fields["is_superuser"] = False
        extra_fields.setdefault("is_active", True)

        lawyer = self.create_user(
            username=username,
            email=email,
            password=None,
            **extra_fields,
        )

        members_group, _ = Group.objects.get_or_create(
            name=MEMBERS_GROUP_NAME
        )

        lawyer.groups.add(members_group)

        return lawyer