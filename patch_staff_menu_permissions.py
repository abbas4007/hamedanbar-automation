from __future__ import annotations

import ast
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path.cwd()
if not (ROOT / "manage.py").is_file():
    raise SystemExit("این اسکریپت را از ریشه پروژه، کنار manage.py اجرا کنید.")

BASE = ROOT / "apps/secretariat/templates/secretariat/base.html"
REQUEST_VIEWS = ROOT / "apps/secretariat/online_request_views.py"
NEW_ACCESS = ROOT / "apps/secretariat/access.py"
NEW_TAGS = ROOT / "apps/secretariat/templatetags/secretariat_access_tags.py"
NEW_TESTS = ROOT / "apps/secretariat/test_online_request_menu_access.py"

NEW_ACCESS_SOURCE = '''"""Access rules shared by the Secretariat navigation and request views."""
from __future__ import annotations

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from django.db.models import F

from apps.members.models import MemberProfile
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.leadership_permissions import active_association_leadership
from apps.organizations.models import StaffMembership, UnitAssignment


def active_staff_assignments(user):
    """Return the user's current assignments to active organizational units."""
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return UnitAssignment.objects.none()
    if MemberProfile.objects.filter(user_id=user.pk).exists():
        return UnitAssignment.objects.none()
    if not user.groups.filter(
        name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
    ).exists():
        return UnitAssignment.objects.none()

    return UnitAssignment.objects.filter(
        membership__user_id=user.pk,
        membership__status=StaffMembership.Status.ACTIVE,
        membership__ended_at__isnull=True,
        membership__association__is_active=True,
        membership__association_id=F("unit__association_id"),
        membership__user__is_active=True,
        is_active=True,
        ended_at__isnull=True,
        unit__is_active=True,
        unit__association__is_active=True,
    ).select_related("unit", "unit__association", "membership")


def active_secretariat_assignments(user):
    """Return Secretariat assignments that are allowed to process lawyer requests.

    The association-wide Internal Manager role is intentionally excluded from
    the general lawyer-request queue. That role can inspect only workflow items
    currently assigned to it through the workflow runtime.
    """
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return UnitAssignment.objects.none()
    assignments = active_staff_assignments(user).filter(
        unit__code__iexact="secretariat"
    )
    internal_manager_association_ids = active_association_leadership(user).filter(
        role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER
    ).values_list("association_id", flat=True)
    return assignments.exclude(
        unit__association_id__in=internal_manager_association_ids
    )


def can_access_online_requests(user) -> bool:
    """Whether this user may access the general lawyer-request queue."""
    return active_secretariat_assignments(user).exists()
'''

NEW_TAGS_SOURCE = '''"""Template filters for staff navigation visibility."""
from django import template

from apps.secretariat.access import (
    active_staff_assignments,
    can_access_online_requests as user_can_access_online_requests,
)

register = template.Library()


@register.filter
def has_active_unit_assignment(user):
    """Show unit inbox and registers only when the user has an active unit."""
    return active_staff_assignments(user).exists()


@register.filter
def can_access_online_requests(user):
    """Show the lawyer-request menu only to authorized Secretariat staff."""
    return user_can_access_online_requests(user)
'''

