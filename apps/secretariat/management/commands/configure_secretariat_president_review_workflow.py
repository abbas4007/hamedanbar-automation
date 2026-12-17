from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.contrib.auth import get_user_model

from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment
from apps.secretariat.workflow_models import WorkflowDefinition, WorkflowStage, WorkflowVersion
from apps.secretariat.workflow_services import (
    SECRETARIAT_PRESIDENT_REVIEW_WORKFLOW_KEY,
    _active_workflow_appointments,
    create_workflow_definition,
    publish_workflow_version,
)


class Command(BaseCommand):
    help = "Configure a non-default, selectively invoked Secretariat-to-President review workflow."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Create and publish the workflow; without this flag only preview.")
        parser.add_argument("--association-id", type=int, help="Association primary key (required when more than one active association exists).")

    def handle(self, *args, **options):
        association = self._association(options.get("association_id"))
        secretariat = self._secretariat_unit(association)
        president = self._president(association)
        self._ensure_secretariat_staff(secretariat)

        existing = list(WorkflowDefinition.objects.filter(
            association=association,
            direction=WorkflowDefinition.Direction.INCOMING,
            selection_key=SECRETARIAT_PRESIDENT_REVIEW_WORKFLOW_KEY,
        ).prefetch_related("versions__stages"))
        if len(existing) > 1:
            raise CommandError("بیش از یک تعریف با کلید گردش کار ریاست وجود دارد؛ برای جلوگیری از انتخاب اشتباه متوقف شد.")
        if existing:
            definition = existing[0]
            active = list(definition.versions.filter(status=WorkflowVersion.Status.ACTIVE).order_by("-version_number"))
            if definition.is_default:
                raise CommandError("تعریف ارجاع انتخابی به ریاست به‌اشتباه پیش‌فرض شده است؛ تغییر خودکار انجام نشد.")
            if not definition.is_enabled or len(active) != 1 or not self._matches(active[0], secretariat):
                raise CommandError("تعریف قبلی ارجاع انتخابی ناقص یا ناسازگار است؛ برای حفظ سوابق، بازنویسی خودکار انجام نشد.")
            self.stdout.write(self.style.SUCCESS(
                f"گردش کار ارجاع انتخابی به ریاست از قبل فعال است. association={association.pk}, definition={definition.pk}, version={active[0].pk}"
            ))
            self.stdout.write("این گردش کار پیش‌فرض نیست و فقط با دکمه اختصاصی روی نامه فراخوانی می‌شود.")
            return

        User = get_user_model()
        actor = User.objects.filter(is_active=True, is_superuser=True).order_by("pk").first() or president.user
        if actor is None or not actor.is_active:
            raise CommandError("حساب فعال برای ثبت پیکربندی گردش کار پیدا نشد.")

        self.stdout.write(f"کانون: {association.name} (ID={association.pk})")
        self.stdout.write(f"واحد مرحله اول: {secretariat.name} (ID={secretariat.pk})")
        self.stdout.write(f"رئیس منصوب فعلی: {president.user.get_username()}")
        self.stdout.write("مراحل: ۱) کارمند دبیرخانه  ۲) رئیس کانون؛ ارجاع ریاست به کارمند با DELEGATE انجام می‌شود.")
        self.stdout.write("پیش‌فرض نامه‌های وارده تغییر نمی‌کند؛ نامه‌های عادی در مسیر قبلی باقی می‌مانند.")

        if not options["apply"]:
            self.stdout.write(self.style.WARNING("پیش‌نمایش است؛ هیچ رکوردی ایجاد نشد. برای اعمال، --apply را اضافه کنید."))
            return

        with transaction.atomic():
            # Recheck uniqueness while holding the association lock through the service.
            if WorkflowDefinition.objects.filter(
                association=association,
                direction=WorkflowDefinition.Direction.INCOMING,
                selection_key=SECRETARIAT_PRESIDENT_REVIEW_WORKFLOW_KEY,
            ).exists():
                raise CommandError("هم‌زمان تعریف گردش کار ایجاد شده است؛ فرمان را دوباره اجرا کنید.")
            definition, version = create_workflow_definition(
                association_id=association.pk,
                direction=WorkflowDefinition.Direction.INCOMING,
                name="ارجاع انتخابی دبیرخانه به ریاست",
                actor=actor,
                selection_key=SECRETARIAT_PRESIDENT_REVIEW_WORKFLOW_KEY,
                make_default=False,
            )
            WorkflowStage.objects.create(
                version=version,
                position=1,
                name="بررسی و ارجاع دبیرخانه به ریاست",
                assignee_role=WorkflowStage.AssigneeRole.UNIT,
                target_unit=secretariat,
                due_days=2,
                allowed_actions=[
                    WorkflowStage.Action.REFER,
                    WorkflowStage.Action.COMMENT,
                ],
                instructions="کارمند مجاز دبیرخانه پس از بررسی اولیه، نامه را برای بررسی و صدور دستور به رئیس کانون ارجاع می‌کند.",
            )
            WorkflowStage.objects.create(
                version=version,
                position=2,
                name="بررسی و صدور دستور رئیس کانون",
                assignee_role=WorkflowStage.AssigneeRole.PRESIDENT,
                due_days=5,
                allowed_actions=[
                    WorkflowStage.Action.DELEGATE,
                    WorkflowStage.Action.APPROVE,
                    WorkflowStage.Action.REJECT,
                    WorkflowStage.Action.RETURN,
                    WorkflowStage.Action.COMMENT,
                ],
                instructions="رئیس کانون می‌تواند دستور مستدل ثبت و آن را به واحد و کارمند مجاز ارجاع کند؛ پس از دریافت گزارش، تصمیم نهایی را ثبت می‌کند.",
            )
            publish_workflow_version(
                definition_id=definition.pk,
                version_id=version.pk,
                actor=actor,
                make_default_if_missing=False,
            )
            definition.refresh_from_db()
            if definition.is_default:
                raise CommandError("کنترل نهایی شکست خورد: گردش کار انتخابی نباید پیش‌فرض باشد.")
            if not definition.is_enabled or not definition.versions.filter(status=WorkflowVersion.Status.ACTIVE).exists():
                raise CommandError("انتشار گردش کار کامل نشد.")

        self.stdout.write(self.style.SUCCESS(
            f"گردش کار ارجاع انتخابی با موفقیت منتشر شد. definition={definition.pk}, version={version.pk}, default=False"
        ))
        self.stdout.write("برای هر نامه واجد شرایط، کارمند دبیرخانه از دکمه «ارجاع به رئیس کانون» استفاده می‌کند.")

    def _association(self, association_id):
        qs = Association.objects.filter(is_active=True).order_by("pk")
        if association_id:
            association = qs.filter(pk=association_id).first()
            if association is None:
                raise CommandError("کانون فعال با این شناسه پیدا نشد.")
            return association
        rows = list(qs[:2])
        if len(rows) != 1:
            raise CommandError("تعداد کانون‌های فعال یک مورد نیست؛ شناسه را با --association-id مشخص کنید.")
        return rows[0]

    def _secretariat_unit(self, association):
        qs = OrganizationalUnit.objects.filter(
            association=association,
            is_active=True,
            is_routable=True,
        ).filter(
            Q(unit_type=OrganizationalUnit.UnitType.SECRETARIAT) | Q(code__iexact="secretariat")
        ).order_by("pk")
        units = list(qs[:2])
        if len(units) != 1:
            raise CommandError("باید دقیقاً یک واحد فعال و قابل ارجاع دبیرخانه در ساختار کانون وجود داشته باشد.")
        return units[0]

    def _president(self, association):
        appointments = _active_workflow_appointments(
            association_id=association.pk,
            role_codes=(WorkflowStage.AssigneeRole.PRESIDENT,),
        )
        if len(appointments) != 1 or appointments[0].user is None:
            raise CommandError("باید دقیقاً یک انتصاب فعال و معتبر برای رئیس کانون وجود داشته باشد.")
        return appointments[0]

    def _ensure_secretariat_staff(self, unit):
        exists = UnitAssignment.objects.filter(
            unit=unit,
            role__in=(UnitAssignment.Role.STAFF, UnitAssignment.Role.UNIT_MANAGER),
            is_active=True,
            ended_at__isnull=True,
            membership__status=StaffMembership.Status.ACTIVE,
            membership__ended_at__isnull=True,
            membership__user__is_active=True,
        ).exists()
        if not exists:
            raise CommandError("برای واحد دبیرخانه هیچ کارمند یا مسئول واحد فعال و منتسبی پیدا نشد.")

    def _matches(self, version, secretariat):
        stages = list(version.stages.order_by("position", "pk"))
        return (
            len(stages) == 2
            and stages[0].position == 1
            and stages[0].assignee_role == WorkflowStage.AssigneeRole.UNIT
            and stages[0].target_unit_id == secretariat.pk
            and set(stages[0].allowed_actions or []) == {WorkflowStage.Action.REFER, WorkflowStage.Action.COMMENT}
            and stages[1].position == 2
            and stages[1].assignee_role == WorkflowStage.AssigneeRole.PRESIDENT
            and stages[1].target_unit_id is None
            and stages[1].delegation_unit_id is None
            and {
                WorkflowStage.Action.DELEGATE,
                WorkflowStage.Action.APPROVE,
                WorkflowStage.Action.REJECT,
                WorkflowStage.Action.RETURN,
                WorkflowStage.Action.COMMENT,
            }.issubset(set(stages[1].allowed_actions or []))
        )
