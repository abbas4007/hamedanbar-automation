from __future__ import annotations

from datetime import datetime
from pathlib import Path
import shutil

ROOT = Path.cwd()
APP = ROOT / "apps" / "secretariat"
if not (ROOT / "manage.py").is_file() or not APP.is_dir():
    raise SystemExit("این اسکریپت را از ریشه پروژه (پوشه manage.py) اجرا کن.")


def read(rel: str) -> str:
    path = ROOT / rel
    if not path.is_file():
        raise SystemExit(f"فایل پیدا نشد: {rel}")
    return path.read_text(encoding="utf-8")


def replace_once(source: str, old: str, new: str, label: str) -> str:
    count = source.count(old)
    if count != 1:
        raise SystemExit(
            f"تغییر '{label}' متوقف شد؛ محل موردنظر باید دقیقاً یک‌بار باشد، اما {count} بار پیدا شد."
        )
    return source.replace(old, new, 1)


planned: dict[str, str] = {}

# Model changes: assignee fields, append-only routing events, association setting.
rel = "apps/secretariat/online_request_models.py"
s = read(rel)
s = replace_once(
    s,
    "    submitter_ip = models.GenericIPAddressField(",
    '''    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="assigned_online_requests",
        verbose_name="مسئول پذیرش دبیرخانه",
    )
    assigned_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="زمان ارجاع به مسئول پذیرش",
    )
    submitter_ip = models.GenericIPAddressField(''',
    "OnlineRequest current assignee fields",
)
s = replace_once(
    s,
    '        ATTACHMENT_DOWNLOADED = "attachment_downloaded",',
    '''        ASSIGNED = "assigned", "ارجاع به مسئول پذیرش دبیرخانه"
        REASSIGNED = "reassigned", "تغییر مسئول پذیرش دبیرخانه"
        ASSIGNMENT_PENDING = "assignment_pending", "در انتظار تعیین مسئول پذیرش"
        ATTACHMENT_DOWNLOADED = "attachment_downloaded",''',
    "OnlineRequestEvent assignment event types",
)
if "class OnlineRequestReceptionSetting(models.Model):" not in s:
    s += '''


class OnlineRequestReceptionSetting(models.Model):
    """One fixed, configurable first-line receptionist for each association."""

    association = models.OneToOneField(
        "organizations.Association",
        on_delete=models.PROTECT,
        related_name="online_request_reception_setting",
        verbose_name="کانون",
    )
    receptionist = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="online_request_reception_settings",
        verbose_name="کارمند ثابت پذیرش درخواست‌های آنلاین",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="updated_online_request_reception_settings",
        verbose_name="آخرین تنظیم‌کننده",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "تنظیم مسئول پذیرش درخواست آنلاین"
        verbose_name_plural = "تنظیم مسئولان پذیرش درخواست‌های آنلاین"
        ordering = ("association__name",)

    def clean(self):
        super().clean()
        if not self.association_id or not self.receptionist_id:
            return

        from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
        from apps.members.models import MemberProfile
        from apps.organizations.models import StaffMembership, UnitAssignment

        if MemberProfile.objects.filter(user_id=self.receptionist_id).exists():
            raise ValidationError({
                "receptionist": "حساب وکیل یا کارآموز نمی‌تواند مسئول پذیرش دبیرخانه باشد."
            })

        valid_assignment = UnitAssignment.objects.filter(
            membership__user_id=self.receptionist_id,
            membership__association_id=self.association_id,
            membership__status=StaffMembership.Status.ACTIVE,
            membership__ended_at__isnull=True,
            membership__user__is_active=True,
            membership__user__groups__name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME),
            is_active=True,
            ended_at__isnull=True,
            unit__code__iexact="secretariat",
            unit__association_id=self.association_id,
            unit__is_active=True,
            unit__association__is_active=True,
        ).exists()
        if not valid_assignment:
            raise ValidationError({
                "receptionist": "مسئول پذیرش باید کارمند فعال دبیرخانه همین کانون باشد."
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.association} — {self.receptionist}"
'''
planned[rel] = s

