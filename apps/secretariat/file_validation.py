"""Shared validation for private letter and online-request attachments.

The validator ignores browser MIME claims, checks the actual byte count, validates
image/PDF structure, and inspects Office ZIP containers without extracting them.
"""
from __future__ import annotations

import hashlib
import re
import stat
import struct
import unicodedata
import zlib
from pathlib import PurePosixPath
from xml.etree import ElementTree
from zipfile import BadZipFile, LargeZipFile, ZipFile

from django.core.exceptions import ValidationError

from .clamav import scan_uploaded_file


_ALLOWED_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
_MAX_OFFICE_ENTRIES = 2000
_MAX_OFFICE_EXPANDED_SIZE = 200 * 1024 * 1024
_MAX_OFFICE_SINGLE_ENTRY = 50 * 1024 * 1024
_MAX_IMAGE_PIXELS = 40_000_000
_ALLOWED_JOINERS = {"\u200c", "\u200d"}


def _safe_original_name(uploaded_file) -> str:
    raw_name = str(getattr(uploaded_file, "name", "") or "").replace("\\", "/")
    original_name = PurePosixPath(raw_name).name.strip()
    if (
        not original_name
        or original_name in {".", ".."}
        or len(original_name) > 255
        or any(
            unicodedata.category(char) in {"Cc", "Cs"}
            or (unicodedata.category(char) == "Cf" and char not in _ALLOWED_JOINERS)
            for char in original_name
        )
    ):
        raise ValidationError("نام فایل معتبر نیست.")
    return original_name


def _read_exact(stream, length: int) -> bytes:
    value = stream.read(length)
    if len(value) != length:
        raise ValueError("unexpected end of file")
    return value


