from django.test import SimpleTestCase

from apps.secretariat.templatetags.rich_text_tags import sanitize_rich_html_filter


class LawyerDeliveryTemplateSafetyTests(SimpleTestCase):
    def test_legacy_letter_body_is_sanitized_at_render_time(self):
        legacy_body = (
            '<p onclick="alert(1)"><strong>متن مجاز</strong>'
            '<img src=x onerror="alert(2)">'
            '<script>alert(3)</script>'
            '<a href="javascript:alert(4)">لینک</a></p>'
        )

        rendered = str(sanitize_rich_html_filter(legacy_body))
        lowered = rendered.casefold()

        self.assertIn("<strong>متن مجاز</strong>", rendered)
        self.assertNotIn("<script", lowered)
        self.assertNotIn("onerror", lowered)
        self.assertNotIn("onclick", lowered)
        self.assertNotIn("javascript:", lowered)
        self.assertNotIn("<img", lowered)
