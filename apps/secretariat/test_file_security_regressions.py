from __future__ import annotations

import io
import stat
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from .file_validation import validate_uploaded_attachment

MAX_SIZE = 10 * 1024 * 1024


def _office_archive(suffix=".docx", *, primary_xml=None, extra_members=None):
    output = io.BytesIO()
    if suffix == ".docx":
        main_name = "word/document.xml"
        main_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
        default_xml = (
            b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            b'<w:body/></w:document>'
        )
    else:
        main_name = "xl/workbook.xml"
        main_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
        default_xml = (
            b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            b'<sheets/></workbook>'
        )

    content_types = (
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        f'<Override PartName="/{main_name}" ContentType="{main_type}"/>'
        "</Types>"
    ).encode("utf-8")
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr(main_name, primary_xml if primary_xml is not None else default_xml)
        for name, value in extra_members or []:
            if isinstance(value, ZipInfo):
                archive.writestr(value, b"symlink-target")
            else:
                archive.writestr(name, value)
    return output.getvalue()


class HostileUploadRegressionTests(SimpleTestCase):
    def upload(self, name, data, content_type="application/octet-stream"):
        return SimpleUploadedFile(name, data, content_type=content_type)

    def assert_rejected(self, filename, content):
        with self.assertRaises(ValidationError):
            validate_uploaded_attachment(
                self.upload(filename, content),
                max_size=MAX_SIZE,
            )

    def test_html_and_windows_executable_disguised_as_allowed_images_are_rejected(self):
        self.assert_rejected("payload.jpg", b"<html><script>alert(1)</script></html>")
        self.assert_rejected("payload.png", b"MZ\x90\x00this is not a PNG")

    def test_macro_enabled_office_package_is_rejected(self):
        package = _office_archive(
            ".docx",
            extra_members=[("word/vbaProject.bin", b"macro payload")],
        )
        self.assert_rejected("macro.docx", package)

    def test_embedded_active_content_office_package_is_rejected(self):
        package = _office_archive(
            ".docx",
            extra_members=[("word/embeddings/oleObject1.bin", b"embedded object")],
        )
        self.assert_rejected("embedded.docx", package)

    def test_office_xml_with_dtd_or_entity_declaration_is_rejected(self):
        hostile_xml = (
            b'<?xml version="1.0"?>'
            b'<!DOCTYPE document [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
            b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            b'<w:body>&x;</w:body></w:document>'
        )
        self.assert_rejected("entity.docx", _office_archive(".docx", primary_xml=hostile_xml))

    def test_duplicate_zip_member_names_are_rejected(self):
        package = _office_archive(
            ".docx",
            extra_members=[("word/document.xml", b"<duplicate/>")],
        )
        self.assert_rejected("duplicate.docx", package)

    def test_zip_symlink_member_is_rejected(self):
        symlink = ZipInfo("word/media/link.bin")
        symlink.create_system = 3
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        package = _office_archive(".docx", extra_members=[("", symlink)])
        self.assert_rejected("symlink.docx", package)

    def test_xlsx_extension_requires_valid_xlsx_workbook_structure(self):
        docx = _office_archive(".docx")
        self.assert_rejected("renamed.xlsx", docx)

    def test_macro_enabled_extension_is_not_allowlisted(self):
        self.assert_rejected("book.xlsm", _office_archive(".xlsx"))

    def test_extremely_high_office_compression_ratio_is_rejected(self):
        # 4 MiB of repeated bytes normally compresses far beyond the configured
        # 1000:1 ratio; the fixture stays small enough for a routine unit test.
        payload = b"A" * (4 * 1024 * 1024)
        package = _office_archive(
            ".docx",
            extra_members=[("word/media/repetitive.bin", payload)],
        )
        self.assert_rejected("ratio.docx", package)
