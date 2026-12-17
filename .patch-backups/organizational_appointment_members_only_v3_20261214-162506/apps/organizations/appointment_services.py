from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from .appointment_permissions import require_appointment_permission
from .appointment_models import (
    MemberAssociationMembership,
    OrganizationalAppointment,
    OrganizationalPosition,
)
from .models import Association, OrganizationalUnit, StaffMembership


@transaction.atomic
def assign_appointment(
    *,
    actor,
    association_id,
    position_id,
    member_association_membership_id=None,
    staff_membership_id=None,
    unit_id=None,
    started_at=None,
    notes="",
):
    """
    Assign a professional member or employee to an organizational position.

    Capacity is enforced by locking the position row inside the transaction.
    Exactly one source membership must be provided.
    """
    require_appointment_permission(
        actor,
        "assign_organizational_appointments",
    )
    has_member_source = member_association_membership_id is not None
    has_staff_source = staff_membership_id is not None

    if has_member_source == has_staff_source:
        raise ValidationError(
            "برای انتصاب باید دقیقاً یک عضویت حرفه‌ای یا کارمندی انتخاب شود."
        )

    # Lock order: association -> position -> unit -> source membership.
    association = Association.objects.select_for_update().get(
        pk=association_id
    )

    if not association.is_active:
        raise ValidationError("امکان انتصاب در کانون غیرفعال وجود ندارد.")

    position = OrganizationalPosition.objects.select_for_update().get(
        pk=position_id
    )

    if position.association_id != association.pk:
        raise ValidationError("سمت انتخاب‌شده متعلق به این کانون نیست.")

    if not position.is_active:
        raise ValidationError("سمت انتخاب‌شده غیرفعال است.")

    # Validate unit according to position scope.
    unit = None

    if position.scope == OrganizationalPosition.Scope.ASSOCIATION:
        if unit_id is not None:
            raise ValidationError(
                "برای سمت در سطح کانون، نباید واحد سازمانی انتخاب شود."
            )

    elif position.scope == OrganizationalPosition.Scope.UNIT:
        if unit_id is None:
            raise ValidationError(
                "برای این سمت انتخاب واحد سازمانی الزامی است."
            )

        unit = OrganizationalUnit.objects.select_for_update(of=("self",)).select_related(
            "parent"
        ).get(pk=unit_id)

        if unit.association_id != association.pk:
            raise ValidationError("واحد انتخاب‌شده متعلق به این کانون نیست.")

        current_unit = unit

        while current_unit is not None:
            if not current_unit.is_active:
                raise ValidationError(
                    "واحد انتخاب‌شده یا یکی از واحدهای بالادستی غیرفعال است."
                )

            if current_unit.association_id != association.pk:
                raise ValidationError(
                    "ساختار واحدهای انتخاب‌شده متعلق به این کانون نیست."
                )

            current_unit = current_unit.parent

    else:
        raise ValidationError("محدوده تعریف‌شده برای سمت معتبر نیست.")

    member_membership = None
    staff_membership = None

    if has_member_source:
        member_membership = (
            MemberAssociationMembership.objects
            .select_for_update(of=("self",))
            .select_related(
                "association",
                "member_profile__user",
            )
            .get(pk=member_association_membership_id)
        )

        if member_membership.association_id != association.pk:
            raise ValidationError(
                "عضویت حرفه‌ای انتخاب‌شده متعلق به این کانون نیست."
            )

        if not member_membership.is_eligible_for_appointment:
            raise ValidationError(
                "عضویت حرفه‌ای این شخص برای انتصاب معتبر و فعال نیست."
            )

    else:
        staff_membership = (
            StaffMembership.objects
            .select_for_update(of=("self",))
            .select_related("association", "user")
            .get(pk=staff_membership_id)
        )

        if staff_membership.association_id != association.pk:
            raise ValidationError(
                "عضویت کارمندی انتخاب‌شده متعلق به این کانون نیست."
            )

        if (
            staff_membership.status != StaffMembership.Status.ACTIVE
            or staff_membership.ended_at is not None
            or not staff_membership.user.is_active
        ):
            raise ValidationError("همکاری این کارمند فعال نیست.")

    # All appointments occupying this position's slot.
    active_slot = OrganizationalAppointment.objects.filter(
        association=association,
        position=position,
        ended_at__isnull=True,
        started_at__lte=timezone.localdate(),
    )

    if unit is None:
        active_slot = active_slot.filter(unit__isnull=True)
    else:
        active_slot = active_slot.filter(unit=unit)

    # Prevent assigning the same source to the same position twice.
    if member_membership is not None:
        duplicate_exists = active_slot.filter(
            member_association_membership=member_membership
        ).exists()
    else:
        duplicate_exists = active_slot.filter(
            staff_membership=staff_membership
        ).exists()

    if duplicate_exists:
        raise ValidationError(
            "این شخص هم‌اکنون همین سمت را در این محدوده دارد."
        )

    # Enforce the configured capacity.
    if position.max_active_holders is not None:
        current_count = active_slot.count()

        if current_count >= position.max_active_holders:
            raise ValidationError(
                "ظرفیت این سمت تکمیل شده است."
            )

    appointment = OrganizationalAppointment(
        association=association,
        unit=unit,
        position=position,
        member_association_membership=member_membership,
        staff_membership=staff_membership,
        started_at=started_at or timezone.localdate(),
        created_by=actor,
        notes=notes,
    )

    # Model.save() performs full_clean() and protects historical fields.
    appointment.save()

    return appointment


