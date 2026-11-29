
from django.urls import path

from . import portal_views, lawyer_portal_views

app_name = "members"

urlpatterns = [
    # Lawyer dashboard (default redirect after OTP login)
    path(
        "dashboard/",
        lawyer_portal_views.dashboard,
        name="lawyer_dashboard",
    ),

    # Lawyer notifications inbox
    path(
        "lawyer/inbox/",
        portal_views.lawyer_inbox,
        name="lawyer_inbox",
    ),

    # Notification details
    path(
        "lawyer/inbox/<int:pk>/",
        portal_views.lawyer_delivery_detail,
        name="lawyer_delivery_detail",
    ),

    # Download notification attachment
    path(
        "lawyer/inbox/<int:delivery_id>/attachments/<int:attachment_id>/download/",
        portal_views.lawyer_attachment_download,
        name="lawyer_attachment_download",
    ),
]
