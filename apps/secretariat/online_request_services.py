from __future__ import annotations

from apps.secretariat.models import OnlineRequestTemplate

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.members.models import MemberProfile
from apps.members.notification_services import notify_online_request_status
from apps.organizations.models import Association, StaffMembership, UnitAssignment

from apps.members.membership_policy import ensure_active_membership_for_submission

from .models import OnlineRequest, OnlineRequestAttachment, OnlineRequestEvent
from .rich_text import sanitize_rich_html
from .file_validation import validate_uploaded_attachment
from .services import create_draft_letter, register_letter, upload_letter_attachments


def _record_event(*, online_request, event_type, actor=None, description="", request=None, metadata=None) :
    return OnlineRequestEvent.objects.create(
        online_request = online_request,
        event_type = event_type,
        actor = actor,
        description = description[:500],
        ip_address = (request.META.get("REMOTE_ADDR") if request else None) or None,
        user_agent = ((request.META.get("HTTP_USER_AGENT", "") if request else "") or "")[:500],
        metadata = metadata or {},
    )


def resolve_active_association() :
    configured_id = getattr(settings, "ONLINE_REQUEST_ASSOCIATION_ID", None)
    associations = Association.objects.filter(is_active = True)
    if configured_id :
        association = associations.filter(pk = configured_id).first()
        if association is None :
            raise ValidationError("کانون تنظیم‌شده برای درخواست آنلاین فعال یا موجود نیست.")
        return association
    if associations.count() == 1 :
        return associations.get()
    raise ValidationError(
        "برای تعیین کانون مقصد درخواست‌های آنلاین، مقدار ONLINE_REQUEST_ASSOCIATION_ID را در settings.py تنظیم کنید."
    )


def _require_secretariat_assignment(*,
    actor,
    association_id,
    online_request,):

    """
    Require the active, designated receptionist of this exact request.

    Association leadership and superusers are read-only for online requests.
    """
    if actor is None or not actor.is_active:
        raise PermissionDenied("حساب کاربری فعال نیست.")

    if getattr(actor, "is_superuser", False):
        raise PermissionDenied("سوپرادمین مجوز اقدام روی درخواست آنلاین ندارد.")

    if MemberProfile.objects.filter(user_id=actor.pk).exists():
        raise PermissionDenied("حساب وکیل اجازه مدیریت درخواست‌های دبیرخانه را ندارد.")

    if not actor.groups.filter(
        name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
    ).exists():
        raise PermissionDenied("حساب شما در گروه کارکنان یا مدیران قرار ندارد.")

    if online_request.association_id != association_id:
        raise PermissionDenied("درخواست متعلق به این کانون نیست.")

    if online_request.assigned_to_id != actor.pk:
        raise PermissionDenied("این درخواست به شما تخصیص داده نشده است.")

    membership = StaffMembership.objects.select_for_update().filter(
        user=actor,
        association_id=association_id,
        status=StaffMembership.Status.ACTIVE,
        ended_at__isnull=True,
    ).first()

    if membership is None:
        raise PermissionDenied("همکاری فعال با این کانون ندارید.")

    assignment = UnitAssignment.objects.select_for_update().filter(
        membership=membership,
        unit__code__iexact="secretariat",
        unit__association_id=association_id,
        unit__is_active=True,
        unit__association__is_active=True,
        is_active=True,
        ended_at__isnull=True,
    ).select_related("unit").first()

    if assignment is None:
        raise PermissionDenied(
            "برای اقدام روی درخواست باید انتساب فعال به دبیرخانه داشته باشید."
        )

    from .access import can_process_online_request

    if not can_process_online_request(actor, online_request):
        raise PermissionDenied(
            "مجوز اقدام روی این درخواست را ندارید."
        )

    return assignment.unit

