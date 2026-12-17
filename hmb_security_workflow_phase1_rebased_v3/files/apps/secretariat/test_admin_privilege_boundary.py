from django.contrib import admin
from django.test import RequestFactory, TestCase

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from apps.accounts.admin import CustomUserAdmin, OTPCodeAdmin
from apps.accounts.models import OTPCode
from apps.secretariat.admin import LetterAdmin
from apps.secretariat.models import Letter


User = get_user_model()


class DjangoAdminPrivilegeBoundaryTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.staff_manager = User.objects.create_user(
            username="admin-boundary-manager",
            password="Strong-Test-Password-123!",
            is_staff=True,
        )
        self.superuser = User.objects.create_superuser(
            username="admin-boundary-root",
            email="admin-boundary-root@example.test",
            password="Strong-Test-Password-123!",
        )
        # Reproduce the operational Managers group grant. The Admin must
        # remain closed even when the user really has change_user permission.
        managers = Group.objects.create(name="Managers")
        user_content_type = ContentType.objects.get_for_model(User)
        manager_permissions = Permission.objects.filter(
            content_type=user_content_type,
            codename__in=("view_user", "add_user", "change_user"),
        )
        managers.permissions.set(manager_permissions)
        self.staff_manager.groups.add(managers)
        self.user_admin = CustomUserAdmin(User, admin.site)
        self.otp_admin = OTPCodeAdmin(OTPCode, admin.site)
        self.letter_admin = LetterAdmin(Letter, admin.site)

    def _request(self, user):
        request = self.factory.get("/admin/")
        request.user = user
        return request

    def test_operational_manager_cannot_access_user_admin(self):
        request = self._request(self.staff_manager)
        self.assertTrue(self.staff_manager.has_perm("accounts.change_user"))
        self.assertFalse(self.user_admin.has_module_permission(request))
        self.assertFalse(self.user_admin.has_view_permission(request))
        self.assertFalse(self.user_admin.has_add_permission(request))
        self.assertFalse(self.user_admin.has_change_permission(request))
        self.assertFalse(self.user_admin.has_delete_permission(request))

    def test_only_superuser_can_access_sensitive_letter_admin(self):
        manager_request = self._request(self.staff_manager)
        self.assertFalse(self.letter_admin.has_module_permission(manager_request))
        self.assertFalse(self.letter_admin.has_view_permission(manager_request))
        self.assertFalse(self.letter_admin.has_change_permission(manager_request))

        root_request = self._request(self.superuser)
        self.assertTrue(self.letter_admin.has_module_permission(root_request))
        self.assertTrue(self.letter_admin.has_view_permission(root_request))
        self.assertFalse(self.letter_admin.has_change_permission(root_request))
        self.assertFalse(self.letter_admin.has_add_permission(root_request))
        self.assertFalse(self.letter_admin.has_delete_permission(root_request))


    def test_operational_manager_cannot_view_otp_hashes(self):
        request = self._request(self.staff_manager)
        self.assertFalse(self.otp_admin.has_module_permission(request))
        self.assertFalse(self.otp_admin.has_view_permission(request))
        self.assertFalse(self.otp_admin.has_add_permission(request))
        self.assertFalse(self.otp_admin.has_change_permission(request))
        self.assertFalse(self.otp_admin.has_delete_permission(request))

    def test_otp_admin_is_read_only_even_for_superuser(self):
        request = self._request(self.superuser)
        self.assertTrue(self.otp_admin.has_module_permission(request))
        self.assertTrue(self.otp_admin.has_view_permission(request))
        self.assertFalse(self.otp_admin.has_add_permission(request))
        self.assertFalse(self.otp_admin.has_change_permission(request))
        self.assertFalse(self.otp_admin.has_delete_permission(request))
