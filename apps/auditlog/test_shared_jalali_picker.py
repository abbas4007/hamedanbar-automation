from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class SharedJalaliDatePickerIntegrationTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.base_dir = Path(settings.BASE_DIR)

    def read_project_file(self, relative_path):
        path = self.base_dir / relative_path
        self.assertTrue(path.is_file(), f"Missing project file: {relative_path}")
        return path.read_text(encoding="utf-8")

    def test_shared_picker_assets_exist(self):
        js = self.read_project_file("apps/secretariat/static/secretariat/js/jalali-datepicker-init.js")
        css = self.read_project_file("apps/secretariat/static/secretariat/css/jalali-datepicker.css")
        self.assertIn("jalaliDatepicker.startWatch", js)
        self.assertIn(".jdp-container", css)

    def test_secretariat_uses_the_shared_assets(self):
        source = self.read_project_file("apps/secretariat/templates/secretariat/base.html")
        self.assertIn("{% static 'secretariat/js/jalali-datepicker-init.js' %}", source)
        self.assertIn("{% static 'secretariat/css/jalali-datepicker.css' %}", source)

    def test_audit_date_filters_use_the_project_owned_jalali_picker(self):
        import re

        source = self.read_project_file("apps/auditlog/templates/auditlog/event_list.html")
        js = self.read_project_file("apps/secretariat/static/secretariat/js/jalali-datepicker-init.js")
        self.assertIn("form.intake-form input.jalali-date-input", js)
        self.assertRegex(source, r'<form\b[^>]*class="[^"]*\bintake-form\b[^"]*"')
        self.assertIn('id="date_from"', source)
        self.assertIn('id="date_to"', source)
        for input_id in ("date_from", "date_to"):
            match = re.search(r'<input\b(?=[^>]*\bid="' + input_id + r'")[^>]*>', source)
            self.assertIsNotNone(match, f"Missing input {input_id}")
            self.assertIn("jalali-date-input", match.group(0))
            self.assertNotIn("data-jdp", match.group(0))
        self.assertNotIn("@majidh1/jalalidatepicker", source)
        self.assertIn("{% static 'secretariat/js/jalali-datepicker-init.js' %}", source)
        self.assertIn("{% static 'secretariat/css/jalali-datepicker.css' %}", source)

    def test_audit_pages_load_the_site_vazirmatn_font(self) :
        font_css = self.read_project_file(
            "apps/secretariat/static/secretariat/css/local-fonts.css"
        )

        self.assertIn("@font-face", font_css)
        self.assertIn("Vazirmatn-Variable.woff2", font_css)

        for relative_path in (
                "apps/auditlog/templates/auditlog/event_list.html",
                "apps/auditlog/templates/auditlog/event_detail.html",
        ) :
            source = self.read_project_file(relative_path)

            self.assertIn(
                "{% static 'secretariat/css/local-fonts.css' %}",
                source,
            )
            self.assertNotIn("fonts.googleapis.com", source)
            self.assertIn(
                "--font: 'Vazirmatn', Tahoma, sans-serif;",
                source,
            )