# Re-export the new model through apps.secretariat.models.
rel = "apps/secretariat/models.py"
s = read(rel)
s = replace_once(
    s,
    "    OnlineRequestEvent,\n)",
    "    OnlineRequestEvent,\n    OnlineRequestReceptionSetting,\n)",
    "secretariat.models model export",
)
planned[rel] = s

# Shared authorization and reassignment service.
rel = "apps/secretariat/online_request_reception.py"
planned[rel] = '''from __future__ import annotations

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.leadership_permissions import active_association_leadership

from .access import active_staff_assignments
from .models import OnlineRequest, OnlineRequestEvent


_LEADERSHIP_ROLES = (
    AssociationLeadershipAssignment.Role.PRESIDENT,
    AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
)
_OPEN_STATUSES = (
    OnlineRequest.Status.SUBMITTED,
    OnlineRequest.Status.IN_REVIEW,
    OnlineRequest.Status.RETURNED,
)


def _has_active_secretariat_assignment(user, association_id) -> bool:
    return active_staff_assignments(user).filter(
        membership__association_id=association_id,
        unit__code__iexact="secretariat",
    ).exists()


def can_process_online_request(user, online_request) -> bool:
    """Only the configured receptionist with a live Secretariat assignment can process."""
    return bool(
        user
        and getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and online_request.assigned_to_id == user.pk
        and _has_active_secretariat_assignment(user, online_request.association_id)
    )


def require_online_request_assignee(user, online_request) -> None:
    if not can_process_online_request(user, online_request):
        raise PermissionDenied(
            "رسیدگی به این درخواست فقط برای مسئول پذیرش تعیین‌شده و دارای انتساب فعال دبیرخانه مجاز است."
        )


def can_view_online_request(user, online_request) -> bool:
    """Superuser and current association leadership can monitor all requests in scope."""
    if not user or not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if active_association_leadership(user, online_request.association_id).filter(
        role__in=_LEADERSHIP_ROLES
    ).exists():
        return True
    return can_process_online_request(user, online_request)


def require_online_request_view_access(user, online_request) -> None:
    if not can_view_online_request(user, online_request):
        raise PermissionDenied("شما مجوز مشاهده این درخواست و پیوست‌های آن را ندارید.")


@transaction.atomic
def sync_open_online_requests_reception(*, setting, actor=None) -> int:
    """Transfer all open requests to the configured receptionist and audit each transfer."""
    setting.full_clean()
    queryset = (
        OnlineRequest.objects.select_for_update()
        .filter(association_id=setting.association_id, status__in=_OPEN_STATUSES)
        .exclude(assigned_to_id=setting.receptionist_id)
        .order_by("pk")
    )
    now = timezone.now()
    changed = 0
    for online_request in queryset:
        previous_user_id = online_request.assigned_to_id
        online_request.assigned_to_id = setting.receptionist_id
        online_request.assigned_at = now
        online_request.save(update_fields=("assigned_to", "assigned_at", "updated_at"))
        OnlineRequestEvent.objects.create(
            online_request=online_request,
            event_type=OnlineRequestEvent.Type.REASSIGNED,
            actor=actor,
            description=(
                "مسئول پذیرش درخواست تعیین شد."
                if previous_user_id is None
                else "درخواست‌های باز به مسئول پذیرش جدید منتقل شد."
            ),
            metadata={
                "previous_assignee_id": previous_user_id,
                "new_assignee_id": setting.receptionist_id,
                "reason": "reception_setting_changed",
            },
        )
        changed += 1
    return changed
'''

