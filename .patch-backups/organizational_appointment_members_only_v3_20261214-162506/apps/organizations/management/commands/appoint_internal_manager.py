from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.organizations.appointment_models import (
    OrganizationalAppointment,
    OrganizationalPosition,
)
from apps.organizations.models import Association, StaffMembership, UnitAssignment
from apps.organizations.services import create_staff_membership


class Command(BaseCommand):
    help = "Appoint an employee as the association-wide internal manager without changing unit managers."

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
                "عضویت کارمندی طاهری در این کانون غیرفعال است؛ برای حفظ سوابق، این دستور آن را خودکار فعال نمی‌کند."
            )

        position, _ = OrganizationalPosition.objects.get_or_create(
            association=association,
            code="internal_manager",
            defaults={
                "title": "مدیر داخلی کانون",
                "scope": OrganizationalPosition.Scope.ASSOCIATION,
                "unit_type": "",
                "max_active_holders": 1,
                "allow_members": False,
                "eligible_member_types": [],
                "allow_staff": True,
                "is_active": True,
            },
        )

        if position.scope != OrganizationalPosition.Scope.ASSOCIATION:
            raise CommandError(
                "سمت internal_manager از قبل وجود دارد اما محدوده آن association نیست؛ برای جلوگیری از تغییر ناخواسته، انتصاب متوقف شد."
            )

        # Keep this reserved position staff-only, association-wide, and single-holder.
        desired = {
            "title": "مدیر داخلی کانون",
            "unit_type": "",
            "max_active_holders": 1,
            "allow_members": False,
            "eligible_member_types": [],
            "allow_staff": True,
            "is_active": True,
        }
        changed = []
        for field, value in desired.items():
            if getattr(position, field) != value:
                setattr(position, field, value)
                changed.append(field)
        if changed:
            position.save(update_fields=changed + ["updated_at"])

        active_slot = OrganizationalAppointment.objects.select_for_update().filter(
            association=association,
            position=position,
            unit__isnull=True,
            ended_at__isnull=True,
        )

        existing = active_slot.filter(staff_membership=membership).first()
        if existing:
            self.stdout.write(self.style.SUCCESS(
                f"Already appointed: {username} | {association.name} | {position.title} | appointment={existing.pk}"
            ))
            self.stdout.write("No UnitAssignment records were created or modified.")
            return

        other_holder = active_slot.first()
        if other_holder is not None:
            holder = (
                other_holder.staff_membership.user.get_username()
                if other_holder.staff_membership_id
                else "عضو حرفه‌ای"
            )
            raise CommandError(
                f"سمت مدیر داخلی کانون هم‌اکنون متصدی فعال دارد ({holder}). ابتدا باید تغییر مسئولیت به‌صورت رسمی ثبت شود."
            )

        appointment = OrganizationalAppointment(
            association=association,
            unit=None,
            position=position,
            staff_membership=membership,
            member_association_membership=None,
            position_title_snapshot=position.title,
            started_at=timezone.localdate(),
            created_by=None,
            notes="انتصاب مدیر داخلی در سطح کل کانون؛ بدون تغییر مسئولیت مسئولان واحدها.",
        )
        appointment.full_clean()
        appointment.save()

        self.stdout.write(self.style.SUCCESS(
            f"Appointed: {username} | {association.name} | {position.title} | appointment={appointment.pk}"
        ))
        self.stdout.write("No UnitAssignment records were created or modified.")
        self.stdout.write("Unit manager assignments (including دبیرخانه / rashedi) remain unchanged.")
