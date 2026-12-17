from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.members.models import MemberProfile

from .models import Association, OrganizationalUnit, StaffMembership, UnitAssignment
from .staff_unit_policy import is_staff_assignable_unit

# HMB_STAFF_UNIT_SCOPE_V1

User = get_user_model()


def _get_active_membership(membership_id):
    membership = StaffMembership.objects.select_for_update().get(pk=membership_id)

    if membership.status != StaffMembership.Status.ACTIVE or membership.ended_at is not None:
        raise ValidationError("همکاری این کارمند فعال نیست.")
    if not membership.association.is_active:
        raise ValidationError("کانون محل همکاری غیرفعال است.")

    return membership


def _get_active_unit(unit_id):
    unit = OrganizationalUnit.objects.select_for_update().get(pk=unit_id)

    if not unit.is_active or not unit.association.is_active:
        raise ValidationError("واحد یا کانون انتخاب‌شده غیرفعال است.")

    ancestor = unit.parent
    while ancestor is not None:
        if not ancestor.is_active:
            raise ValidationError("یکی از واحدهای بالادستی غیرفعال است.")
        ancestor = ancestor.parent

    return unit


@transaction.atomic
def create_organizational_unit(
    *,
    association_id,
    name,
    code,
    parent_id=None,
    unit_type=OrganizationalUnit.UnitType.OTHER,
    is_routable=True,
):
    association = Association.objects.select_for_update().get(pk=association_id)
    if not association.is_active:
        raise ValidationError("امکان ایجاد واحد در کانون غیرفعال وجود ندارد.")

    parent = None
    if parent_id is not None:
        parent = OrganizationalUnit.objects.select_for_update().get(pk=parent_id)
        if parent.association_id != association.pk:
            raise ValidationError("واحد بالادستی باید متعلق به همین کانون باشد.")
        if not parent.is_active:
            raise ValidationError("واحد بالادستی غیرفعال است.")

    unit = OrganizationalUnit(
        association=association,
        name=name,
        code=code,
        unit_type=unit_type,
        parent=parent,
        is_routable=is_routable,
    )
    unit.full_clean()
    unit.save()
    return unit


@transaction.atomic
def deactivate_organizational_unit(*, unit_id):
    unit = OrganizationalUnit.objects.select_for_update().get(pk=unit_id)

    if not unit.is_active:
        return unit

    if unit.children.filter(is_active=True).exists():
        raise ValidationError("ابتدا باید واحدهای زیرمجموعه فعال را غیرفعال کنید.")

    if unit.staff_assignments.filter(is_active=True).exists():
        raise ValidationError("تا زمانی که کارمند فعال به این واحد منتسب است، غیرفعال‌سازی مجاز نیست.")

    unit.is_active = False
    unit.full_clean()
    unit.save(update_fields=("is_active",))
    return unit


@transaction.atomic
def create_staff_membership(*, user_id, association_id, employee_number="", joined_at=None):
    association = Association.objects.select_for_update().get(pk=association_id)
    user = User.objects.select_for_update().get(pk=user_id)

    if not association.is_active:
        raise ValidationError("امکان ثبت کارمند در کانون غیرفعال وجود ندارد.")

    if MemberProfile.objects.filter(user_id=user.pk).exists():
        raise ValidationError("حساب دارای پرونده عضویت وکالت یا کارآموزی است و نمی‌تواند به‌عنوان کارمند ثبت شود.")

    is_employee = user.groups.filter(
        name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
    ).exists()
    if not is_employee:
        raise ValidationError("کاربر ابتدا باید در گروه کارکنان یا مدیران قرار بگیرد.")

    membership = StaffMembership(
        user=user,
        association=association,
        employee_number=employee_number,
        joined_at=joined_at or timezone.localdate(),
    )
    membership.full_clean()
    membership.save()
    return membership


