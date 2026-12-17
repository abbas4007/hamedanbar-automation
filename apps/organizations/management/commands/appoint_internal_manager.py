# HMB_ORG_APPOINTMENT_MEMBERS_ONLY_V2: new internal-manager responsibilities use AssociationLeadershipAssignment.
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.organizations.appointment_models import OrganizationalAppointment
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.leadership_services import assign_association_leadership_role
from apps.organizations.models import Association, StaffMembership
from apps.organizations.services import create_staff_membership


class Command(BaseCommand):
    help = "Appoint an employee as the association-wide internal manager using the leadership model."

    def add_arguments(self, parser):
        parser.add_argument("--username", default="taheri")
        parser.add_argument("--association-code", default="ham")

    @transaction.atomic
    def handle(self, *args, **options):
        username = options["username"]
        association_code = options["association_code"]
        User = get_user_model()

        try:
            user = User.objects.select_for_update().get(username=username)
        except User.DoesNotExist as exc:
            raise CommandError(f"کاربر {username!r} پیدا نشد.") from exc

        try:
            association = Association.objects.select_for_update().get(
                code=association_code,
                is_active=True,
            )
        except Association.DoesNotExist as exc:
            raise CommandError(f"کانون فعال با کد {association_code!r} پیدا نشد.") from exc

        membership = StaffMembership.objects.select_for_update().filter(
            user=user,
            association=association,
        ).first()

        if membership is None:
            membership = create_staff_membership(
                user_id=user.pk,
                association_id=association.pk,
            )
        elif (
            membership.status != StaffMembership.Status.ACTIVE
            or membership.ended_at is not None
        ):
            raise CommandError(
                "عضویت کارمندی غیرفعال است؛ برای حفظ سوابق، این دستور آن را خودکار فعال نمی‌کند."
            )

        role = AssociationLeadershipAssignment.Role.INTERNAL_MANAGER
        legacy_assignment = OrganizationalAppointment.objects.filter(
            association=association,
            position__code="internal_manager",
            unit__isnull=True,
            ended_at__isnull=True,
        ).select_related("staff_membership__user", "member_association_membership__member_profile__user").first()
        if legacy_assignment and legacy_assignment.staff_membership_id != membership.pk:
            legacy_holder = legacy_assignment.user
            legacy_name = (
                legacy_holder.get_username() if legacy_holder else "فرد نامشخص"
            )
            raise CommandError(
                f"یک انتصاب قدیمی و فعال مدیر داخلی برای {legacy_name!r} وجود دارد. ابتدا آن سابقه را تعیین تکلیف کنید."
            )

        existing = AssociationLeadershipAssignment.objects.filter(
            association=association,
            role=role,
            ended_at__isnull=True,
        ).first()
        if existing:
            if existing.membership_id == membership.pk:
                self.stdout.write(self.style.SUCCESS(
                    f"Already appointed: {username} | {association.name} | {existing.get_role_display()} | assignment={existing.pk}"
                ))
                return
            current_user = existing.membership.user.get_username()
            raise CommandError(
                f"سمت مدیر داخلی کانون هم‌اکنون به کاربر {current_user!r} واگذار شده است. ابتدا خاتمه مسئولیت را ثبت کنید."
            )

        assignment = assign_association_leadership_role(
            association_id=association.pk,
            membership_id=membership.pk,
            role=role,
        )
        self.stdout.write(self.style.SUCCESS(
            f"Appointed: {username} | {association.name} | {assignment.get_role_display()} | assignment={assignment.pk}"
        ))
        self.stdout.write("No UnitAssignment records were created or modified.")
