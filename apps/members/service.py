from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import transaction

from apps.accounts.managers import (
    MEMBERS_GROUP_NAME,
    LEGACY_LAWYERS_GROUP_NAME,
    EMPLOYEES_GROUP_NAME,
    MANAGERS_GROUP_NAME,
)

from .models import MemberProfile


@transaction.atomic
def create_member_profile(
    *,
    user,
    member_type,
    national_code=None,
    license_number=None,
    membership_date=None,
    membership_status=MemberProfile.MembershipStatus.ACTIVE,
    notes="",
):
    """
    Create a member profile for an existing user.

    User creation and OTP authentication remain in accounts.
    Member profile creation and member-group assignment happen here.
    """

    if user.pk is None:
        raise ValidationError(
            "ابتدا باید حساب کاربری ایجاد شود."
        )

    if user.is_staff or user.is_superuser:
        raise ValidationError(
            "حساب کارکنان و مدیران نمی‌تواند پرونده عضو داشته باشد."
        )

    staff_exists = user.groups.filter(
        name__in=(
            EMPLOYEES_GROUP_NAME,
            MANAGERS_GROUP_NAME,
        )
    ).exists()

    if staff_exists:
        raise ValidationError(
            "کاربران کارکنان و مدیران عضو گروه Members نمی‌شوند."
        )

    if MemberProfile.objects.filter(user=user).exists():
        raise ValidationError(
            "برای این کاربر قبلاً پرونده عضویت ایجاد شده است."
        )

    profile = MemberProfile(
        user=user,
        member_type=member_type,
        national_code=national_code,
        license_number=license_number,
        membership_date=membership_date,
        membership_status=membership_status,
        notes=notes,
    )

    profile.full_clean()
    profile.save()

    member_group, _ = Group.objects.get_or_create(
        name=MEMBERS_GROUP_NAME
    )

    user.groups.add(member_group)

    # سازگاری با حساب‌های قدیمی
    legacy_group = Group.objects.filter(
        name=LEGACY_LAWYERS_GROUP_NAME
    ).first()

    if legacy_group:
        user.groups.remove(legacy_group)

    return profile