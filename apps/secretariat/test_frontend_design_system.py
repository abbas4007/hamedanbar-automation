from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class FrontendDesignSystemTests(SimpleTestCase):
    """Static integration checks for the shared HMB frontend design system."""

    def read(self, relative):
        path = Path(settings.BASE_DIR) / relative
        self.assertTrue(path.is_file(), f"Missing design-system file: {relative}")
        return path.read_text(encoding="utf-8")

    def test_shared_token_and_component_stylesheets_exist(self):
        tokens = self.read("apps/secretariat/static/secretariat/css/design-tokens.css")
        system = self.read("apps/secretariat/static/secretariat/css/design-system.css")
        self.assertIn("--hmb-navy: #142B49", tokens)
        self.assertIn("--hmb-gold: #D1AE61", tokens)
        notifications = self.read("apps/members/static/members/css/member-notifications.css")
        self.assertIn("var(--hmb-gold-text)", notifications)
        secretariat = self.read("apps/secretariat/static/secretariat/css/secretariat.css")
        self.assertNotIn("linear-gradient(105deg", secretariat)
        self.assertIn("@media (max-width: 575.98px)", system)
        self.assertIn("min-height: 44px", system)
        self.assertIn("font-size: 16px", system)

    def test_all_primary_shells_load_the_shared_styles(self):
        templates = (
            "templates/base.html",
            "apps/secretariat/templates/secretariat/base.html",
            "apps/members/templates/members/lawyer_portal_base.html",
            "apps/accounts/templates/accounts/auth_base.html",
            "apps/accounts/templates/accounts/staff_management_base.html",
        )
        for relative in templates:
            with self.subTest(template=relative):
                source = self.read(relative)
                self.assertIn("secretariat/css/design-tokens.css", source)
                self.assertIn("secretariat/css/design-system.css", source)

    def test_dashboard_primary_actions_are_grouped_without_changing_routes(self):
        dashboard = self.read("apps/secretariat/templates/secretariat/dashboard.html")
        self.assertIn("dashboard-heading-actions", dashboard)
        self.assertIn("secretariat:letter_create", dashboard)
        self.assertIn("secretariat:outgoing_letter_create", dashboard)

    def test_login_and_staff_management_share_local_brand_asset(self):
        for relative in (
            "apps/accounts/templates/accounts/auth_base.html",
            "apps/accounts/templates/accounts/staff_management_base.html",
        ):
            with self.subTest(template=relative):
                source = self.read(relative)
                self.assertIn("secretariat/images/sidebar-crest-v5.png", source)
                self.assertNotIn("https://hamedanbar.ir/static/asset/img/logo.png", source)

    def test_palette_aliases_point_to_canonical_tokens(self):
        checks = {
            "apps/secretariat/static/secretariat/css/secretariat.css": "--brand-navy: var(--hmb-navy)",
            "apps/secretariat/static/secretariat/css/portal-theme.css": "--ui-canvas: var(--hmb-canvas)",
            "apps/members/static/members/css/lawyer-portal.css": "--lawyer-gold: var(--hmb-gold)",
            "apps/secretariat/static/secretariat/css/staff-inbox.css": "--inbox-gold: var(--hmb-gold)",
        }
        for relative, expected in checks.items():
            with self.subTest(stylesheet=relative):
                self.assertIn(expected, self.read(relative))

    def test_employee_and_auth_shells_use_brand_tokens(self):
        auth = self.read("apps/accounts/templates/accounts/auth_base.html")
        staff = self.read("apps/accounts/templates/accounts/staff_management_base.html")
        self.assertIn("--auth-blue: var(--hmb-navy-2)", auth)
        self.assertIn("--bar-blue:var(--hmb-navy-2)", staff)
        self.assertIn('class="auth-shell"', auth)
        self.assertIn('class="staff-management-app"', staff)

    def test_standalone_password_screens_are_branded(self):
        for name in (
            "staff_password_reset_done.html",
            "staff_password_reset_new_password.html",
            "staff_password_reset_request.html",
            "staff_password_reset_verify.html",
        ):
            source = self.read(f"apps/accounts/templates/accounts/{name}")
            self.assertIn("hmb-design-v1", source)
            self.assertIn('class="auth-standalone"', source)
