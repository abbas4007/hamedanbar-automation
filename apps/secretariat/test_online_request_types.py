from django.test import TestCase
import base64
import struct
import zlib

from django.test import SimpleTestCase

from apps.members.online_request_forms import OnlineRequestSubmissionForm
from apps.secretariat.models import OnlineRequest


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + chunk_type
        + data
        + struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
    )


def _valid_signature_data() -> str:
    width, height = 200, 60
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    raw_pixels = b"".join(b"\x00" + (b"\xff\xff\xff\xff" * width) for _ in range(height))
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(raw_pixels))
        + _png_chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


class OnlineRequestTypeFormTests(TestCase):
    def _valid_data(self):
        return {
            "subject": "درخواست تمدید پروانه",
            "body_html": "<p>لطفاً درخواست بررسی شود.</p>",
            "signature_data": _valid_signature_data(),
        }

    def test_request_type_is_required_for_new_submissions(self):
        form = OnlineRequestSubmissionForm(data=self._valid_data())

        self.assertFalse(form.is_valid())
        self.assertIn("request_type", form.errors)

    def test_valid_request_type_is_accepted(self):
        data = self._valid_data()
        data["request_type"] = OnlineRequest.RequestType.LICENSE_RENEWAL
        form = OnlineRequestSubmissionForm(data=data)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.cleaned_data["request_type"],
            OnlineRequest.RequestType.LICENSE_RENEWAL,
        )

    def test_request_type_choices_match_model_choices(self):
        field_choices = list(OnlineRequestSubmissionForm().fields["request_type"].choices)
        self.assertEqual(field_choices[1:], list(OnlineRequest.RequestType.choices))

    def test_existing_request_rows_keep_safe_default(self):
        field = OnlineRequest._meta.get_field("request_type")
        self.assertEqual(field.default, OnlineRequest.RequestType.OTHER)
        self.assertTrue(field.db_index)

    def test_all_legacy_service_types_are_present(self):
        values = set(OnlineRequest.RequestType.values)
        self.assertTrue(
            {
                "internship_license",
                "supervisor",
                "license_renewal",
                "exam",
                "transfer",
                "suspension",
                "legal_aid",
                "complaint",
                "election",
                "certificate",
                "other",
            }.issubset(values)
        )
