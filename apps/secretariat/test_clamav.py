from __future__ import annotations

import socket
import struct
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings

from .clamav import (
    ClamAVUnavailable,
    MalwareDetected,
    ping_clamav,
    scan_uploaded_file,
)
from .file_validation import validate_uploaded_attachment


def _recv_exact(sock, length):
    data = bytearray()
    while len(data) < length:
        part = sock.recv(length - len(data))
        if not part:
            raise OSError("unexpected socket close")
        data.extend(part)
    return bytes(data)


def _recv_command(sock):
    data = bytearray()
    while b"\0" not in data:
        part = sock.recv(1)
        if not part:
            raise OSError("command ended before NUL")
        data.extend(part)
    return bytes(data)


def _start_fake_clamd(reply=b"stream: OK", *, hold_open=False):
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(3)
    host, port = server.getsockname()
    captured = {"command": None, "payload": b"", "error": None}

    def worker():
        try:
            conn, _address = server.accept()
            with conn:
                conn.settimeout(3)
                command = _recv_command(conn)
                captured["command"] = command
                if command == b"zPING\0":
                    conn.sendall(b"PONG\0")
                    return
                if command != b"zINSTREAM\0":
                    raise AssertionError(f"unexpected clamd command: {command!r}")
                payload = bytearray()
                while True:
                    length = struct.unpack("!I", _recv_exact(conn, 4))[0]
                    if length == 0:
                        break
                    payload.extend(_recv_exact(conn, length))
                captured["payload"] = bytes(payload)
                if hold_open:
                    threading.Event().wait(0.3)
                conn.sendall(reply + b"\0")
        except Exception as exc:  # surfaced in the test thread via captured
            captured["error"] = exc
        finally:
            server.close()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return host, port, thread, captured


