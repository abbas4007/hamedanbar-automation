from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .leadership_models import AssociationLeadershipAssignment
from .models import Association, StaffMembership


@transaction.atomic
def assign_association_leadership_role(
    *, association_id, membership_id, role, started_at=None
):
    """Assign the employee internal manager only.

    The association row is locked first so concurrent assignments through
    this service cannot appoint two people to the same active position.
    """
    association = Association.objects.select_for_update().get(pk=association_id)
    membership = (
        StaffMembership.objects.select_for_update()
        .select_related("user", "association")
        .get(pk=membership_id)
    )

    if not association.is_active:
        raise ValidationError("امکان انتصاب سمت مدیریتی در کانون غیرفعال وجود ندارد.")
    if membership.association_id != association.pk:
        raise ValidationError("کارمند به کانون انتخاب‌شده تعلق ندارد.")
    if membership.status != StaffMembership.Status.ACTIVE or membership.ended_at is not None:
        raise ValidationError("انتصاب فقط برای کارمند دارای همکاری فعال مجاز است.")
    if not membership.user.is_active:
        raise ValidationError("حساب کاربری کارمند غیرفعال است.")
    # HMB_ASSOCIATION_LEADERSHIP_SEPARATION_V1: this service creates employee internal-manager roles only.
    if role != AssociationLeadershipAssignment.Role.INTERNAL_MANAGER:
        raise ValidationError("در این بخش فقط مسئولیت مدیر داخلی برای کارمند ثبت می‌شود؛ رئیس کانون از مسیر انتصاب تشکیلاتی وکیل ثبت می‌شود.")

    start_date = started_at or timezone.localdate()
    if start_date > timezone.localdate():
        raise ValidationError("تاریخ شروع مسئولیت نمی‌تواند در آینده باشد.")
    if start_date < membership.joined_at:
        raise ValidationError("تاریخ شروع مسئولیت نمی‌تواند قبل از شروع همکاری باشد.")

    active_for_role = AssociationLeadershipAssignment.objects.select_for_update().filter(
        association=association,
        role=role,
        ended_at__isnull=True,
    ).first()
    if active_for_role:
        if active_for_role.membership_id == membership.pk:
            return active_for_role
        raise ValidationError("برای این سمت در کانون، هم‌اکنون فرد دیگری منصوب است.")

    active_for_member = AssociationLeadershipAssignment.objects.select_for_update().filter(
        membership=membership,
        ended_at__isnull=True,
    ).first()
    if active_for_member:
        raise ValidationError("این کارمند هم‌اکنون یک سمت مدیریتی فعال در کانون دارد.")

    assignment = AssociationLeadershipAssignment(
        association=association,
        membership=membership,
        role=role,
        started_at=start_date,
    )
    assignment.full_clean()
    assignment.save()
    return assignment


@transaction.atomic
def end_association_leadership_role(*, assignment_id, ended_at=None):
    """Close a leadership appointment while preserving its history."""
    reference = AssociationLeadershipAssignment.objects.only("association_id").get(
        pk=assignment_id
    )
    Association.objects.select_for_update().get(pk=reference.association_id)
    assignment = AssociationLeadershipAssignment.objects.select_for_update().get(
        pk=assignment_id
    )

    if assignment.ended_at is not None:
        if ended_at is None or ended_at == assignment.ended_at:
            return assignment
        raise ValidationError("تاریخ پایان این انتصاب قبلاً ثبت شده و از این مسیر قابل تغییر نیست.")

    end_date = ended_at or timezone.localdate()
    if end_date < assignment.started_at:
        raise ValidationError("تاریخ پایان مسئولیت نمی‌تواند قبل از شروع آن باشد.")
    if end_date > timezone.localdate():
        raise ValidationError("تاریخ پایان مسئولیت نمی‌تواند در آینده باشد.")
    if assignment.membership.ended_at and end_date > assignment.membership.ended_at:
        raise ValidationError("تاریخ پایان مسئولیت نمی‌تواند بعد از پایان همکاری باشد.")

    assignment.ended_at = end_date
    assignment.full_clean()
    assignment.save(update_fields=("ended_at",))
    return assignment
