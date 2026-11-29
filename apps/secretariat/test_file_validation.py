from __future__ import annotations

import hashlib
import io
import zlib
from zipfile import ZIP_DEFLATED, ZipFile

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from .file_validation import validate_uploaded_attachment


MAX_SIZE = 2 * 1024 * 1024


def _pdf_bytes():
    output = bytearray(b"%PDF-1.4\n")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 10 10] /Contents 4 0 R >>",
        b"<< /Length 0 >>\nstream\n\nendstream",
    ]
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode("ascii"))
        output.extend(body)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(b"xref\n0 5\n0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(b"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n")
    output.extend(f"{xref_offset}\n%%EOF\n".encode("ascii"))
    return bytes(output)


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(kind)
    crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
    return len(payload).to_bytes(4, "big") + kind + payload + crc.to_bytes(4, "big")


def _png_bytes():
    ihdr = (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
    image_data = zlib.compress(b"\x00\x10\x20\x30")
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", image_data)
        + _png_chunk(b"IEND", b"")
    )


def _docx_bytes(*, external_relationship=False, unsafe_member=False):
    output = io.BytesIO()
    content_types = (
        b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        b'<Override PartName="/word/document.xml" '
        b'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        b'</Types>'
    )
    document = (
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b'<w:body/></w:document>'
    )
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("word/document.xml", document)
        if external_relationship:
            archive.writestr(
                "word/_rels/document.xml.rels",
                b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                b'<Relationship Id="rId1" Target="https://example.test/x" TargetMode="External" Type="x"/>'
                b'</Relationships>',
            )
        if unsafe_member:
            archive.writestr("word/../outside.xml", b"not extracted")
    return output.getvalue()


class UploadedAttachmentValidationTests(SimpleTestCase):
    def upload(self, name, content):
        return SimpleUploadedFile(name, content, content_type="application/octet-stream")

    def test_valid_pdf_is_accepted_and_hashed(self):
        content = _pdf_bytes()
        result = validate_uploaded_attachment(
            self.upload("notice.pdf", content),
            max_size=MAX_SIZE,
            calculate_sha256=True,
        )
        self.assertEqual(result["content_type"], "application/pdf")
        self.assertEqual(result["size"], len(content))
        self.assertEqual(result["sha256"], hashlib.sha256(content).hexdigest())

    def test_pdf_signature_without_trailer_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_uploaded_attachment(
                self.upload("fake.pdf", b"%PDF-1.7\nnot a complete PDF"),
                max_size=MAX_SIZE,
            )

    def test_valid_png_is_accepted_and_bad_crc_is_rejected(self):
        content = _png_bytes()
        result = validate_uploaded_attachment(self.upload("scan.png", content), max_size=MAX_SIZE)
        self.assertEqual(result["content_type"], "image/png")

        corrupted = bytearray(content)
        corrupted[-13] ^= 0x01  # Last byte of the IDAT chunk CRC, before IEND.
        with self.assertRaises(ValidationError):
            validate_uploaded_attachment(self.upload("bad.png", bytes(corrupted)), max_size=MAX_SIZE)

    def test_png_with_invalid_compressed_payload_is_rejected(self):
        invalid_idat = b"not-zlib-data"
        invalid = (
            b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + bytes([8, 2, 0, 0, 0]))
            + _png_chunk(b"IDAT", invalid_idat)
            + _png_chunk(b"IEND", b"")
        )
        with self.assertRaises(ValidationError):
            validate_uploaded_attachment(self.upload("bad-image.png", invalid), max_size=MAX_SIZE)

    def test_valid_docx_is_accepted(self):
        result = validate_uploaded_attachment(
            self.upload("request.docx", _docx_bytes()),
            max_size=MAX_SIZE,
        )
        self.assertEqual(
            result["content_type"],
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def test_office_external_relationship_and_unsafe_zip_path_are_rejected(self):
        for content in (_docx_bytes(external_relationship=True), _docx_bytes(unsafe_member=True)):
            with self.subTest(content_length=len(content)):
                with self.assertRaises(ValidationError):
                    validate_uploaded_attachment(
                        self.upload("bad.docx", content),
                        max_size=MAX_SIZE,
                    )

    def test_extension_mismatch_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_uploaded_attachment(
                self.upload("document.pdf", b"PK\x03\x04not a PDF"),
                max_size=MAX_SIZE,
            )

    def test_actual_size_must_match_declared_size(self):
        uploaded = self.upload("notice.pdf", _pdf_bytes())
        uploaded.size += 1
        with self.assertRaises(ValidationError):
            validate_uploaded_attachment(uploaded, max_size=MAX_SIZE)

    def test_file_larger_than_configured_limit_is_rejected(self):
        content = _pdf_bytes()
        with self.assertRaises(ValidationError):
            validate_uploaded_attachment(
                self.upload("too-large.pdf", content),
                max_size=len(content) - 1,
            )

    def test_invalid_filename_control_character_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_uploaded_attachment(
                self.upload("bad\x00name.pdf", _pdf_bytes()),
                max_size=MAX_SIZE,
            )
