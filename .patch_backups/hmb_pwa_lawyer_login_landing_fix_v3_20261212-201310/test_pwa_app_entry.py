from django.test import Client, SimpleTestCase
from django.urls import reverse


class PWAAppEntryLoginTests(SimpleTestCase):
    def test_anonymous_app_entry_redirects_to_staff_login(self):
        response = Client().get(reverse("pwa_app_entry"))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("accounts:staff_login"))
