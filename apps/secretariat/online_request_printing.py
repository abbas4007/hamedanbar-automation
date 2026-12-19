"""Shared printing helpers for signed online requests."""
from __future__ import annotations

import base64
import logging
import unicodedata
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

from django.contrib.staticfiles import finders
from django.core.exceptions import SuspiciousFileOperation
from django.http import FileResponse, Http404
from django.template.loader import render_to_string
from django.utils.text import slugify

from apps.secretariat.rich_text import sanitize_rich_html

logger = logging.getLogger(__name__)

SIGNATURE_ATTACHMENT_NAME = "امضای وکیل.png"
LEGACY_SIGNATURE_PREFIX = "__lawyer_signature__"
PNG_SIGNATURE = bytes((137, 80, 78, 71, 13, 10, 26, 10))
MAX_SIGNATURE_BYTES = 512 * 1024


def get_online_request_signature_data_uri(online_request) -> str:
    """Load the current or legacy private lawyer-signature attachment safely."""
    attachments = list(online_request.attachments.all())
    exact_match = None
    legacy_match = None
    for attachment in attachments:
        original_name = unicodedata.normalize("NFC", (attachment.original_name or "").strip())
        if original_name == SIGNATURE_ATTACHMENT_NAME:
            exact_match = attachment
        elif original_name.startswith(LEGACY_SIGNATURE_PREFIX):
            legacy_match = attachment

    signature = exact_match or legacy_match
    if signature is None:
        return ""

    try:
        with signature.file.open("rb") as source:
            content = source.read(MAX_SIGNATURE_BYTES + 1)
    except (OSError, ValueError, SuspiciousFileOperation) as exc:
        raise Http404("فایل امضای این درخواست پیدا نشد.") from exc

    if len(content) > MAX_SIGNATURE_BYTES or not content.startswith(PNG_SIGNATURE):
        logger.warning(
            "Online request signature attachment is invalid (request_id=%s, attachment_id=%s)",
            online_request.pk,
            signature.pk,
        )
        return ""

    return "data:image/png;base64," + base64.b64encode(content).decode("ascii")


def _static_asset_bytes(relative_path: str) -> bytes:
    path = finders.find(relative_path)
    if not path:
        raise RuntimeError(f"Required print asset was not found: {relative_path}")
    asset_path = Path(path)
    if not asset_path.is_file():
        raise RuntimeError(f"Required print asset is not a file: {relative_path}")
    return asset_path.read_bytes()


@lru_cache(maxsize=1)
def _pdf_assets() -> tuple[str, str]:
    """Convert the bundled WOFF2 font to TrueType and embed it with the logo."""
    from fontTools.ttLib import TTFont

    font = TTFont(BytesIO(_static_asset_bytes("members/fonts/Vazirmatn-Variable.woff2")))
    try:
        font.flavor = None
        font_buffer = BytesIO()
        font.save(font_buffer)
        font_data = font_buffer.getvalue()
    finally:
        font.close()

    logo_data = _static_asset_bytes("members/images/hamadan-bar-logo.png")
    font_uri = "data:font/ttf;base64," + base64.b64encode(font_data).decode("ascii")
    logo_uri = "data:image/png;base64," + base64.b64encode(logo_data).decode("ascii")
    return font_uri, logo_uri


def _data_uri_only_fetcher():
    """Create a fetcher that accepts embedded data URIs and rejects all others."""
    from weasyprint.urls import URLFetcher

    class DataUriOnlyFetcher(URLFetcher):
        def fetch(self, url, headers=None):
            # WeasyPrint 68+ validates its own protocol names using the
            # "scheme://" form, while data: URIs have no "//". Enforce the
            # scheme here, then let its built-in DataHandler decode the URI.
            if urlsplit(url).scheme.lower() != "data":
                raise ValueError("Only embedded data: resources are allowed.")
            return super().fetch(url, headers)

    # No redirect handler is installed and fetch() rejects file/http(s) URLs.
    return DataUriOnlyFetcher(
        allow_redirects=False,
        fail_on_errors=True,
    )


def render_online_request_pdf(request, online_request, *, back_to_secretariat=False):
    """Render a signed, downloadable PDF using the shared branded print template."""
    from weasyprint import HTML

    font_uri, logo_uri = _pdf_assets()
    context = {
        "online_request": online_request,
        "signature_data_uri": get_online_request_signature_data_uri(online_request),
        "clean_body": sanitize_rich_html(online_request.body_html),
        "back_to_secretariat": back_to_secretariat,
        "pdf_mode": True,
        "pdf_font_data_uri": font_uri,
        "pdf_logo_data_uri": logo_uri,
    }
    html = render_to_string("online_requests/print.html", context, request=request)
    try:
        pdf_bytes = HTML(
            string=html,
            base_url="data:/",
            url_fetcher=_data_uri_only_fetcher(),
            media_type="print",
        ).write_pdf()
    except Exception:
        logger.exception("Online request PDF rendering failed (request_id=%s)", online_request.pk)
        raise

    filename = f"request-{slugify(online_request.reference_code) or online_request.pk}.pdf"
    response = FileResponse(
        BytesIO(pdf_bytes),
        as_attachment=True,
        filename=filename,
        content_type="application/pdf",
    )
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["Pragma"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    return response