# Add model import and route-level assignee enforcement to workflow services.
rel = "apps/secretariat/online_request_services.py"
s = read(rel)
s = replace_once(
    s,
    "from .models import OnlineRequest, OnlineRequestAttachment, OnlineRequestEvent\n",
    "from .models import OnlineRequest, OnlineRequestAttachment, OnlineRequestEvent, OnlineRequestReceptionSetting\n",
    "reception setting service import",
)
s = replace_once(
    s,
    "from .services import create_draft_letter, register_letter, upload_letter_attachments\n",
    "from .services import create_draft_letter, register_letter, upload_letter_attachments\nfrom .online_request_reception import require_online_request_view_access\n",
    "reception access helper import",
)
s = replace_once(
    s,
    "def _require_secretariat_assignment(*, actor, association_id) :\n",
    "def _require_secretariat_assignment(*, actor, association_id, online_request=None) :\n",
    "secretariat guard signature",
)
s = replace_once(
    s,
    "    if MemberProfile.objects.filter(user_id = actor.pk).exists() :\n",
    "    if online_request is not None and online_request.assigned_to_id != actor.pk :\n        raise PermissionDenied(\"رسیدگی فقط برای مسئول پذیرش تعیین‌شده مجاز است.\")\n    if MemberProfile.objects.filter(user_id = actor.pk).exists() :\n",
    "secretariat guard enforces current assignee",
)
s = replace_once(
    s,
    '    association = resolve_active_association()\n    subject = (subject or "").strip()\n',
    '''    association = resolve_active_association()
    reception_setting = OnlineRequestReceptionSetting.objects.select_related(
        "receptionist"
    ).filter(association=association).first()
    if reception_setting is not None:
        reception_setting.full_clean()
    subject = (subject or "").strip()
''',
    "resolve receptionist during submission",
)
s = replace_once(
    s,
    "        body_html = clean_body,\n",
    "        body_html = clean_body,\n        assigned_to = reception_setting.receptionist if reception_setting else None,\n        assigned_at = timezone.now() if reception_setting else None,\n",
    "assign request at creation",
)
s = replace_once(
    s,
    "        request = request,\n    )\n\n    saved_attachments = []\n",
    '''        request = request,
    )
    if reception_setting is not None:
        _record_event(
            online_request=online_request,
            event_type=OnlineRequestEvent.Type.ASSIGNED,
            actor=None,
            description="درخواست بلافاصله پس از ثبت به مسئول ثابت پذیرش دبیرخانه ارجاع شد.",
            request=request,
            metadata={"assigned_to_id": reception_setting.receptionist_id, "automatic": True},
        )
    else:
        _record_event(
            online_request=online_request,
            event_type=OnlineRequestEvent.Type.ASSIGNMENT_PENDING,
            actor=None,
            description="برای این کانون مسئول پذیرش آنلاین تعیین نشده است؛ درخواست در کارتابل نظارتی باقی می‌ماند.",
            request=request,
            metadata={"reason": "reception_setting_missing"},
        )

    saved_attachments = []
''',
    "record initial assignment in request history",
)
# The same guard is used by review, reject, and register.
s = s.replace(
    "_require_secretariat_assignment(actor = actor, association_id = online_request.association_id)",
    "_require_secretariat_assignment(actor=actor, association_id=online_request.association_id, online_request=online_request)",
)
s = s.replace(
    "_require_secretariat_assignment(actor=actor, association_id=online_request.association_id)",
    "_require_secretariat_assignment(actor=actor, association_id=online_request.association_id, online_request=online_request)",
)
# The view-access helper also permits read-only monitoring by current leadership.
s = replace_once(
    s,
    "    else :\n        _require_secretariat_assignment(actor=actor, association_id=online_request.association_id, online_request=online_request)\n",
    "    else :\n        require_online_request_view_access(actor, online_request)\n",
    "attachment download audit permits supervisors",
)
planned[rel] = s

# Correction/return is also a mutating action and belongs to the assigned receptionist.
rel = "apps/secretariat/online_request_correction_services.py"
s = read(rel)
s = replace_once(
    s,
    "        actor=actor,\n        association_id=online_request.association_id,\n    )\n\n    if online_request.status != OnlineRequest.Status.IN_REVIEW:\n",
    "        actor=actor,\n        association_id=online_request.association_id,\n        online_request=online_request,\n    )\n\n    if online_request.status != OnlineRequest.Status.IN_REVIEW:\n",
    "return for correction requires assigned receptionist",
)
planned[rel] = s

