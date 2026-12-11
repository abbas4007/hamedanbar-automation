from __future__ import annotations

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import SuspiciousFileOperation
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST

from .models import OnlineRequest
from .online_request_archive import (
    ArchiveSizeLimitError,
    EmptyArchiveError,
    create_online_request_archive,
)
from .online_request_services import record_online_request_attachment_download
from .online_request_views import SIGNATURE_ATTACHMENT_NAME, _visible_requests


@login_required
@require_POST
def download_archive(request, pk):
    """Download all attachments, including the signed copy, for secretariat staff."""
    online_request = get_object_or_404(
        _visible_requests(request.user).select_related("association"),
        pk=pk,
    )
    attachments = list(
        online_request.attachments
        .exclude(original_name = SIGNATURE_ATTACHMENT_NAME)
        .exclude(original_name__startswith = "__lawyer_signature__")
        .order_by("uploaded_at", "pk")
    )

    try:
        archive_file, _count, _size = create_online_request_archive(
            attachments,
            max_total_size=getattr(settings, "ONLINE_REQUEST_ARCHIVE_MAX_SIZE", 60 * 1024 * 1024),
        )
    except EmptyArchiveError as exc:
        raise Http404(str(exc)) from exc
    except ArchiveSizeLimitError as exc:
        return HttpResponse(
            str(exc),
            status=413,
            content_type="text/plain; charset=utf-8",
        )
    except (OSError, ValueError, SuspiciousFileOperation) as exc:
        raise Http404("حداقل یکی از فایل‌های پیوست در مخزن خصوصی پیدا نشد.") from exc

    try:
        for attachment in attachments:
            record_online_request_attachment_download(
                online_request=online_request,
                attachment=attachment,
                actor=request.user,
                request=request,
            )
    except Exception:
        archive_file.close()
        raise

    response = FileResponse(
        archive_file,
        as_attachment=True,
        filename=f"online-request-{online_request.pk}-attachments.zip",
        content_type="application/zip",
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
