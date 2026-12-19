from django.test import Client, SimpleTestCase
from django.urls import reverse


class PWAAppEntryLoginTests(SimpleTestCase):
    def test_anonymous_app_entry_redirects_to_lawyer_otp_login(self):
        response = Client().get(reverse("pwa_app_entry"))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("accounts:lawyer_login"))


class PWAInstallExperienceTests(SimpleTestCase):
    def test_lawyer_login_page_contains_visible_onboarding_html(self):
        response = Client().get(reverse("accounts:lawyer_login"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-hmb-install-dialog")
        self.assertContains(response, '<div class="hmb-install-dialog"')
        self.assertContains(response, 'aria-hidden="true"')
        self.assertContains(response, "data-install-dismiss")
        self.assertContains(response, "display:grid")
    def test_shared_install_partial_renders_branded_dialog_and_navigation(self):
        from django.template.loader import render_to_string

        html = render_to_string("partials/pwa_install_experience.html")

        self.assertIn('data-hmb-install-dialog', html)
        self.assertIn('<div class="hmb-install-dialog"', html)
        self.assertIn('aria-modal="true"', html)
        self.assertIn('Add to Home screen', html)
        self.assertIn('در آیفون، صفحه را در Safari باز کنید', html)
        self.assertIn('data-install-help-steps', html)
        self.assertIn('data-history-back', html)
        self.assertIn('data-history-forward', html)
        self.assertIn('install-experience.js?v=8', html)
        self.assertIn('aria-hidden="true"', html)

    def test_all_primary_layouts_include_the_shared_install_experience(self):
        from pathlib import Path
        from django.conf import settings

        layouts = (
            "templates/base.html",
            "apps/accounts/templates/accounts/auth_base.html",
            "apps/accounts/templates/accounts/staff_management_base.html",
            "apps/secretariat/templates/secretariat/base.html",
            "apps/members/templates/members/lawyer_portal_base.html",
        )
        for relative_path in layouts:
            source = (Path(settings.BASE_DIR) / relative_path).read_text(encoding="utf-8")
            self.assertIn('{% include "partials/pwa_install_experience.html" %}', source, relative_path)
            self.assertIn('/pwa/manifest.webmanifest', source, relative_path)
            self.assertIn("install-experience.css' %}?v=8", source, relative_path)

    def test_install_dialog_styles_keep_hidden_state_and_close_control_reliable(self):
        from pathlib import Path
        from django.conf import settings

        source = (
            Path(settings.BASE_DIR)
            / "apps/secretariat/static/secretariat/pwa/install-experience.css"
        ).read_text(encoding="utf-8")

        self.assertIn(".hmb-install-dialog[hidden]{display:none!important}", source)
        self.assertIn(".hmb-install-close", source)


    def test_install_script_keeps_onboarding_manual_and_registers_root_worker(self):
        from pathlib import Path
        from django.conf import settings

        source = (
            Path(settings.BASE_DIR)
            / "apps/secretariat/static/secretariat/pwa/install-experience.js"
        ).read_text(encoding="utf-8")

        self.assertIn('window.addEventListener("beforeinstallprompt"', source)
        self.assertIn('window.__HMB_INSTALL_EXPERIENCE_V8__ = true;', source)
        self.assertNotIn('window.__HMB_INSTALL_EXPERIENCE_V7__ = true;', source)
        self.assertNotIn('(display-mode: standalone)', source)
        self.assertNotIn('panel.open =', source)
        self.assertNotIn('window.__HMB_INSTALL_EXPERIENCE_V3__ = true;', source)
        self.assertIn('openOnboardingWhenReady();', source)
        self.assertIn('const HMB_INSTALL_MANUAL_ONLY_V8 = true;', source)
        self.assertIn('event.stopPropagation();', source)
        self.assertNotIn('open(false)', source)
        self.assertIn('navigator.serviceWorker.register("/service-worker.js"', source)
        self.assertIn('function guide()', source)
        self.assertNotIn('hmb-install-onboarding-shown-v8', source)
        onboarding = source.split('function openOnboardingWhenReady()', 1)[1].split('openOnboardingWhenReady();', 1)[0]
        self.assertIn('panel.hidden = true', onboarding)
        self.assertIn('panel.style.display = "none"', onboarding)
        self.assertNotIn('open(', onboarding)
        before_install_prompt = source.split('window.addEventListener("beforeinstallprompt"', 1)[1].split('window.addEventListener("appinstalled"', 1)[0]
        self.assertNotIn('open(', before_install_prompt)
        self.assertIn('panel.hidden = false', source)
        self.assertIn('panel.style.display = "grid"', source)
        self.assertIn('panel.style.display = "none"', source)
        self.assertIn('target?.closest("[data-install-dismiss]")', source)