def _valid_pdf():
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
        output.extend(body + b"\nendobj\n")
    xref_offset = len(output)
    output.extend(b"xref\n0 5\n0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(b"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n")
    output.extend(f"{xref_offset}\n%%EOF\n".encode("ascii"))
    return bytes(output)


class ClamAVProtocolTests(SimpleTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.media_root = Path(self.temp_dir.name) / "public-media"
        self.quarantine = Path(self.temp_dir.name) / "private-quarantine"
        self.media_root.mkdir()
        self.quarantine.mkdir()

    def settings_for(self, host, port, **overrides):
        values = {
            "CLAMAV_ENABLED": True,
            "CLAMAV_REQUIRED": True,
            "CLAMAV_HOST": host,
            "CLAMAV_PORT": port,
            "CLAMAV_CONNECT_TIMEOUT": 1.0,
            "CLAMAV_READ_TIMEOUT": 1.0,
            "CLAMAV_STREAM_CHUNK_SIZE": 4096,
            "CLAMAV_STREAM_MAX_LENGTH": 1024 * 1024,
            "UPLOAD_QUARANTINE_ROOT": self.quarantine,
            "MEDIA_ROOT": self.media_root,
        }
        values.update(overrides)
        return override_settings(**values)

    def test_clean_file_is_streamed_using_clamd_instream_and_quarantine_is_removed(self):
        content = b"ordinary harmless document bytes"
        host, port, thread, captured = _start_fake_clamd(b"stream: OK")
        upload = SimpleUploadedFile("notice.bin", content)
        upload.seek(4)

        with self.settings_for(host, port):
            result = scan_uploaded_file(
                upload,
                expected_size=len(content),
                original_name=upload.name,
            )

        thread.join(2)
        self.assertEqual(result, {"status": "clean", "bytes_scanned": len(content)})
        self.assertEqual(captured["command"], b"zINSTREAM\0")
        self.assertEqual(captured["payload"], content)
        self.assertIsNone(captured["error"])
        self.assertEqual(upload.tell(), 0)
        self.assertEqual(list(self.quarantine.iterdir()), [])

    def test_infected_file_is_rejected_and_quarantine_is_removed(self):
        content = b"harmless test content"
        host, port, thread, captured = _start_fake_clamd(b"stream: Eicar-Test-Signature FOUND")
        upload = SimpleUploadedFile("infected.pdf", content)

        with self.settings_for(host, port):
            with self.assertRaises(MalwareDetected):
                scan_uploaded_file(upload, expected_size=len(content), original_name=upload.name)

        thread.join(2)
        self.assertEqual(captured["payload"], content)
        self.assertEqual(upload.tell(), 0)
        self.assertEqual(list(self.quarantine.iterdir()), [])

    def test_clamd_error_reply_fails_closed(self):
        content = b"file bytes"
        host, port, thread, _captured = _start_fake_clamd(b"INSTREAM size limit exceeded. ERROR")
        upload = SimpleUploadedFile("large.pdf", content)
        with self.settings_for(host, port):
            with self.assertRaises(ClamAVUnavailable):
                scan_uploaded_file(upload, expected_size=len(content), original_name=upload.name)
        thread.join(2)
        self.assertEqual(list(self.quarantine.iterdir()), [])

    def test_unknown_clamd_reply_fails_closed(self):
        content = b"file bytes"
        host, port, thread, _captured = _start_fake_clamd(b"unexpected response")
        upload = SimpleUploadedFile("unknown.pdf", content)
        with self.settings_for(host, port):
            with self.assertRaises(ClamAVUnavailable):
                scan_uploaded_file(upload, expected_size=len(content), original_name=upload.name)
        thread.join(2)
        self.assertEqual(list(self.quarantine.iterdir()), [])

    def test_daemon_unavailable_fails_closed(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        _host, unused_port = listener.getsockname()
        listener.close()
        upload = SimpleUploadedFile("notice.pdf", b"contents")
        with self.settings_for("127.0.0.1", unused_port):
            with self.assertRaises(ClamAVUnavailable):
                scan_uploaded_file(upload, expected_size=upload.size, original_name=upload.name)
        self.assertEqual(list(self.quarantine.iterdir()), [])

    def test_required_scanning_cannot_be_silently_disabled(self):
        upload = SimpleUploadedFile("notice.pdf", b"contents")
        with override_settings(CLAMAV_ENABLED=False, CLAMAV_REQUIRED=True):
            with self.assertRaises(ClamAVUnavailable):
                scan_uploaded_file(upload, expected_size=upload.size, original_name=upload.name)

    def test_optional_development_mode_can_skip_scanning_explicitly(self):
        upload = SimpleUploadedFile("notice.pdf", b"contents")
        with override_settings(CLAMAV_ENABLED=False, CLAMAV_REQUIRED=False):
            result = scan_uploaded_file(upload, expected_size=upload.size, original_name=upload.name)
        self.assertEqual(result["status"], "skipped")

    def test_quarantine_inside_public_media_root_is_rejected(self):
        upload = SimpleUploadedFile("notice.pdf", b"contents")
        public_quarantine = self.media_root / "quarantine"
        with override_settings(
            CLAMAV_ENABLED=True,
            CLAMAV_REQUIRED=True,
            MEDIA_ROOT=self.media_root,
            UPLOAD_QUARANTINE_ROOT=public_quarantine,
        ):
            with self.assertRaises(ClamAVUnavailable):
                scan_uploaded_file(upload, expected_size=upload.size, original_name=upload.name)

    def test_declared_size_change_is_rejected_before_scanning(self):
        upload = SimpleUploadedFile("notice.pdf", b"contents")
        with self.settings_for("127.0.0.1", 1):
            with self.assertRaises(ValidationError):
                scan_uploaded_file(upload, expected_size=upload.size + 1, original_name=upload.name)
        self.assertEqual(list(self.quarantine.iterdir()), [])

    def test_ping_clamd_uses_framed_ping_protocol(self):
        host, port, thread, captured = _start_fake_clamd()
        with self.settings_for(host, port):
            self.assertEqual(ping_clamav(), "PONG")
        thread.join(2)
        self.assertEqual(captured["command"], b"zPING\0")

    def test_structural_validator_runs_antivirus_after_file_structure_validation(self):
        content = _valid_pdf()
        upload = SimpleUploadedFile("notice.pdf", content, content_type="application/pdf")
        with override_settings(CLAMAV_ENABLED=False, CLAMAV_REQUIRED=False):
            with patch("apps.secretariat.file_validation.scan_uploaded_file") as scanner:
                metadata = validate_uploaded_attachment(upload, max_size=1024 * 1024)
        scanner.assert_called_once_with(
            upload,
            expected_size=len(content),
            original_name="notice.pdf",
        )
        self.assertEqual(metadata["size"], len(content))

    def test_malware_detection_from_validator_rejects_file(self):
        content = _valid_pdf()
        upload = SimpleUploadedFile("notice.pdf", content, content_type="application/pdf")
        with patch(
            "apps.secretariat.file_validation.scan_uploaded_file",
            side_effect=MalwareDetected("infected"),
        ):
            with self.assertRaises(MalwareDetected):
                validate_uploaded_attachment(upload, max_size=1024 * 1024)
        self.assertEqual(upload.tell(), 0)
