from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .managers import EMPLOYEES_GROUP_NAME, LAWYERS_GROUP_NAME, MANAGERS_GROUP_NAME

User = get_user_model()
STRONG_PASSWORD = "Staff-Portal-Password-879!"


class StaffAccountManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_account_groups", stdout=StringIO())

        cls.manager = User.objects.create_user(
            username="unit.manager",
            password=STRONG_PASSWORD,
            first_name="مدیر",
            last_name="آزمایشی",
        )
        cls.manager.groups.add(Group.objects.get(name=MANAGERS_GROUP_NAME))

        cls.employee = User.objects.create_user(
            username="unit.employee",
            password=STRONG_PASSWORD,
            first_name="کارمند",
            last_name="آزمایشی",
        )
        cls.employee.groups.add(Group.objects.get(name=EMPLOYEES_GROUP_NAME))

        cls.lawyer = User.objects.create_lawyer(
            mobile="09120000111",
            first_name="وکیل",
            last_name="آزمایشی",
        )

        cls.superuser = User.objects.create_superuser(
            username="root.manager",
            password=STRONG_PASSWORD,
        )

    def login_as(self, user):
        self.client.force_login(user)

    def test_manager_can_open_staff_list_but_lawyers_are_not_listed(self):
        self.login_as(self.manager)
        response = self.client.get(reverse("accounts:staff_users"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.employee.username)
        self.assertNotContains(response, self.lawyer.username)
        self.assertNotContains(response, self.superuser.username)

    def test_employee_cannot_access_staff_management(self):
        self.login_as(self.employee)
        response = self.client.get(reverse("accounts:staff_users"))
        self.assertEqual(response.status_code, 403)

    def test_manager_can_create_employee_without_admin_flags(self):
        self.login_as(self.manager)
        response = self.client.post(
            reverse("accounts:staff_user_create"),
            {
                "username": "new.employee",
                "first_name": "کارمند",
                "last_name": "جدید",
                "mobile": "",
                "email": "",
                "role": EMPLOYEES_GROUP_NAME,
                "password1": STRONG_PASSWORD,
                "password2": STRONG_PASSWORD,
            },
        )

        self.assertRedirects(response, reverse("accounts:staff_users"))
        created = User.objects.get(username="new.employee")
        self.assertTrue(created.groups.filter(name=EMPLOYEES_GROUP_NAME).exists())
        self.assertFalse(created.is_staff)
        self.assertFalse(created.is_superuser)
        self.assertTrue(created.check_password(STRONG_PASSWORD))
        self.assertIsNone(created.mobile)

    def test_manager_cannot_assign_manager_role(self):
        self.login_as(self.manager)
        response = self.client.post(
            reverse("accounts:staff_user_create"),
            {
                "username": "attempt.manager",
                "first_name": "کاربر",
                "last_name": "غیرمجاز",
                "role": MANAGERS_GROUP_NAME,
                "password1": STRONG_PASSWORD,
                "password2": STRONG_PASSWORD,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="attempt.manager").exists())

    def test_superuser_can_create_manager_account(self):
        self.login_as(self.superuser)
        response = self.client.post(
            reverse("accounts:staff_user_create"),
            {
                "username": "new.manager",
                "first_name": "مدیر",
                "last_name": "جدید",
                "role": MANAGERS_GROUP_NAME,
                "password1": STRONG_PASSWORD,
                "password2": STRONG_PASSWORD,
            },
        )

        self.assertRedirects(response, reverse("accounts:staff_users"))
        created = User.objects.get(username="new.manager")
        self.assertTrue(created.groups.filter(name=MANAGERS_GROUP_NAME).exists())
        self.assertFalse(created.is_staff)
        self.assertFalse(created.is_superuser)

    def test_manager_cannot_edit_peer_manager(self):
        peer_manager = User.objects.create_user(
            username="peer.manager",
            password=STRONG_PASSWORD,
        )
        peer_manager.groups.add(Group.objects.get(name=MANAGERS_GROUP_NAME))
        self.login_as(self.manager)

        response = self.client.get(
            reverse("accounts:staff_user_update", args=[peer_manager.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_edit_without_new_password_preserves_existing_password(self):
        self.login_as(self.manager)
        response = self.client.post(
            reverse("accounts:staff_user_update", args=[self.employee.pk]),
            {
                "username": self.employee.username,
                "first_name": "نام اصلاح‌شده",
                "last_name": "آزمایشی",
                "mobile": "",
                "email": "",
                "role": EMPLOYEES_GROUP_NAME,
                "password1": "",
                "password2": "",
            },
        )

        self.assertRedirects(response, reverse("accounts:staff_users"))
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.first_name, "نام اصلاح‌شده")
        self.assertTrue(self.employee.check_password(STRONG_PASSWORD))

    def test_manager_cannot_manage_django_admin_staff_account(self):
        admin_staff = User.objects.create_user(
            username="legacy.admin.staff",
            password=STRONG_PASSWORD,
            is_staff=True,
        )
        admin_staff.groups.add(Group.objects.get(name=EMPLOYEES_GROUP_NAME))
        self.login_as(self.manager)

        response = self.client.get(
            reverse("accounts:staff_user_update", args=[admin_staff.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_manager_can_deactivate_employee_but_not_self(self):
        self.login_as(self.manager)
        response = self.client.post(
            reverse("accounts:staff_user_toggle_active", args=[self.employee.pk])
        )
        self.assertRedirects(response, reverse("accounts:staff_users"))
        self.employee.refresh_from_db()
        self.assertFalse(self.employee.is_active)

        self_response = self.client.post(
            reverse("accounts:staff_user_toggle_active", args=[self.manager.pk])
        )
        self.assertEqual(self_response.status_code, 404)
        self.manager.refresh_from_db()
        self.assertTrue(self.manager.is_active)

    def test_setup_account_groups_is_idempotent(self):
        call_command("setup_account_groups", stdout=StringIO())
        self.assertEqual(Group.objects.filter(name=LAWYERS_GROUP_NAME).count(), 1)
        self.assertEqual(Group.objects.filter(name=EMPLOYEES_GROUP_NAME).count(), 1)
        self.assertEqual(Group.objects.filter(name=MANAGERS_GROUP_NAME).count(), 1)
