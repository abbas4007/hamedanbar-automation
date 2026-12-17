"""Safe creation of professional association membership for imported members."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction

from .appointment_models import MemberAssociationMembership
from .models import Association


def _normalize_label(value: str | None) -> str:
    value = (value or "").strip().replace("ي", "ی").replace("ك", "ک")
    return " ".join(value.split())


def transfer_destination_matches(destination: str | None, association: Association) -> bool:
    """Mirror the conservative matching rule used by migration 0007."""
    destination = _normalize_label(destination)
    association_name = _normalize_label(association.name)
    association_code = _normalize_label(association.code)

    if not destination:
        return True
    if (
        destination == association_name
        or destination == association_code
        or destination in association_name
        or association_name in destination
    ):
        return True

    generic_words = {"کانون", "وکلای", "دادگستری", "استان"}
    destination_words = set(destination.split()) - generic_words
    association_words = set(association_name.split()) - generic_words
    return destination_words == association_words


def resolve_import_association(*, association_code: str | None = None) -> Association:
    """Resolve one active association without guessing in multi-association data."""
    associations = Association.objects.filter(is_active=True).order_by("pk")

    if association_code:
        association = associations.filter(code=association_code.strip()).first()
        if association is None:
            raise ValidationError(
                "کانون فعال با کد واردشده پیدا نشد؛ کد کانون را بررسی کنید."
            )
        return association

    count = associations.count()
    if count == 0:
        raise ValidationError(
            "هیچ کانون فعالی برای اتصال پرونده‌های واردشده وجود ندارد."
        )
    if count != 1:
        raise ValidationError(
            "بیش از یک کانون فعال وجود دارد؛ برای جلوگیری از انتساب اشتباه، "
            "گزینه --association-code را مشخص کنید."
        )
    return associations.get()


@transaction.atomic
def ensure_member_association_membership(
    member_profile,
    *,
    association_id: int,
) -> tuple[MemberAssociationMembership, bool]:
    """Create the current bar-membership link once, without rewriting history.

    The caller must pass the association selected during import preflight.
    A current link to another association is treated as a conflict, never
    silently ended or reassigned.
    """
    if member_profile.member_type not in {"lawyer", "trainee"}:
        raise ValidationError(
            "فقط پرونده وکیل یا کارآموز می‌تواند به عضویت حرفه‌ای کانون متصل شود."
        )

    association = Association.objects.select_for_update().filter(
        pk=association_id,
        is_active=True,
    ).first()
    if association is None:
        raise ValidationError(
            "کانون انتخاب‌شده دیگر فعال نیست؛ پیش‌نمایش واردسازی را دوباره اجرا کنید."
        )

    current_membership = (
        MemberAssociationMembership.objects.select_for_update()
        .filter(member_profile=member_profile, ended_at__isnull=True)
        .first()
    )
    if current_membership:
        if current_membership.association_id != association.pk:
            raise ValidationError(
                "پرونده عضو در حال حاضر به کانون دیگری متصل است؛ "
                "برای حفظ سابقه، انتساب خودکار تغییر داده نشد."
            )
        return current_membership, False

    latest_transfer = (
        member_profile.transfers.exclude(destination_bar__isnull=True)
        .exclude(destination_bar="")
        .order_by("-transfer_date", "-pk")
        .first()
    )
    if latest_transfer and not transfer_destination_matches(
        latest_transfer.destination_bar,
        association,
    ):
        raise ValidationError(
            "مقصد آخرین انتقال پرونده با کانون انتخاب‌شده تطبیق ندارد؛ "
            "برای جلوگیری از انتساب اشتباه، ثبت متوقف شد."
        )

    started_at = (
        latest_transfer.transfer_date if latest_transfer else None
    ) or member_profile.membership_date

    membership = MemberAssociationMembership(
        member_profile=member_profile,
        association=association,
        started_at=started_at,
        ended_at=None,
    )
    membership.full_clean()
    membership.save()
    return membership, True
