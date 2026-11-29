from __future__ import annotations

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import SuspiciousFileOperation
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST

from apps.secretariat.models import OnlineRequest
from apps.secretariat.online_request_archive import (
    ArchiveSizeLimitError,
    EmptyArchiveError,
    create_online_request_archive,
)
from apps.secretariat.online_request_services import record_online_request_attachment_download
from apps.members.online_request_forms import SIGNATURE_ATTACHMENT_NAME

from .online_request_views import _member_profile


@login_required(login_url="accounts:lawyer_login")
@require_POST
def download_archive(request, pk):
    """Download the member-visible attachments for the authenticated request owner."""
    profile = _member_profile(request.user)
    online_request = get_object_or_404(
        OnlineRequest.objects.filter(member_profile=profile).select_related("association"),
        pk=pk,
    )
    # The member portal deliberately hides the internal signature attachment.
    attachments = list(
        online_request.attachments.exclude(original_name=SIGNATURE_ATTACHMENT_NAME)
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
        filename=f"my-online-request-{online_request.pk}-attachments.zip",
        content_type="application/zip",
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