@transaction.atomic
def submit_online_request(*, member_profile, actor, subject, body_html, files,
                          request_type=OnlineRequest.RequestType.OTHER, request=None) :
    # ACTIVE_MEMBERSHIP_SUBMISSION_POLICY_V1
    ensure_active_membership_for_submission(member_profile)
    if (
            not actor.is_active
            or member_profile.user_id != actor.pk
            or not actor.groups.filter(name = "Members").exists()
    ) :
        raise PermissionDenied("درخواست فقط از طرف حساب فعال عضو کانون و صاحب پرونده قابل ثبت است.")

    association = resolve_active_association()
    subject = (subject or "").strip()
    if not subject :
        raise ValidationError({"subject" : "موضوع درخواست الزامی است."})
    if request_type not in OnlineRequest.RequestType.values and not OnlineRequestTemplate.objects.filter(
            code = request_type, is_active = True).exists() :
        raise ValidationError("نوع درخواست معتبر نیست.")
    raw_body = body_html or ""
    max_body_length = int(getattr(settings, "ONLINE_REQUEST_MAX_BODY_LENGTH", 50_000))
    if len(raw_body) > max_body_length :
        raise ValidationError({"body_html" : "متن درخواست بیش از حد مجاز است."})
    clean_body = sanitize_rich_html(raw_body)
    if len(clean_body) > max_body_length * 6 :
        raise ValidationError({"body_html" : "متن درخواست بیش از حد مجاز است."})
    if not clean_body or not _has_visible_text(clean_body) :
        raise ValidationError({"body_html" : "متن درخواست را وارد کنید."})

    files = list(files or [])
    max_files = int(getattr(settings, "ONLINE_REQUEST_MAX_ATTACHMENTS", 5))
    max_total = int(getattr(settings, "ONLINE_REQUEST_MAX_TOTAL_SIZE", 30 * 1024 * 1024))
    max_size = int(getattr(settings, "ONLINE_REQUEST_MAX_ATTACHMENT_SIZE", 10 * 1024 * 1024))
    if len(files) > max_files :
        raise ValidationError(f"حداکثر {max_files} فایل قابل ارسال است.")

    # Validate every file, check actual bytes and calculate its digest before
    # creating the request row or writing any file to private storage.
    prepared = []
    total_size = 0
    for uploaded in files :
        metadata = validate_uploaded_attachment(
            uploaded,
            max_size = max_size,
            calculate_sha256 = True,
        )
        total_size += metadata["size"]
        if total_size > max_total :
            raise ValidationError("حجم مجموع فایل‌های پیوست از حد مجاز بیشتر است.")
        prepared.append((uploaded, metadata))

    online_request = OnlineRequest.objects.create(
        association = association,
        member_profile = member_profile,
        subject = subject[:300],
        request_type = request_type,
        body_html = clean_body,
        submitter_ip = (request.META.get("REMOTE_ADDR") if request else None) or None,
        submitter_user_agent = ((request.META.get("HTTP_USER_AGENT", "") if request else "") or "")[:500],
    )
    from .online_request_assignment_services import (
        assign_online_request_to_current_receptionist,
    )

    assign_online_request_to_current_receptionist(
        online_request,
        actor=actor,
    )
    _record_event(
        online_request = online_request,
        event_type = OnlineRequestEvent.Type.SUBMITTED,
        actor = actor,
        description = "درخواست از طریق کارتابل وکیل ارسال شد.",
        request = request,
    )

    saved_attachments = []
    pending_attachment = None
    try :
        for uploaded, metadata in prepared :
            attachment = OnlineRequestAttachment(
                online_request = online_request,
                file = uploaded,
                original_name = metadata["original_name"],
                content_type = metadata["content_type"],
                size = metadata["size"],
                sha256 = metadata["sha256"],
            )
            attachment.full_clean()
            pending_attachment = attachment
            attachment.save()
            saved_attachments.append(attachment)
            pending_attachment = None
    except Exception :
        if (
                pending_attachment is not None
                and pending_attachment.file
                and getattr(pending_attachment.file, "_committed", False)
        ) :
            pending_attachment.file.delete(save = False)
        for attachment in saved_attachments :
            if attachment.file :
                attachment.file.delete(save = False)
        raise
    from .online_request_sms_services import (
        ensure_online_request_tracking_sms_outbox,
    )

    ensure_online_request_tracking_sms_outbox(
        online_request=online_request,
    )
    return online_request