# Query scope: receptionist sees own requests; leadership sees all in own association;
# superuser sees all associations.
rel = "apps/secretariat/online_request_views.py"
s = read(rel)
s = replace_once(
    s,
    "from django.views.decorators.http import require_POST\n",
    "from django.views.decorators.http import require_POST\nfrom apps.organizations.leadership_models import AssociationLeadershipAssignment\nfrom apps.organizations.leadership_permissions import active_association_leadership\nfrom .access import active_staff_assignments\nfrom .online_request_reception import can_process_online_request\n",
    "leadership and receptionist view imports",
)
start = s.index("def _visible_requests(user)")
end = s.index("\n\ndef _show_errors", start)
new_visibility = '''def _visible_requests(user) :
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        raise PermissionDenied("حساب کاربری فعال لازم است.")

    if getattr(user, "is_superuser", False):
        queryset = OnlineRequest.objects.all()
    else:
        _require_active_staff(user)
        leadership_association_ids = active_association_leadership(user).filter(
            role__in=(
                AssociationLeadershipAssignment.Role.PRESIDENT,
                AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
            )
        ).values_list("association_id", flat=True)
        receptionist_association_ids = active_staff_assignments(user).filter(
            unit__code__iexact="secretariat"
        ).values_list("membership__association_id", flat=True)
        queryset = OnlineRequest.objects.filter(
            Q(association_id__in=leadership_association_ids)
            | Q(association_id__in=receptionist_association_ids, assigned_to_id=user.pk)
        )

    return queryset.select_related(
        "association", "member_profile__user", "reviewed_by", "registered_letter", "assigned_to"
    ).prefetch_related("attachments")
'''
s = s[:start] + new_visibility + s[end:]
s = replace_once(
    s,
    "    can_review = online_request.status in (OnlineRequest.Status.SUBMITTED, OnlineRequest.Status.IN_REVIEW)\n",
    "    can_review = can_process_online_request(request.user, online_request) and online_request.status in (OnlineRequest.Status.SUBMITTED, OnlineRequest.Status.IN_REVIEW)\n",
    "only receptionist sees processing controls",
)
planned[rel] = s

# Leadership and superuser receive the online-request navigation entry too.
rel = "apps/secretariat/access.py"
s = read(rel)
s = replace_once(
    s,
    "def can_access_online_requests(user) -> bool:\n    \"\"\"Whether this user may access the general lawyer-request queue.\"\"\"\n    return active_secretariat_assignments(user).exists()\n",
    '''def can_access_online_requests(user) -> bool:
    """Reception staff see their queue; association leadership can monitor all requests."""
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if active_association_leadership(user).filter(
        role__in=(
            AssociationLeadershipAssignment.Role.PRESIDENT,
            AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        )
    ).exists():
        return True
    return active_secretariat_assignments(user).exists()
''',
    "leadership request menu visibility",
)
planned[rel] = s

# Notification types and delivery are now single-recipient, with reassignment notifications.
rel = "apps/secretariat/notification_models.py"
s = read(rel)
s = replace_once(
    s,
    '        CORRECTION_SUBMITTED = "correction_submitted",',
    '        REQUEST_REASSIGNED = "request_reassigned", "تغییر مسئول درخواست آنلاین"\n        CORRECTION_SUBMITTED = "correction_submitted",',
    "reassignment notification kind",
)
planned[rel] = s

rel = "apps/secretariat/notification_services.py"
s = read(rel)
s = replace_once(
    s,
    "\n}\n\n\ndef notify_secretariat_online_request_event",
    '''
    OnlineRequestEvent.Type.REASSIGNED: (
        SecretariatNotification.Kind.REQUEST_REASSIGNED,
        "درخواست به شما ارجاع شد",
        "مسئولیت رسیدگی به این درخواست به شما واگذار شده است.",
    ),
}


def notify_secretariat_online_request_event''',
    "reassignment notification content",
)
s = replace_once(
    s,
    "    recipient_ids = (\n        UnitAssignment.objects.filter(\n            membership__association_id=association_id,\n",
    "    if not online_request.assigned_to_id:\n        return 0\n\n    recipient_ids = (\n        UnitAssignment.objects.filter(\n            membership__user_id=online_request.assigned_to_id,\n            membership__association_id=association_id,\n",
    "notify only assigned receptionist",
)
planned[rel] = s