NEW_TESTS_SOURCE = '''from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)

User = get_user_model()


class StaffMenuAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.association = Association.objects.create(
            name="کانون آزمون دسترسی منو",
            code="MENU-ACCESS-TEST",
        )
        cls.secretariat = OrganizationalUnit.objects.create(
            association=cls.association,
            name="دبیرخانه",
            code="secretariat",
        )
        cls.employee_group, _ = Group.objects.get_or_create(
            name=EMPLOYEES_GROUP_NAME
        )
        cls.manager_group, _ = Group.objects.get_or_create(
            name=MANAGERS_GROUP_NAME
        )

        cls.internal_manager = User.objects.create_user(
            username="menu-internal-manager",
            password="test-password",
        )
        cls.internal_manager.groups.add(cls.manager_group)
        cls.internal_manager_membership = StaffMembership.objects.create(
            user=cls.internal_manager,
            association=cls.association,
            status=StaffMembership.Status.ACTIVE,
        )
        AssociationLeadershipAssignment.objects.create(
            association=cls.association,
            membership=cls.internal_manager_membership,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        )

        cls.secretariat_staff = User.objects.create_user(
            username="menu-secretariat-staff",
            password="test-password",
        )
        cls.secretariat_staff.groups.add(cls.employee_group)
        cls.secretariat_membership = StaffMembership.objects.create(
            user=cls.secretariat_staff,
            association=cls.association,
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=cls.secretariat_membership,
            unit=cls.secretariat,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )

    def assert_lawyer_request_views_denied(self):
        for route_name in (
            "online_request_list",
            "online_request_dashboard",
            "online_request_export",
            "online_request_notifications",
        ):
            with self.subTest(route_name=route_name):
                response = self.client.get(reverse(f"secretariat:{route_name}"))
                self.assertEqual(response.status_code, 403)

    def test_internal_manager_sees_workflow_menu_but_not_unit_or_lawyer_request_menus(self):
        self.client.force_login(self.internal_manager)
        response = self.client.get(reverse("secretariat:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "میز کار")
        self.assertContains(response, "وظایف گردش کار")
        self.assertNotContains(response, "کارتابل نامه‌ها")
        self.assertNotContains(response, "دفتر نامه‌های وارده")
        self.assertNotContains(response, "دفتر نامه‌های صادره")
        self.assertNotContains(response, "درخواست‌های وکلا")
        self.assertNotContains(response, "اعلان‌های دبیرخانه")
        self.assertEqual(
            self.client.get(reverse("secretariat:workflow_my_tasks")).status_code,
            200,
        )

        self.assert_lawyer_request_views_denied()

    def test_internal_manager_is_denied_even_if_secretariat_unit_assignment_exists(self):
        UnitAssignment.objects.create(
            membership=self.internal_manager_membership,
            unit=self.secretariat,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )
        self.client.force_login(self.internal_manager)

        dashboard = self.client.get(reverse("secretariat:dashboard"))
        self.assertEqual(dashboard.status_code, 200)
        self.assertNotContains(dashboard, "درخواست‌های وکلا")
        self.assertNotContains(dashboard, "اعلان‌های دبیرخانه")
        self.assert_lawyer_request_views_denied()

    def test_secretariat_staff_sees_and_can_open_lawyer_request_menu(self):
        self.client.force_login(self.secretariat_staff)
        dashboard = self.client.get(reverse("secretariat:dashboard"))

        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "کارتابل نامه‌ها")
        self.assertContains(dashboard, "دفتر نامه‌های وارده")
        self.assertContains(dashboard, "دفتر نامه‌های صادره")
        self.assertContains(dashboard, "درخواست‌های وکلا")
        self.assertContains(dashboard, "اعلان‌های دبیرخانه")
        self.assertEqual(
            self.client.get(reverse("secretariat:online_request_list")).status_code,
            200,
        )
'''


def read_source(path: Path) -> tuple[str, str, bool]:
    raw = path.read_bytes()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    newline = "\r\n" if b"\r\n" in raw else "\n"
    return text.replace("\r\n", "\n").replace("\r", "\n"), newline, has_bom


def encode_source(text: str, newline: str, has_bom: bool) -> bytes:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    payload = normalized.replace("\n", newline).encode("utf-8")
    return (b"\xef\xbb\xbf" + payload) if has_bom else payload


def replace_once(source: str, old: str, new: str, label: str) -> str:
    count = source.count(old)
    if count != 1:
        raise RuntimeError(f"بخش مورد انتظار «{label}» باید دقیقاً یک بار باشد؛ تعداد فعلی: {count}.")
    return source.replace(old, new, 1)


