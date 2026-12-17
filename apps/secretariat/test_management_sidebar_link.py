from types import SimpleNamespace

from django.template import Context, Template
from django.test import SimpleTestCase

from apps.accounts.templatetags.staff_management_tags import (
    can_access_staff_management_menu,
)


class DummyUser:
    def __init__(self, *, permissions=(), active=True, authenticated=True, superuser=False):
        self.permissions = set(permissions)
        self.is_active = active
        self.is_authenticated = authenticated
        self.is_superuser = superuser

    def has_perm(self, permission):
        return permission in self.permissions


class ManagementSidebarLinkTests(SimpleTestCase):
    def test_manager_with_user_view_permission_can_see_link(self):
        user = DummyUser(permissions={"accounts.view_user"})
        self.assertTrue(can_access_staff_management_menu(user))

    def test_user_with_another_management_permission_can_see_link(self):
        user = DummyUser(permissions={"organizations.view_organizationalunit"})
        self.assertTrue(can_access_staff_management_menu(user))

    def test_superuser_can_see_link(self):
        user = DummyUser(superuser=True)
        self.assertTrue(can_access_staff_management_menu(user))

    def test_regular_user_cannot_see_link(self):
        user = DummyUser()
        self.assertFalse(can_access_staff_management_menu(user))

    def test_inactive_or_anonymous_user_cannot_see_link(self):
        self.assertFalse(can_access_staff_management_menu(DummyUser(active=False)))
        self.assertFalse(can_access_staff_management_menu(DummyUser(authenticated=False)))

    def test_template_filter_renders_link_only_for_authorized_user(self):
        template = Template(
            "{% load staff_management_tags %}"
            "{% if request.user|can_access_staff_management_menu %}"
            "<a>مدیریت یکپارچه</a>{% endif %}"
        )
        allowed = template.render(
            Context({"request": SimpleNamespace(user=DummyUser(permissions={"accounts.view_user"}))})
        )
        denied = template.render(Context({"request": SimpleNamespace(user=DummyUser())}))
        self.assertIn("مدیریت یکپارچه", allowed)
        self.assertNotIn("مدیریت یکپارچه", denied)