rel = "apps/secretariat/notification_signals.py"
s = read(rel)
s = replace_once(
    s,
    "        OnlineRequestEvent.Type.CORRECTION_SUBMITTED,\n",
    "        OnlineRequestEvent.Type.CORRECTION_SUBMITTED,\n        OnlineRequestEvent.Type.REASSIGNED,\n",
    "notify new receptionist after reassignment",
)
planned[rel] = s

# Superuser-only admin setting; changing it moves all open requests safely.
rel = "apps/secretariat/admin.py"
s = read(rel)
s = replace_once(
    s,
    "from .models import Delivery, DeliveryEvent, Letter, LetterAttachment, OnlineRequestTemplate\n",
    "from .models import Delivery, DeliveryEvent, Letter, LetterAttachment, OnlineRequestTemplate, OnlineRequestReceptionSetting\n",
    "admin imports reception setting",
)
if "@admin.register(OnlineRequestReceptionSetting)" not in s:
    s += '''


@admin.register(OnlineRequestReceptionSetting)
class OnlineRequestReceptionSettingAdmin(admin.ModelAdmin):
    list_display = ("association", "receptionist", "updated_by", "updated_at")
    list_select_related = ("association", "receptionist", "updated_by")
    search_fields = ("association__name", "receptionist__username", "receptionist__first_name", "receptionist__last_name")
    readonly_fields = ("updated_by", "created_at", "updated_at")
    fields = ("association", "receptionist", "updated_by", "created_at", "updated_at")

    def has_module_permission(self, request):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_add_permission(self, request):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_change_permission(self, request, obj=None):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        previous_receptionist_id = None
        if change:
            previous_receptionist_id = OnlineRequestReceptionSetting.objects.get(pk=obj.pk).receptionist_id
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)
        if previous_receptionist_id != obj.receptionist_id:
            from .online_request_reception import sync_open_online_requests_reception
            sync_open_online_requests_reception(setting=obj, actor=request.user)
'''
planned[rel] = s

# Keep the existing workflow tests valid and assert automatic assignment.
rel = "apps/secretariat/test_online_requests.py"
s = read(rel)
s = replace_once(
    s,
    "from .online_request_models import OnlineRequest, OnlineRequestAttachment\n",
    "from .online_request_models import OnlineRequest, OnlineRequestAttachment, OnlineRequestEvent, OnlineRequestReceptionSetting\n",
    "workflow test model imports",
)
s = replace_once(
    s,
    "        UnitAssignment.objects.create(\n            membership=cls.membership,\n            unit=cls.secretariat_unit,\n            role=UnitAssignment.Role.STAFF,\n            is_primary=True,\n            is_active=True,\n        )\n",
    "        UnitAssignment.objects.create(\n            membership=cls.membership,\n            unit=cls.secretariat_unit,\n            role=UnitAssignment.Role.STAFF,\n            is_primary=True,\n            is_active=True,\n        )\n        OnlineRequestReceptionSetting.objects.create(association=cls.association, receptionist=cls.staff_user)\n",
    "workflow test reception setting",
)
s = replace_once(
    s,
    "        self.assertEqual(online_request.member_profile_id, self.member_profile.pk)\n",
    "        self.assertEqual(online_request.member_profile_id, self.member_profile.pk)\n        self.assertEqual(online_request.assigned_to_id, self.staff_user.pk)\n        self.assertTrue(online_request.events.filter(event_type=OnlineRequestEvent.Type.ASSIGNED).exists())\n",
    "workflow test automatic assignment assertions",
)
planned[rel] = s