@transaction.atomic
def assign_staff_to_unit(*, membership_id, unit_id, title="", role=UnitAssignment.Role.STAFF, is_primary=True, started_at=None):
    if role == UnitAssignment.Role.UNIT_MANAGER :
        return appoint_unit_manager(
            membership_id = membership_id,
            unit_id = unit_id,
            title = title or "مسئول واحد",
            effective_date = started_at,
        )
    membership = _get_active_membership(membership_id)
    unit = _get_active_unit(unit_id)

    if membership.association_id != unit.association_id:
        raise ValidationError("واحد انتخاب‌شده متعلق به کانون این کارمند نیست.")
    if not is_staff_assignable_unit(unit):
        raise ValidationError("انتساب کارمند به هیئت‌مدیره، کمیسیون یا زیرواحدهای آن‌ها مجاز نیست.")

    start_date = started_at or timezone.localdate()
    if start_date < membership.joined_at:
        raise ValidationError("تاریخ انتساب نمی‌تواند قبل از شروع همکاری باشد.")

    if UnitAssignment.objects.filter(membership=membership, unit=unit, is_active=True).exists():
        raise ValidationError("این کارمند در حال حاضر به این واحد منتسب است.")

    if is_primary and UnitAssignment.objects.filter(
        membership=membership,
        is_active=True,
        is_primary=True,
    ).exists():
        raise ValidationError("این کارمند از قبل یک واحد اصلی فعال دارد. برای انتقال از سرویس انتقال واحد استفاده کنید.")

    assignment = UnitAssignment(
        membership=membership,
        unit=unit,
        title=title,
        role=role,
        is_primary=is_primary,
        is_active=True,
        started_at=start_date,
    )
    assignment.full_clean()
    assignment.save()
    return assignment


@transaction.atomic
def transfer_primary_assignment(*, membership_id, unit_id, title="", effective_date=None):
    # Match delivery routing and appointment administration: Unit -> Membership.
    unit = _get_active_unit(unit_id)
    membership = _get_active_membership(membership_id)

    if membership.association_id != unit.association_id:
        raise ValidationError("واحد مقصد متعلق به کانون این کارمند نیست.")
    if not is_staff_assignable_unit(unit):
        raise ValidationError("انتقال کارمند به هیئت‌مدیره، کمیسیون یا زیرواحدهای آن‌ها مجاز نیست.")

    transfer_date = effective_date or timezone.localdate()
    if transfer_date < membership.joined_at:
        raise ValidationError("تاریخ انتقال نمی‌تواند قبل از شروع همکاری باشد.")

    assignments = list(
        UnitAssignment.objects.select_for_update()
        .filter(membership=membership, is_active=True)
        .order_by("pk")
    )
    target_assignment = next((item for item in assignments if item.unit_id == unit.pk), None)

    if target_assignment and target_assignment.is_primary:
        return target_assignment
    if target_assignment and target_assignment.started_at > transfer_date:
        raise ValidationError("تاریخ انتقال نمی‌تواند قبل از شروع انتساب مقصد باشد.")

    previous_primary = [
        item for item in assignments
        if item.is_primary and item.unit_id != unit.pk
    ]
    for assignment in previous_primary:
        if transfer_date < assignment.started_at:
            raise ValidationError("تاریخ انتقال نمی‌تواند قبل از شروع انتساب فعلی باشد.")

    for assignment in previous_primary:
        assignment.is_active = False
        assignment.ended_at = transfer_date
        assignment.full_clean()
        assignment.save(update_fields=("is_active", "ended_at"))

    if target_assignment:
        target_assignment.is_primary = True
        if title:
            target_assignment.title = title
        target_assignment.full_clean()
        target_assignment.save(update_fields=("is_primary", "title"))
        return target_assignment

    assignment = UnitAssignment(
        membership=membership,
        unit=unit,
        title=title,
        is_primary=True,
        is_active=True,
        started_at=transfer_date,
    )
    assignment.full_clean()
    assignment.save()
    return assignment


