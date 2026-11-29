from __future__ import annotations

from .notification_models import MemberNotification


def notify_new_member_delivery(delivery):
    """Create one in-app notification for a direct lawyer delivery."""
    recipient_id = delivery.recipient_user_id
    if not recipient_id or delivery.recipient_unit_id:
        return None

    letter = delivery.letter
    return MemberNotification.objects.get_or_create(
        dedupe_key=f"delivery:{delivery.pk}:new",
        defaults={
            "recipient_id": recipient_id,
            "kind": MemberNotification.Kind.DELIVERY_RECEIVED,
            "title": "ابلاغ جدید برای شما ثبت شد",
            "message": letter.subject[:500],
            "delivery": delivery,
        },
    )[0]


def notify_online_request_status(online_request):
    """Notify the request owner after a meaningful Secretariat status change."""
    status = online_request.status
    if status == online_request.Status.IN_REVIEW:
        kind = MemberNotification.Kind.REQUEST_IN_REVIEW
        title = "بررسی درخواست شما آغاز شد"
        message = f"درخواست «{online_request.subject}» در دبیرخانه در حال بررسی است."
    elif status == online_request.Status.REGISTERED:
        kind = MemberNotification.Kind.REQUEST_REGISTERED
        title = "درخواست شما در دبیرخانه ثبت شد"
        registration_number = ""
        if online_request.registered_letter_id:
            registration_number = online_request.registered_letter.registration_number
        message = (
            f"شماره ثبت دبیرخانه: {registration_number}"
            if registration_number
            else "درخواست شما تأیید و به نامه وارده تبدیل شد."
        )
    elif status == online_request.Status.REJECTED:
        kind = MemberNotification.Kind.REQUEST_REJECTED
        title = "نتیجه بررسی درخواست شما مشخص شد"
        message = f"درخواست «{online_request.subject}» رد شده است. برای مشاهده توضیحات وارد سامانه شوید."
    else:
        return None

    recipient_id = online_request.member_profile.user_id
    if not recipient_id:
        return None

    return MemberNotification.objects.get_or_create(
        dedupe_key=f"online-request:{online_request.pk}:{status}",
        defaults={
            "recipient_id": recipient_id,
            "kind": kind,
            "title": title,
            "message": message[:500],
            "online_request": online_request,
        },
    )[0]
