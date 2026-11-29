from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, SimpleTestCase, override_settings

from hmdbareblagh.error_views import page_not_found, permission_denied, server_error


class BrandedErrorPageTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_staff_forbidden_page_uses_staff_workspace_link(self):
        request = self.factory.get("/secretariat/online-requests/")
        response = permission_denied(request, PermissionDenied())

        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "دسترسی به این بخش مجاز نیست", status_code=403)
        self.assertContains(response, 'href="/secretariat/"', status_code=403)
        self.assertContains(response, "ERROR 403", status_code=403)

    def test_lawyer_not_found_page_uses_lawyer_portal_link(self):
        request = self.factory.get("/accounts/lawyer/inbox/missing/")
        response = page_not_found(request, Exception("not found"))

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "صفحه موردنظر پیدا نشد", status_code=404)
        self.assertContains(response, 'href="/accounts/dashboard/"', status_code=404)
        self.assertContains(response, "ERROR 404", status_code=404)

    def test_staff_account_paths_use_staff_workspace(self):
        request = self.factory.get("/accounts/staff/permissions/missing/")
        response = page_not_found(request, Exception("not found"))

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, 'href="/secretariat/"', status_code=404)

    def test_general_not_found_page_uses_general_home(self):
        request = self.factory.get("/missing/")
        response = page_not_found(request, Exception("not found"))

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, 'href="/accounts/staff/login/"', status_code=404)

    @override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"])
    def test_root_urlconf_uses_custom_not_found_handler(self):
        response = self.client.get("/this-page-does-not-exist/")

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "صفحه موردنظر پیدا نشد", status_code=404)

    def test_server_error_page_is_safe_and_does_not_show_exception(self):
        request = self.factory.get("/secretariat/")
        response = server_error(request)

        self.assertEqual(response.status_code, 500)
        self.assertContains(response, "در انجام درخواست مشکلی پیش آمد", status_code=500)
        self.assertContains(response, 'href="/secretariat/"', status_code=500)
        self.assertNotContains(response, "Traceback", status_code=500)
