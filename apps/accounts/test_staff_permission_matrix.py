from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.members.models import MemberProfile
from .managers import EMPLOYEES_GROUP_NAME, LAWYERS_GROUP_NAME, MANAGERS_GROUP_NAME

User = get_user_model()
PASSWORD = "Permission-Matrix-Test-Password-741!"


class StaffPermissionMatrixTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_account_groups", stdout=StringIO())
        cls.managers = Group.objects.get(name=MANAGERS_GROUP_NAME)
        cls.employees = Group.objects.get(name=EMPLOYEES_GROUP_NAME)
        cls.lawyers = Group.objects.get(name=LAWYERS_GROUP_NAME)

        cls.superuser = User.objects.create_superuser(
            username="permission.root",
            password=PASSWORD,
        )
        cls.manager = User.objects.create_user(
            username="permission.manager",
            password=PASSWORD,
        )
        cls.manager.groups.add(cls.managers)
        cls.employee = User.objects.create_user(
            username="permission.employee",
            password=PASSWORD,
        )
        cls.employee.groups.add(cls.employees)
        cls.lawyer = User.objects.create_lawyer(
            mobile="09120000991",
            first_name="وکیل",
            last_name="آزمایشی",
        )
        cls.lawyer.groups.add(cls.lawyers)

        member_content_type = ContentType.objects.get_for_model(MemberProfile)
        cls.view_member_permission = Permission.objects.get(
            content_type=member_content_type,
            codename="view_memberprofile",
        )
        cls.change_member_permission = Permission.objects.get(
            content_type=member_content_type,
            codename="change_memberprofile",
        )
        user_content_type = ContentType.objects.get_for_model(User)
        cls.protected_user_permission = Permission.objects.get(
            content_type=user_content_type,
            codename=f"change_{User._meta.model_name}",
        )

    def test_only_superuser_can_open_permission_matrix(self):
        for user in (self.manager, self.employee, self.lawyer):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(reverse("accounts:staff_permissions"))
                self.assertEqual(response.status_code, 403)
                self.client.logout()

        self.client.force_login(self.superuser)
        response = self.client.get(reverse("accounts:staff_permissions"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ماتریس دسترسی‌های سازمانی")

    def test_superuser_can_assign_project_model_permission_to_group(self):
        self.client.force_login(self.superuser)
        response = self.client.post(
            reverse("accounts:staff_permissions"),
            {
                "group": EMPLOYEES_GROUP_NAME,
                "permissions": [str(self.view_member_permission.pk)],
            },
        )
        self.assertRedirects(
            response,
            f"{reverse('accounts:staff_permissions')}?group={EMPLOYEES_GROUP_NAME}",
        )
        self.assertTrue(self.employees.permissions.filter(pk=self.view_member_permission.pk).exists())

    def test_permissions_not_in_project_allowlist_are_rejected(self):
        original_manager_permission_ids = set(self.managers.permissions.values_list("pk", flat=True))
        self.client.force_login(self.superuser)
        response = self.client.post(
            reverse("accounts:staff_permissions"),
            {
                "group": MANAGERS_GROUP_NAME,
                "permissions": [str(self.protected_user_permission.pk)],
            },
        )
        self.assertRedirects(
            response,
            f"{reverse('accounts:staff_permissions')}?group={MANAGERS_GROUP_NAME}",
        )
        self.assertEqual(
            set(self.managers.permissions.values_list("pk", flat=True)),
            original_manager_permission_ids,
        )

    def test_saving_matrix_preserves_permissions_outside_matrix(self):
        # Managers receives User permissions from setup_account_groups. These
        # protected permissions are intentionally outside this screen and must
        # remain untouched when app-specific permissions are saved.
        protected_before = set(
            self.managers.permissions.filter(
                content_type__app_label="accounts"
            ).values_list("pk", flat=True)
        )
        self.client.force_login(self.superuser)
        self.client.post(
            reverse("accounts:staff_permissions"),
            {
                "group": MANAGERS_GROUP_NAME,
                "permissions": [str(self.change_member_permission.pk)],
            },
        )
        protected_after = set(
            self.managers.permissions.filter(
                content_type__app_label="accounts"
            ).values_list("pk", flat=True)
        )
        self.assertEqual(protected_before, protected_after)
        self.assertTrue(self.managers.permissions.filter(pk=self.change_member_permission.pk).exists())


    def test_filtered_save_preserves_permissions_outside_current_search(self):
        self.employees.permissions.add(
            self.view_member_permission,
            self.change_member_permission,
        )
        self.client.force_login(self.superuser)
        response = self.client.post(
            reverse("accounts:staff_permissions"),
            {
                "group": EMPLOYEES_GROUP_NAME,
                "q": self.view_member_permission.codename,
                # Simulate unchecking the only visible permission.
            },
        )
        self.assertRedirects(
            response,
            f"{reverse('accounts:staff_permissions')}?group={EMPLOYEES_GROUP_NAME}",
        )
        self.assertFalse(
            self.employees.permissions.filter(pk=self.view_member_permission.pk).exists()
        )
        self.assertTrue(
            self.employees.permissions.filter(pk=self.change_member_permission.pk).exists()
        )

    def test_post_to_permission_matrix_does_not_change_group_membership(self):
        members_before = set(self.employees.user_set.values_list("pk", flat=True))
        self.client.force_login(self.superuser)
        self.client.post(
            reverse("accounts:staff_permissions"),
            {
                "group": EMPLOYEES_GROUP_NAME,
                "permissions": [str(self.view_member_permission.pk)],
            },
        )
        members_after = set(self.employees.user_set.values_list("pk", flat=True))
        self.assertEqual(members_before, members_after)
