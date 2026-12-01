from django.core.exceptions import PermissionDenied

from apps.members.models import MemberProfile


def ensure_active_membership_for_submission(member_profile: MemberProfile) -> None:
    """Allow online request submission only for active lawyers."""
    if member_profile.member_type != MemberProfile.MemberType.LAWYER:
        raise PermissionDenied(
            "ثبت درخواست آنلاین در فاز فعلی فقط برای وکلا فعال است."
        )

    if member_profile.membership_status != MemberProfile.MembershipStatus.ACTIVE:
        raise PermissionDenied(
            "ثبت درخواست جدید فقط برای اعضای دارای وضعیت عضویت فعال امکان‌پذیر است."
        )