def _has_visible_text(html: str) -> bool :
    from .rich_text import rich_html_has_text
    return rich_html_has_text(html)


@transaction.atomic
def start_online_request_review(*, request_id, actor, request=None) :
    online_request = OnlineRequest.objects.select_for_update(of=("self",)).select_related("association").get(pk = request_id)
    _require_secretariat_assignment(
        actor = actor,
        association_id = online_request.association_id,
        online_request = online_request,
    )
    if online_request.status == OnlineRequest.Status.SUBMITTED :
        online_request.status = OnlineRequest.Status.IN_REVIEW
        online_request.reviewed_by = actor
        online_request.reviewed_at = timezone.now()
        online_request.save(update_fields = ("status", "reviewed_by", "reviewed_at", "updated_at"))
        _record_event(
            online_request = online_request,
            event_type = OnlineRequestEvent.Type.REVIEW_STARTED,
            actor = actor,
            description = "بررسی درخواست در دبیرخانه آغاز شد.",
            request = request,
        )
        notify_online_request_status(online_request)
    elif online_request.status != OnlineRequest.Status.IN_REVIEW :
        raise ValidationError("این درخواست در وضعیت قابل بررسی نیست.")
    return online_request


@transaction.atomic
def reject_online_request(*, request_id, actor, reason, request=None) :
    online_request = OnlineRequest.objects.select_for_update(of=("self",)).select_related("association").get(pk = request_id)
    _require_secretariat_assignment(
        actor = actor,
        association_id = online_request.association_id,
        online_request = online_request,
    )
    if online_request.status != OnlineRequest.Status.IN_REVIEW :
        raise ValidationError("برای رد درخواست، ابتدا بررسی آن را آغاز کنید.")
    reason = (reason or "").strip()
    if len(reason) < 5 :
        raise ValidationError({"reason" : "علت رد باید حداقل ۵ نویسه باشد."})
    online_request.status = OnlineRequest.Status.REJECTED
    online_request.decision_note = reason
    online_request.reviewed_by = actor
    online_request.reviewed_at = timezone.now()
    online_request.save(update_fields = ("status", "decision_note", "reviewed_by", "reviewed_at", "updated_at"))
    _record_event(
        online_request = online_request,
        event_type = OnlineRequestEvent.Type.REJECTED,
        actor = actor,
        description = "درخواست پس از بررسی رد شد.",
        request = request,
    )
    notify_online_request_status(online_request)
    from .online_request_rejection_sms_services import ensure_online_request_rejection_sms_outbox
    ensure_online_request_rejection_sms_outbox(online_request=online_request)
    return online_request


