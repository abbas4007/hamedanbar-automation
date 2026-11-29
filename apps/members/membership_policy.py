from django.core.exceptions import PermissionDenied

from apps.members.models import MemberProfile


def ensure_active_membership_for_submission(member_profile: MemberProfile) -> None:
    """Allow new online requests only for currently active members."""
    if member_profile.membership_status != MemberProfile.MembershipStatus.ACTIVE:
        raise PermissionDenied(
            "ثبت درخواست جدید فقط برای اعضای دارای وضعیت عضویت فعال امکان‌پذیر است."
        )