def _validate_png(stream, max_size: int) -> None:
    stream.seek(0)
    if _read_exact(stream, 8) != b"\x89PNG\r\n\x1a\n":
        raise ValueError("invalid PNG signature")

    seen_ihdr = False
    seen_idat = False
    idat_closed = False
    seen_iend = False
    seen_plte = False
    color_type = None
    bit_depth = None
    chunk_count = 0
    inflater = zlib.decompressobj()
    expected_inflated_size = None
    inflated_size = 0
    color_channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    known_critical_chunks = {b"IHDR", b"PLTE", b"IDAT", b"IEND"}
    while not seen_iend:
        chunk_count += 1
        if chunk_count > 10000:
            raise ValueError("too many PNG chunks")
        length = struct.unpack(">I", _read_exact(stream, 4))[0]
        chunk_type = _read_exact(stream, 4)
        if length > max_size or any(not (65 <= byte <= 90 or 97 <= byte <= 122) for byte in chunk_type):
            raise ValueError("invalid PNG chunk")
        if chunk_type not in known_critical_chunks and 65 <= chunk_type[0] <= 90:
            raise ValueError("unknown critical PNG chunk")
        if not seen_ihdr and chunk_type != b"IHDR":
            raise ValueError("PNG IHDR must be first")
        if chunk_type == b"IHDR":
            if seen_ihdr or length != 13:
                raise ValueError("invalid PNG IHDR")
            ihdr = _read_exact(stream, 13)
            crc = zlib.crc32(chunk_type)
            crc = zlib.crc32(ihdr, crc) & 0xFFFFFFFF
            stored_crc = struct.unpack(">I", _read_exact(stream, 4))[0]
            if crc != stored_crc:
                raise ValueError("PNG IHDR CRC mismatch")
            width, height, bit_depth, color_type, compression, filtering, interlace = struct.unpack(">IIBBBBB", ihdr)
            if (
                width <= 0 or height <= 0 or width * height > _MAX_IMAGE_PIXELS
                or width > 50000 or height > 50000
                or bit_depth not in {1, 2, 4, 8, 16}
                or color_type not in color_channels
                or (color_type == 3 and bit_depth not in {1, 2, 4, 8})
                or (color_type in {2, 4} and bit_depth < 8)
                or compression != 0 or filtering != 0 or interlace not in {0, 1}
            ):
                raise ValueError("invalid PNG dimensions or format")

            # Bound the decompressed image stream. Adam7 has seven passes;
            # compute the exact scanline byte count for each pass so a tiny
            # compressed upload cannot expand into an unbounded payload.
            channels = color_channels[color_type]
            bits_per_pixel = channels * bit_depth
            if interlace == 0:
                row_bytes = (width * bits_per_pixel + 7) // 8
                expected_inflated_size = (row_bytes + 1) * height
            else:
                passes = (
                    (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8),
                    (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2),
                    (0, 1, 1, 2),
                )
                expected_inflated_size = 0
                for x_start, y_start, x_step, y_step in passes:
                    pass_width = max(0, (width - x_start + x_step - 1) // x_step)
                    pass_height = max(0, (height - y_start + y_step - 1) // y_step)
                    if pass_width and pass_height:
                        pass_row_bytes = (pass_width * bits_per_pixel + 7) // 8
                        expected_inflated_size += (pass_row_bytes + 1) * pass_height
            if expected_inflated_size <= 0 or expected_inflated_size > max_size * 16:
                raise ValueError("PNG decompressed image is too large")
            seen_ihdr = True
            continue

        if chunk_type == b"PLTE":
            if seen_plte or seen_idat or length == 0 or length > 768 or length % 3:
                raise ValueError("invalid PNG palette")
            if color_type in {0, 4}:
                raise ValueError("PNG palette is not permitted for this color type")
            if color_type == 3 and length // 3 > (1 << bit_depth):
                raise ValueError("PNG palette exceeds bit depth")
            seen_plte = True
        elif chunk_type == b"IDAT":
            if idat_closed:
                raise ValueError("PNG IDAT chunks must be consecutive")
            seen_idat = True
        elif seen_idat and chunk_type != b"IEND":
            idat_closed = True

        crc = zlib.crc32(chunk_type)
        remaining = length
        while remaining:
            part = _read_exact(stream, min(64 * 1024, remaining))
            crc = zlib.crc32(part, crc)
            if chunk_type == b"IDAT":
                # Drain zlib's unconsumed tail as well as the current piece.
                # One extra output byte detects excess expansion while keeping
                # decompression bounded by the image's declared dimensions.
                pending = part
                while pending:
                    room = expected_inflated_size - inflated_size + 1
                    decoded = inflater.decompress(pending, max(1, min(room, 64 * 1024)))
                    inflated_size += len(decoded)
                    if inflated_size > expected_inflated_size or inflater.unused_data:
                        raise ValueError("PNG decompressed data exceeds image dimensions")
                    pending = inflater.unconsumed_tail
            remaining -= len(part)
        crc &= 0xFFFFFFFF
        stored_crc = struct.unpack(">I", _read_exact(stream, 4))[0]
        if crc != stored_crc:
            raise ValueError("PNG chunk CRC mismatch")
        if chunk_type == b"IEND":
            if length != 0 or not seen_idat:
                raise ValueError("invalid PNG IEND")
            seen_iend = True

    if stream.read(1):
        raise ValueError("trailing data after PNG IEND")
    if color_type == 3 and not seen_plte:
        raise ValueError("indexed PNG has no palette")
    if not inflater.eof or inflater.unused_data or inflated_size != expected_inflated_size:
        raise ValueError("PNG compressed image data is incomplete or invalid")


def _validate_jpeg(stream, max_size: int) -> None:
    stream.seek(0)
    if _read_exact(stream, 2) != b"\xff\xd8":
        raise ValueError("invalid JPEG SOI")

    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    saw_frame = False
    saw_scan = False
    while not saw_scan:
        byte = stream.read(1)
        if not byte:
            raise ValueError("JPEG marker stream ended unexpectedly")
        if byte != b"\xff":
            raise ValueError("invalid JPEG marker alignment")
        marker_byte = _read_exact(stream, 1)
        while marker_byte == b"\xff":
            marker_byte = _read_exact(stream, 1)
        marker = marker_byte[0]
        if marker == 0x00 or marker == 0xD9:
            raise ValueError("invalid JPEG marker before scan")
        if marker == 0xD8 or marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        segment_length = struct.unpack(">H", _read_exact(stream, 2))[0]
        if segment_length < 2 or segment_length - 2 > max_size:
            raise ValueError("invalid JPEG segment length")
        payload = _read_exact(stream, segment_length - 2)
        if marker in sof_markers:
            if len(payload) < 6:
                raise ValueError("invalid JPEG frame header")
            height, width = struct.unpack(">HH", payload[1:5])
            if width <= 0 or height <= 0 or width * height > _MAX_IMAGE_PIXELS:
                raise ValueError("invalid JPEG dimensions")
            saw_frame = True
        if marker == 0xDA:
            if not saw_frame:
                raise ValueError("JPEG scan has no frame header")
            saw_scan = True

    # Entropy-coded scan data must terminate in EOI. Search in bounded chunks.
    previous = b""
    remaining_bytes = max_size
    while remaining_bytes > 0:
        chunk = stream.read(min(64 * 1024, remaining_bytes))
        if not chunk:
            break
        combined = previous + chunk
        marker_at = combined.find(b"\xff\xd9")
        if marker_at >= 0:
            trailing = combined[marker_at + 2:] + stream.read(1)
            if trailing:
                raise ValueError("trailing data after JPEG EOI")
            return
        previous = combined[-1:]
        remaining_bytes -= len(chunk)
    raise ValueError("JPEG EOI marker is missing")


def _xml_local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _safe_parse_office_xml(raw: bytes):
    # OOXML parts do not need DTD/entity declarations. Reject them explicitly
    # before parsing to avoid entity-expansion and external-resource surprises.
    if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", raw, re.IGNORECASE):
        raise ValueError("Office XML DTD/entity declarations are not allowed")
    return ElementTree.fromstring(raw)


def _validate_office(stream, suffix: str) -> None:
    stream.seek(0)
    with ZipFile(stream) as archive:
        infos = archive.infolist()
        if not infos or len(infos) > _MAX_OFFICE_ENTRIES:
            raise ValueError("invalid Office ZIP entry count")

        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            raise ValueError("duplicate Office ZIP entry")

        total_expanded = 0
        for info in infos:
            name = info.filename
            normalized = PurePosixPath(name)
            mode = (info.external_attr >> 16) & 0xFFFF
            if (
                not name or "\\" in name or name.startswith("/")
                or any(part in {".", ".."} for part in normalized.parts)
                or stat.S_ISLNK(mode)
                or info.flag_bits & 0x1
                or (info.file_size > 0 and info.compress_size <= 0)
                or info.file_size > _MAX_OFFICE_SINGLE_ENTRY
            ):
                raise ValueError("unsafe Office ZIP member")
            total_expanded += info.file_size
            if total_expanded > _MAX_OFFICE_EXPANDED_SIZE:
                raise ValueError("Office archive expands beyond limit")
            if info.file_size > 1024 * 1024 and info.compress_size > 0:
                if info.file_size / info.compress_size > 1000:
                    raise ValueError("Office archive compression ratio is excessive")

        names_set = set(names)
        required = "word/document.xml" if suffix == ".docx" else "xl/workbook.xml"
        macro_member = "vbaProject.bin"
        if (
            "[Content_Types].xml" not in names_set
            or required not in names_set
            or any(name.lower().endswith(macro_member.lower()) for name in names)
            or any(
                blocked in f"/{name.lower()}"
                for name in names
                for blocked in ("/embeddings/", "/activex/", "/customui/", "/externallinks/", "/macrosheets/")
            )
        ):
            raise ValueError("Office package is missing required parts or contains active content")

        # Validate CRCs for all ZIP members; the archive is never extracted.
        if archive.testzip() is not None:
            raise ValueError("Office ZIP CRC mismatch")

        content_types_raw = archive.read("[Content_Types].xml")
        if len(content_types_raw) > 1024 * 1024:
            raise ValueError("Office content types XML is too large")
        content_types_root = _safe_parse_office_xml(content_types_raw)
        if _xml_local_name(content_types_root.tag) != "Types":
            raise ValueError("invalid Office content types")

        main_part = "/word/document.xml" if suffix == ".docx" else "/xl/workbook.xml"
        expected_type = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
            if suffix == ".docx"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
        )
        overrides = {
            item.attrib.get("PartName"): item.attrib.get("ContentType")
            for item in content_types_root
            if _xml_local_name(item.tag) == "Override"
        }
        if overrides.get(main_part) != expected_type:
            raise ValueError("Office main document content type is invalid")

        primary_raw = archive.read(required)
        if len(primary_raw) > 20 * 1024 * 1024:
            raise ValueError("Office main XML is too large")
        primary_root = _safe_parse_office_xml(primary_raw)
        expected_root = "document" if suffix == ".docx" else "workbook"
        if _xml_local_name(primary_root.tag) != expected_root:
            raise ValueError("Office main XML root is invalid")

        # External relationships can cause remote resource access in office clients.
        for name in names:
            if name.lower().endswith(".rels"):
                raw = archive.read(name)
                if len(raw) > 2 * 1024 * 1024:
                    raise ValueError("Office relationship XML is too large")
                rel_root = _safe_parse_office_xml(raw)
                for relation in rel_root.iter():
                    if (
                        _xml_local_name(relation.tag) == "Relationship"
                        and relation.attrib.get("TargetMode", "").casefold() == "external"
                    ):
                        raise ValueError("external Office relationships are not allowed")


def _validate_pdf(stream, actual_size: int) -> None:
    stream.seek(0)
    header = stream.read(1024)
    if not re.search(rb"\A%PDF-[0-9]\.[0-9]", header):
        raise ValueError("invalid PDF header")
    stream.seek(max(0, actual_size - 8192))
    tail = stream.read(8192)
    match = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", tail, re.DOTALL)
    if match is None:
        raise ValueError("PDF trailer or EOF marker is missing")
    xref_offset = int(match.group(1))
    if xref_offset < 0 or xref_offset >= actual_size:
        raise ValueError("PDF cross-reference offset is out of range")
    stream.seek(xref_offset)
    xref_start = stream.read(512).lstrip()
    if not (xref_start.startswith(b"xref") or re.search(rb"/Type\s*/XRef\b", xref_start)):
        raise ValueError("PDF cross-reference section is invalid")


def _measure_uploaded_file(uploaded_file, *, declared_size: int, max_size: int, calculate_sha256: bool):
    actual_size = 0
    digest = hashlib.sha256() if calculate_sha256 else None
    try:
        uploaded_file.seek(0)
        for chunk in uploaded_file.chunks():
            if not chunk:
                continue
            actual_size += len(chunk)
            if actual_size > max_size:
                raise ValidationError("حجم واقعی فایل از حد مجاز بیشتر است.")
            if digest is not None:
                digest.update(chunk)
    except (AttributeError, OSError, ValueError) as exc:
        raise ValidationError("خواندن فایل بارگذاری‌شده ممکن نیست.") from exc
    finally:
        try:
            uploaded_file.seek(0)
        except (AttributeError, OSError, ValueError):
            pass

    if actual_size <= 0 or actual_size != declared_size:
        raise ValidationError("حجم واقعی فایل با اندازه اعلام‌شده آن مطابقت ندارد یا فایل خالی است.")
    return actual_size, (digest.hexdigest() if digest is not None else "")


def validate_uploaded_attachment(uploaded_file, *, max_size: int, calculate_sha256: bool = False):
    """Validate a private attachment and return trusted metadata.

    Browser-supplied MIME values are ignored. All files are fully counted in
    bounded chunks; SHA-256 is optionally calculated in the same pass.
    """
    original_name = _safe_original_name(uploaded_file)
    suffix = PurePosixPath(original_name).suffix.lower()
    content_type = _ALLOWED_TYPES.get(suffix)
    if content_type is None:
        raise ValidationError(
            f"نوع فایل «{original_name}» مجاز نیست. فقط PDF، PNG، JPG، DOCX و XLSX پذیرفته می‌شوند."
        )

    try:
        max_size = int(max_size)
        declared_size = int(getattr(uploaded_file, "size", 0) or 0)
    except (TypeError, ValueError) as exc:
        raise ValidationError("اندازه فایل معتبر نیست.") from exc
    if max_size <= 0 or declared_size <= 0 or declared_size > max_size:
        raise ValidationError(f"حجم فایل «{original_name}» خالی یا بیشتر از حد مجاز است.")

    actual_size, digest = _measure_uploaded_file(
        uploaded_file,
        declared_size=declared_size,
        max_size=max_size,
        calculate_sha256=calculate_sha256,
    )

    try:
        uploaded_file.seek(0)
        header = uploaded_file.read(16)
        if suffix == ".pdf":
            _validate_pdf(uploaded_file, actual_size)
        elif suffix == ".png":
            _validate_png(uploaded_file, max_size)
        elif suffix in {".jpg", ".jpeg"}:
            _validate_jpeg(uploaded_file, max_size)
        elif suffix in {".docx", ".xlsx"}:
            if not header.startswith(b"PK\x03\x04"):
                raise ValueError("invalid ZIP signature")
            _validate_office(uploaded_file, suffix)
    except (BadZipFile, LargeZipFile, OSError, RuntimeError, EOFError, NotImplementedError, ValueError, ElementTree.ParseError, zlib.error, struct.error) as exc:
        raise ValidationError(f"محتوای فایل «{original_name}» خراب، ناقص یا با پسوند آن ناسازگار است.") from exc
    finally:
        try:
            uploaded_file.seek(0)
        except (AttributeError, OSError, ValueError):
            pass

    # Antivirus inspection happens after structural validation and before the
    # caller creates a database row or writes the file to final private storage.
    scan_uploaded_file(
        uploaded_file,
        expected_size=actual_size,
        original_name=original_name,
    )

    return {
        "original_name": original_name,
        "extension": suffix,
        "size": actual_size,
        "content_type": content_type,
        "sha256": digest,
    }