@transaction.atomic
def end_appointment(
    *,
    actor,
    appointment_id,
    ended_at=None,
):
    """
    End an active appointment without deleting or rewriting its history.

    Repeating the operation with the same end date is idempotent.
    """
    require_appointment_permission(
        actor,
        "end_organizational_appointments",
    )
    appointment_ref = (
        OrganizationalAppointment.objects
        .only("association_id", "position_id")
        .get(pk=appointment_id)
    )

    # Keep the same association-level locking strategy.
    Association.objects.select_for_update().get(
        pk=appointment_ref.association_id
    )

    # Serialize ending and assigning against the position capacity.
    OrganizationalPosition.objects.select_for_update().get(
        pk=appointment_ref.position_id
    )

    appointment = (
        OrganizationalAppointment.objects
        .select_for_update()
        .get(pk=appointment_id)
    )

    if appointment.ended_at is not None :
        if ended_at is None or appointment.ended_at == ended_at :
            return appointment

        raise ValidationError(
            "این انتصاب قبلاً پایان یافته و تاریخ پایان آن قابل تغییر نیست."
        )

    end_date = ended_at or timezone.localdate()

    if end_date > timezone.localdate():
        raise ValidationError(
            "تاریخ پایان مسئولیت نمی‌تواند در آینده باشد."
        )

    if end_date < appointment.started_at:
        raise ValidationError(
            "تاریخ پایان مسئولیت نمی‌تواند قبل از تاریخ شروع باشد."
        )

    appointment.ended_at = end_date
    appointment.save(update_fields=("ended_at",))

    return appointment


def get_active_appointments(
    *,
    actor,
    user_id=None,
    association_id=None,
):
    """
    Return active appointments, optionally filtered by user or association.
    """
    require_appointment_permission(
        actor,
        "view_organizational_appointments",
    )
    queryset = (
        OrganizationalAppointment.objects
        .select_related(
            "association",
            "unit",
            "position",
            "member_association_membership__member_profile__user",
            "staff_membership__user",
        )
        .filter(
            ended_at__isnull=True,
            started_at__lte=timezone.localdate(),
        )
    )

    if association_id is not None:
        queryset = queryset.filter(association_id=association_id)

    if user_id is not None:
        queryset = queryset.filter(
            Q(
                member_association_membership__member_profile__user_id=user_id
            )
            | Q(staff_membership__user_id=user_id)
        )

    return queryset