def patch_request_views(source: str) -> str:
    old_import = "from .views import _active_assignments, _require_active_staff"
    new_import = "from .views import _require_active_staff\nfrom .access import active_secretariat_assignments"
    if new_import not in source:
        source = replace_once(source, old_import, new_import, "واردکردن helper دسترسی")

    old_query = '_active_assignments(user).filter(unit__code__iexact = "secretariat")'
    if "assignments = active_secretariat_assignments(user)" not in source:
        source = replace_once(
            source,
            old_query,
            "active_secretariat_assignments(user)",
            "محدودسازی درخواست‌ها به انتساب فعال دبیرخانه",
        )
    ast.parse(source)
    return source


def patch_base_template(source: str) -> str:
    source = replace_once(
        source,
        "{% load staff_management_tags %}",
        "{% load staff_management_tags secretariat_access_tags %}",
        "بارگذاری فیلترهای دسترسی منو",
    ) if "{% load staff_management_tags secretariat_access_tags %}" not in source else source

    workflow_block = '''            <a class="sidebar-link {% if request.resolver_match.url_name == 'workflow_my_tasks' or request.resolver_match.url_name == 'workflow_delivery_action' %}active{% endif %}"
               href="{% url 'secretariat:workflow_my_tasks' %}"
               {% if request.resolver_match.url_name == 'workflow_my_tasks' or request.resolver_match.url_name == 'workflow_delivery_action' %}aria-current="page"{% endif %}>
                <span class="sidebar-link-icon" aria-hidden="true">↻</span>
                <span>وظایف گردش کار</span>
            </a>
'''
    if "وظایف گردش کار" not in source:
        dashboard_end = '''            <a class="sidebar-link {% if request.resolver_match.url_name == 'dashboard' %}active{% endif %}"
               href="{% url 'secretariat:dashboard' %}"
               {% if request.resolver_match.url_name == 'dashboard' %}aria-current="page"{% endif %}>
                <span class="sidebar-link-icon" aria-hidden="true">⌂</span>
                <span>میز کار</span>
            </a>
'''
        source = replace_once(
            source,
            dashboard_end,
            dashboard_end + workflow_block,
            "افزودن منوی وظایف گردش کار شخصی",
        )

    notification_open = '                    <div class="dropdown secretariat-notification-menu">'
    notification_pos = source.find(notification_open)
    if notification_pos < 0:
        raise RuntimeError("منوی اعلان‌های دبیرخانه در base.html پیدا نشد.")
    theme_pos = source.find('<button class="theme-toggle"', notification_pos)
    close_pos = source.rfind('</div>', notification_pos, theme_pos)
    if theme_pos < 0 or close_pos < 0:
        raise RuntimeError("پایان منوی اعلان‌های دبیرخانه پیدا نشد؛ base.html تغییر نکرد.")
    close_end = close_pos + len('</div>')
    prefix = '                    {% if request.user|can_access_online_requests %}\n'
    before_open = source[max(0, notification_pos - len(prefix) - 20):notification_pos]
    if not before_open.endswith(prefix):
        source = (
            source[:notification_pos]
            + prefix
            + source[notification_pos:close_end]
            + '\n                    {% endif %}'
            + source[close_end:]
        )

    if "{% if request.user|has_active_unit_assignment %}" not in source:
        inbox_marker = '            <a class="sidebar-link '
        inbox_href = 'href="{% url \'secretariat:inbox\' %}"'
        inbox_pos = source.find(inbox_href)
        if inbox_pos < 0:
            raise RuntimeError("نشانی کارتابل در base.html پیدا نشد.")
        block_start = source.rfind('            <a class="sidebar-link ', 0, inbox_pos)
        if block_start < 0:
            raise RuntimeError("آغاز لینک کارتابل در base.html پیدا نشد.")

        request_href = 'href="{% url \'secretariat:online_request_list\' %}"'
        request_pos = source.find(request_href, inbox_pos)
        if request_pos < 0:
            raise RuntimeError("نشانی درخواست‌های وکلا در base.html پیدا نشد.")
        request_start = source.rfind('            <a class="sidebar-link ', 0, request_pos)
        if request_start < 0:
            raise RuntimeError("آغاز لینک درخواست‌های وکلا در base.html پیدا نشد.")
        request_end_tag = source.find("</a>", request_pos)
        if request_end_tag < 0:
            raise RuntimeError("پایان لینک درخواست‌های وکلا در base.html پیدا نشد.")
        request_end = request_end_tag + len("</a>")

        unit_links = source[block_start:request_start].rstrip("\n")
        request_link = source[request_start:request_end]
        wrapped_unit_links = (
            "{% if request.user|has_active_unit_assignment %}\n"
            + unit_links
            + "\n{% endif %}\n"
        )
        wrapped_request_link = (
            "{% if request.user|can_access_online_requests %}\n"
            + request_link
            + "\n{% endif %}"
        )
        source = source[:block_start] + wrapped_unit_links + wrapped_request_link + source[request_end:]
    elif "{% if request.user|can_access_online_requests %}" not in source:
        raise RuntimeError("شرط دسترسی به منوی درخواست‌ها ناقص است؛ base.html تغییر نکرد.")

    return source