# Notification service tests now expect one recipient, not every Secretariat employee.
rel = "apps/secretariat/test_online_request_notifications.py"
s = read(rel)
s = replace_once(
    s,
    "recipient_query.values_list.return_value.distinct.return_value = [10, 20]\n",
    "recipient_query.values_list.return_value.distinct.return_value = [10]\n",
    "notification recipient fixture",
)
s = replace_once(
    s,
    "        get_or_create.side_effect = [\n            (SimpleNamespace(), True),\n            (SimpleNamespace(), True),\n        ]\n",
    "        get_or_create.return_value = (SimpleNamespace(), True)\n",
    "notification single recipient fixture",
)
s = replace_once(
    s,
    '                association_id=31,\n                reference_code="REQ-1405-001",\n',
    '                association_id=31,\n                assigned_to_id=10,\n                reference_code="REQ-1405-001",\n',
    "submitted event assigned user",
)
s = replace_once(
    s,
    "        self.assertEqual(created, 2)\n",
    "        self.assertEqual(created, 1)\n",
    "notification count assertion",
)
s = replace_once(
    s,
    "        self.assertEqual(get_or_create.call_count, 2)\n",
    '        self.assertEqual(get_or_create.call_count, 1)\n        self.assertEqual(filter_kwargs["membership__user_id"], 10)\n',
    "notification recipient scope assertion",
)
s = replace_once(
    s,
    '                association_id=31,\n                reference_code="REQ-1405-001",\n',
    '                association_id=31,\n                assigned_to_id=10,\n                reference_code="REQ-1405-001",\n',
    "correction event assigned user",
)
s = replace_once(
    s,
    '        first_key = get_or_create.call_args_list[0].kwargs["dedupe_key"]\n        second_key = get_or_create.call_args_list[1].kwargs["dedupe_key"]\n        self.assertIn("event:501", first_key)\n        self.assertNotEqual(first_key, second_key)\n',
    '        first_key = get_or_create.call_args_list[0].kwargs["dedupe_key"]\n        self.assertIn("event:501", first_key)\n        self.assertEqual(get_or_create.call_args_list[0].kwargs["defaults"]["recipient_id"], 10)\n',
    "notification test unique-key assertions",
)
planned[rel] = s

# Display the current assignee to supervisory viewers on the request detail screen.
rel = "apps/secretariat/templates/secretariat/online_request_detail.html"
s = read(rel)
s = replace_once(
    s,
    "{% if online_request.reviewed_by %}",
    '{% if online_request.assigned_to %}<div class="col-md-4"><div class="small text-muted">مسئول فعلی پذیرش</div>{{ online_request.assigned_to.get_full_name|default:online_request.assigned_to.username }}</div>{% endif %}\n        {% if online_request.reviewed_by %}',
    "detail displays current receptionist",
)
planned[rel] = s

# Validate all planned Python files before touching the project.
for rel, content in planned.items():
    if rel.endswith(".py"):
        try:
            compile(content, rel, "exec")
        except SyntaxError as exc:
            raise SystemExit(f"کد تغییر‌یافته در {rel} خطای نحوی دارد: {exc}")

backup_dir = ROOT / "_patch_backups" / f"online_request_reception_{datetime.now():%Y%m%d_%H%M%S}"
backup_dir.mkdir(parents=True, exist_ok=False)
existing_files: set[str] = set()
for rel in planned:
    src = ROOT / rel
    if src.exists():
        existing_files.add(rel)
        dst = backup_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

written: list[str] = []
try:
    for rel, content in planned.items():
        path = ROOT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".patch-tmp")
        temp.write_text(content, encoding="utf-8", newline="")
        temp.replace(path)
        written.append(rel)
except Exception:
    for rel in written:
        if rel in existing_files:
            shutil.copy2(backup_dir / rel, ROOT / rel)
        else:
            (ROOT / rel).unlink(missing_ok=True)
    raise

print("\nPATCH APPLIED SUCCESSFULLY")
print(f"Backup folder: {backup_dir}")
print("Changed files:")
for rel in written:
    print(f" - {rel}")
print("\nNext: run makemigrations, migrate, and the targeted tests.")