@transaction.atomic
def end_unit_assignment(*, assignment_id, ended_at=None):
    existing = UnitAssignment.objects.only("membership_id").get(pk=assignment_id)
    StaffMembership.objects.select_for_update().get(pk=existing.membership_id)
    assignment = UnitAssignment.objects.select_for_update().get(pk=assignment_id)

    if not assignment.is_active:
        return assignment

    end_date = ended_at or timezone.localdate()
    if end_date < assignment.started_at:
        raise ValidationError("تاریخ پایان نمی‌تواند قبل از شروع انتساب باشد.")
    if assignment.membership.ended_at and end_date > assignment.membership.ended_at:
        raise ValidationError("تاریخ پایان انتساب نمی‌تواند بعد از پایان همکاری باشد.")

    assignment.is_active = False
    assignment.ended_at = end_date
    assignment.full_clean()
    assignment.save(update_fields=("is_active", "ended_at"))
    if assignment.unit.code.casefold() == "secretariat":
        from apps.secretariat.online_request_assignment_services import (
            sync_open_online_requests_for_association,
        )
        sync_open_online_requests_for_association(
            assignment.unit.association_id,
            actor=None,
        )
    return assignment


@transaction.atomic
def deactivate_staff_membership(*, membership_id, ended_at=None):
    from .appointment_models import OrganizationalAppointment

    # Lock order: association first, then staff membership.
    membership_ref = StaffMembership.objects.only(
        "association_id"
    ).get(pk=membership_id)

    Association.objects.select_for_update().get(
        pk=membership_ref.association_id
    )

    membership = StaffMembership.objects.select_for_update().get(
        pk=membership_id
    )

    if membership.status == StaffMembership.Status.INACTIVE:
        if ended_at is not None and ended_at != membership.ended_at:
            raise ValidationError(
                "تاریخ پایان همکاری قبلاً ثبت شده و قابل تغییر از این سرویس نیست."
            )

        has_active_assignments = membership.assignments.filter(
            is_active=True
        ).exists()

        has_active_legacy_leadership = (
            membership.leadership_assignments
            .filter(ended_at__isnull=True)
            .exists()
        )

        has_active_appointments = (
            OrganizationalAppointment.objects
            .filter(
                staff_membership=membership,
                ended_at__isnull=True,
            )
            .exists()
        )

        if not (
            has_active_assignments
            or has_active_legacy_leadership
            or has_active_appointments
        ):
            return membership

    end_date = ended_at or membership.ended_at or timezone.localdate()

    if end_date < membership.joined_at:
        raise ValidationError(
            "تاریخ پایان همکاری نمی‌تواند قبل از شروع باشد."
        )

    # 1. Close employee unit assignments.
    active_assignments = list(
        UnitAssignment.objects.select_for_update()
        .filter(membership=membership, is_active=True)
        .order_by("pk")
    )

    for assignment in active_assignments:
        if end_date < assignment.started_at:
            raise ValidationError(
                "تاریخ پایان همکاری نمی‌تواند قبل از شروع یکی از انتساب‌ها باشد."
            )

    for assignment in active_assignments:
        assignment.is_active = False
        assignment.ended_at = end_date
        assignment.full_clean()
        assignment.save(update_fields=("is_active", "ended_at"))

    # 2. Close new organizational appointments.
    active_appointments = list(
        OrganizationalAppointment.objects.select_for_update()
        .filter(
            staff_membership=membership,
            ended_at__isnull=True,
        )
        .order_by("pk")
    )

    for appointment in active_appointments:
        if end_date < appointment.started_at:
            raise ValidationError(
                "تاریخ پایان همکاری نمی‌تواند قبل از شروع یکی از مسئولیت‌های سازمانی باشد."
            )

    for appointment in active_appointments:
        appointment.ended_at = end_date
        appointment.save(update_fields=("ended_at",))

    # 3. Close legacy leadership assignments.
    from .leadership_services import end_association_leadership_role

    active_leadership = list(
        membership.leadership_assignments.select_for_update()
        .filter(ended_at__isnull=True)
        .order_by("pk")
    )

    for leadership_assignment in active_leadership:
        end_association_leadership_role(
            assignment_id=leadership_assignment.pk,
            ended_at=end_date,
        )

    # 4. Finally deactivate the employment relationship.
    membership.status = StaffMembership.Status.INACTIVE
    membership.ended_at = end_date
    membership.full_clean()
    membership.save(update_fields=("status", "ended_at"))

    # Reconcile open online requests after the employee's active assignments
    # have been closed. The assignment service will reassign or mark pending.
    from apps.secretariat.online_request_assignment_services import (
        sync_open_online_requests_for_association,
    )
    sync_open_online_requests_for_association(
        membership.association_id,
        actor=None,
    )

    return membership