def compile_python(path: Path, source: str) -> None:
    ast.parse(source, filename=str(path))


def main() -> int:
    required = [BASE, REQUEST_VIEWS]
    for path in required:
        if not path.is_file():
            raise RuntimeError(f"فایل موردنیاز پیدا نشد: {path.relative_to(ROOT)}")

    for path in (NEW_ACCESS, NEW_TAGS, NEW_TESTS):
        if path.exists():
            expected = {
                NEW_ACCESS: NEW_ACCESS_SOURCE,
                NEW_TAGS: NEW_TAGS_SOURCE,
                NEW_TESTS: NEW_TESTS_SOURCE,
            }[path]
            existing, _, _ = read_source(path)
            if existing.strip() != expected.strip():
                raise RuntimeError(
                    f"فایل جدید از قبل با محتوای متفاوت وجود دارد؛ برای جلوگیری از overwrite متوقف شد: {path.relative_to(ROOT)}"
                )

    changes: dict[Path, bytes] = {}
    for path, patcher in ((BASE, patch_base_template), (REQUEST_VIEWS, patch_request_views)):
        original, newline, bom = read_source(path)
        updated = patcher(original)
        if updated != original:
            changes[path] = encode_source(updated, newline, bom)

    new_files = {
        NEW_ACCESS: NEW_ACCESS_SOURCE,
        NEW_TAGS: NEW_TAGS_SOURCE,
        NEW_TESTS: NEW_TESTS_SOURCE,
    }
    for path, content in new_files.items():
        if not path.exists():
            changes[path] = content.encode("utf-8")

    for path, payload in changes.items():
        if path.suffix == ".py":
            compile_python(path, payload.decode("utf-8-sig"))

    if not changes:
        print("اصلاحات از قبل اعمال شده‌اند؛ هیچ فایلی تغییر نکرد.")
        return 0

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = ROOT.parent / f"{ROOT.name}_patch_backups" / f"staff_menu_access_{stamp}"
    originals = {path: path.read_bytes() for path in changes if path.exists()}
    try:
        if originals:
            backup_dir.mkdir(parents=True, exist_ok=True)
            for path, raw in originals.items():
                backup_path = backup_dir / path.relative_to(ROOT)
                backup_path.parent.mkdir(parents=True, exist_ok=True)
                backup_path.write_bytes(raw)
        written: list[Path] = []
        for path, payload in changes.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_name(path.name + ".staff-menu.tmp")
            temp.write_bytes(payload)
            temp.replace(path)
            written.append(path)
    except Exception:
        for path, raw in originals.items():
            path.write_bytes(raw)
        for path in changes:
            if path not in originals and path.exists():
                path.unlink()
        raise

    print("اصلاحات انجام شد:")
    for path in changes:
        print(f"  - {path.relative_to(ROOT)}")
    if originals:
        print(f"پشتیبان فایل‌های قبلی: {backup_dir}")
    print("مهاجرت دیتابیس لازم نیست.")
    print("ابتدا تست اختصاصی را اجرا کنید: python manage.py test apps.secretariat.test_online_request_menu_access")
    print("سپس کل تست‌ها: python manage.py test")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"PATCH FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1)