@transaction.atomic
def register_online_request(*, request_id, actor, request=None):
    online_request = OnlineRequest.objects.select_for_update(of=("self",)).select_related(
        "association", "member_profile__user"
    ).get(pk = request_id)
    intake_unit = _require_secretariat_assignment(
    actor=actor,
    association_id=online_request.association_id,
    online_request=online_request,
)
    if online_request.status != OnlineRequest.Status.IN_REVIEW :
        raise ValidationError("ابتدا بررسی درخواست را آغاز کنید.")
    if online_request.registered_letter_id :
        raise ValidationError("برای این درخواست قبلاً نامه وارده ثبت شده است.")

    member_profile = online_request.member_profile
    user = member_profile.user

    sender_name = (
                      f"{(member_profile.first_name or '').strip()} "
                      f"{(member_profile.last_name or '').strip()}"
                  ).strip() or user.get_username()

    letter = create_draft_letter(
        association_id = online_request.association_id,
        actor = actor,
        subject = online_request.subject,
        body = online_request.body_html,
        sender_name = sender_name,
        sender_reference_number = online_request.reference_code,
    )

    letter_attachments = []
    created_letter_attachments = []
    try :
        from apps.members.online_request_forms import SIGNATURE_ATTACHMENT_NAME

        attachments_to_copy = (
            online_request.attachments
            .exclude(original_name = SIGNATURE_ATTACHMENT_NAME)
            .exclude(original_name__startswith = "__lawyer_signature__")
            .order_by("uploaded_at", "pk")
        )

        for attachment in attachments_to_copy:
            with attachment.file.open("rb") as source :
                content = source.read()
            letter_attachments.append(
                SimpleUploadedFile(
                    attachment.original_name,
                    content,
                    content_type = attachment.content_type or "application/octet-stream",
                )
            )
        if letter_attachments :
            created_letter_attachments = upload_letter_attachments(
                letter_id = letter.pk,
                actor = actor,
                files = letter_attachments,
            )
        letter, _delivery = register_letter(
            letter_id = letter.pk,
            actor = actor,
            registration_number = "",
            intake_unit_id = intake_unit.pk,
            ip_address = (request.META.get("REMOTE_ADDR") if request else None) or None,
            user_agent = ((request.META.get("HTTP_USER_AGENT", "") if request else "") or "")[:500],
        )

        online_request.status = OnlineRequest.Status.REGISTERED
        online_request.decision_note = "درخواست تأیید و به نامه وارده تبدیل شد."
        online_request.reviewed_by = actor
        online_request.reviewed_at = timezone.now()
        online_request.registered_letter = letter
        online_request.save(update_fields = (
            "status", "decision_note", "reviewed_by", "reviewed_at", "registered_letter", "updated_at"
        ))
        _record_event(
            online_request = online_request,
            event_type = OnlineRequestEvent.Type.REGISTERED,
            actor = actor,
            description = "درخواست تأیید و در دبیرخانه ثبت شد.",
            request = request,
            metadata = {"letter_id" : letter.pk, "registration_number" : letter.registration_number},
        )
        notify_online_request_status(online_request)
    except Exception :
        # FileField writes do not participate in the database transaction.
        # Use the returned instances directly; the DB transaction may already
        # be marked for rollback after an IntegrityError.

        for item in created_letter_attachments :
            if item.file :
                item.file.delete(save = False)
        raise
    return online_request, letter



@transaction.atomic
def record_online_request_attachment_download(*, online_request, attachment, actor, request=None) :
    if attachment.online_request_id != online_request.pk :
        raise ValidationError("پیوست متعلق به این درخواست نیست.")
    if actor is None or not actor.is_active :
        raise PermissionDenied("حساب کاربری فعال نیست.")
    actor_profile = MemberProfile.objects.filter(user_id = actor.pk).first()
    is_submitter = (
        actor_profile is not None
        and actor_profile.pk == online_request.member_profile_id
    )
    if is_submitter:
        if not actor.groups.filter(name = "Members").exists():
            raise PermissionDenied("برای دریافت پیوست درخواست شخصی، حساب عضویت فعال لازم است.")
    else:
        # A lawyer may also hold a separate, active association leadership
        # appointment. Their member profile must not mask that read-only
        # managerial permission for another lawyer's request attachments.
        from .access import can_view_online_request

        if not can_view_online_request(actor, online_request):
            raise PermissionDenied(
                "مجوز مشاهده و دریافت پیوست این درخواست را ندارید."
            )
    _record_event(
        online_request = online_request,
        event_type = OnlineRequestEvent.Type.ATTACHMENT_DOWNLOADED,
        actor = actor,
        description = "دانلود پیوست درخواست آنلاین",
        request = request,
        metadata = {"attachment_id" : attachment.pk, "original_name" : attachment.original_name},
    )
    return attachment