@transaction.atomic
def appoint_unit_manager(
    *,
    membership_id,
    unit_id,
    title="مسئول واحد",
    effective_date=None,
):
    """
    Appoint an employee as the manager of an organizational unit.

    The previous manager is converted to a regular staff assignment.
    Previous assignment records remain intact as historical records.
    """

    unit = OrganizationalUnit.objects.select_for_update().get(
        pk=unit_id
    )
    unit = _get_active_unit(unit.pk)
    if not is_staff_assignable_unit(unit):
        raise ValidationError("تعیین مسئول برای هیئت‌مدیره، کمیسیون یا زیرواحدهای آن‌ها از مسیر انتساب کارکنان مجاز نیست.")

    membership = _get_active_membership(membership_id)

    if membership.association_id != unit.association_id:
        raise ValidationError(
            "کارمند و واحد انتخاب‌شده متعلق به یک کانون نیستند."
        )

    start_date = effective_date or timezone.localdate()

    if start_date < membership.joined_at:
        raise ValidationError(
            "تاریخ شروع مسئولیت نمی‌تواند قبل از شروع همکاری باشد."
        )

    # Lock the candidate's current assignment in this unit.
    candidate_assignment = (
        UnitAssignment.objects.select_for_update()
        .filter(
            membership=membership,
            unit=unit,
            is_active=True,
            ended_at__isnull=True,
        )
        .first()
    )

    # Repeating the same appointment is idempotent.
    if (
        candidate_assignment
        and candidate_assignment.role == UnitAssignment.Role.UNIT_MANAGER
    ):
        if title and candidate_assignment.title != title:
            candidate_assignment.title = title
            candidate_assignment.full_clean()
            candidate_assignment.save(update_fields=("title",))
        return candidate_assignment

    # Find the previous active manager, if any.
    previous_manager = (
        UnitAssignment.objects.select_for_update()
        .filter(
            unit=unit,
            is_active=True,
            ended_at__isnull=True,
            role=UnitAssignment.Role.UNIT_MANAGER,
        )
        .first()
    )

    if previous_manager:
        previous_membership = _get_active_membership(
            previous_manager.membership_id
        )

        if start_date < previous_manager.started_at:
            raise ValidationError(
                "تاریخ تغییر مسئول نمی‌تواند قبل از شروع مسئولیت قبلی باشد."
            )

        previous_title = previous_manager.title
        previous_is_primary = previous_manager.is_primary

        # Close the previous manager assignment.
        previous_manager.is_active = False
        previous_manager.ended_at = start_date
        previous_manager.full_clean()
        previous_manager.save(
            update_fields=("is_active", "ended_at")
        )

        # Preserve the former manager as an ordinary active employee.
        former_staff_assignment = UnitAssignment(
            membership=previous_membership,
            unit=unit,
            title=previous_title,
            role=UnitAssignment.Role.STAFF,
            is_primary=previous_is_primary,
            is_active=True,
            started_at=start_date,
        )
        former_staff_assignment.full_clean()
        former_staff_assignment.save()

    # Preserve the candidate's existing assignment history.
    if candidate_assignment:
        if start_date < candidate_assignment.started_at:
            raise ValidationError(
                "تاریخ مسئولیت نمی‌تواند قبل از شروع انتساب فعلی باشد."
            )

        is_primary = candidate_assignment.is_primary
        manager_title = title or candidate_assignment.title

        candidate_assignment.is_active = False
        candidate_assignment.ended_at = start_date
        candidate_assignment.full_clean()
        candidate_assignment.save(
            update_fields=("is_active", "ended_at")
        )

    else:
        # Do not create a second primary assignment for this employee.
        is_primary = not UnitAssignment.objects.filter(
            membership=membership,
            is_active=True,
            is_primary=True,
        ).exists()

        manager_title = title

    new_assignment = UnitAssignment(
        membership=membership,
        unit=unit,
        title=manager_title,
        role=UnitAssignment.Role.UNIT_MANAGER,
        is_primary=is_primary,
        is_active=True,
        started_at=start_date,
    )

    new_assignment.full_clean()
    new_assignment.save()

    return new_assignment
