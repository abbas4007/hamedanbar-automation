from django.urls import path
from .reports import management_dashboard
from . import views
from . import letter_registry_views
from . import letterhead_views
from . import workflow_views
from . import workflow_runtime_views
from . import member_delivery_views
from . import online_request_views
from . import online_request_action_views
from . import online_request_notification_views
from . import online_request_dashboard_views
from . import online_request_export_views
from . import online_request_correction_views
from . import online_request_archive_views
from . import online_request_template_management_views
from . import staff_delivery_notification_views
from .management_report_export import management_dashboard_export
app_name = "secretariat"

urlpatterns = [
    path("workflows/my-tasks/", workflow_runtime_views.workflow_my_tasks, name="workflow_my_tasks"),
    path("workflows/deliveries/<int:delivery_id>/act/", workflow_runtime_views.workflow_delivery_action, name="workflow_delivery_action"),
    # HMB_SECRETARIAT_PRESIDENT_SEND_TO_PRESIDENT_URL_V1
    path("workflows/deliveries/<int:delivery_id>/send-to-president/", workflow_runtime_views.workflow_send_to_president, name="workflow_send_to_president"),

    # BEGIN versioned secretariat workflow configuration
    path("workflows/", workflow_views.workflow_list, name="workflow_list"),
    path("workflows/new/", workflow_views.workflow_create, name="workflow_create"),
    path("workflows/<int:definition_id>/", workflow_views.workflow_detail, name="workflow_detail"),
    path("workflows/<int:definition_id>/versions/<int:version_id>/edit/", workflow_views.workflow_version_edit, name="workflow_version_edit"),
    path("workflows/<int:definition_id>/versions/<int:version_id>/publish/", workflow_views.workflow_version_publish, name="workflow_version_publish"),
    path("workflows/<int:definition_id>/versions/<int:version_id>/new-version/", workflow_views.workflow_version_clone, name="workflow_version_clone"),
    path("workflows/<int:definition_id>/toggle/", workflow_views.workflow_toggle, name="workflow_toggle"),
    # END versioned secretariat workflow configuration

    path("", views.dashboard, name = "dashboard"),
    path("inbox/", views.delivery_list, name = "inbox"),
    path("letters/create/", views.letter_create, name = "letter_create"),
    path("letters/outgoing/create/", views.outgoing_letter_create, name="outgoing_letter_create"),
    path("letters/history/search/", letter_registry_views.search_previous_letters, name="letter_history_search"),
    path("letters/search/", letterhead_views.letter_search, name="letter_search"),
    path("letters/incoming/", letter_registry_views.incoming_letters, name="incoming_letters"),
    path("letters/archived/", letterhead_views.archived_letters, name="archived_letters"),
    path("letters/outgoing/", letter_registry_views.outgoing_letters, name="outgoing_letters"),
    path("letters/<int:pk>/archive/", letterhead_views.letter_archive, name="letter_archive"),
    path("letters/<int:pk>/reopen/", letterhead_views.letter_reopen, name="letter_reopen"),
    path("letters/<int:pk>/signature-asset/<str:asset>/", letterhead_views.letter_signature_asset, name="letter_signature_asset"),
    path("letterhead-settings/", letterhead_views.letterhead_settings, name="letterhead_settings"),
    path("letters/<int:pk>/dispatch/", letter_registry_views.dispatch_outgoing_letter, name="letter_dispatch"),
    path("letters/<int:pk>/print/", letter_registry_views.print_outgoing_letter, name="letter_print"),
    path("letters/drafts/", views.letter_draft_list, name = "letter_draft_list"),
    path("letters/<int:pk>/", views.letter_detail, name = "letter_detail"),
    path("letters/<int:pk>/register/", views.letter_register, name = "letter_register"),
    path("letters/<int:pk>/attachments/", views.letter_upload_attachments, name = "letter_upload_attachments"),
    path("deliveries/<int:pk>/", views.delivery_detail, name = "delivery_detail"),
path(
    "deliveries/<int:pk>/cancel-letter/",
    views.delivery_cancel_letter,
    name="delivery_cancel_letter",
),
    path("deliveries/<int:pk>/route/", views.route_delivery, name = "route_delivery"),
    path("deliveries/<int:pk>/assign/", views.assign_delivery, name = "assign_delivery"),
    path("deliveries/<int:pk>/return/", views.delivery_return, name = "delivery_return"),
    path("deliveries/<int:pk>/action/<str:action>/", views.delivery_action, name = "delivery_action"),
    path("deliveries/<int:delivery_id>/attachments/<int:attachment_id>/download/", views.attachment_download,
         name = "attachment_download"),
    path("management/", management_dashboard, name = "management_dashboard"),
    path("deliveries/<int:pk>/send-to-member/", member_delivery_views.send_to_member, name = "send_to_member"),

path(
    "online-requests/export/",
    online_request_export_views.export_requests_csv,
    name="online_request_export",
),
path(
    "online-requests/dashboard/",
    online_request_dashboard_views.online_request_dashboard,
    name="online_request_dashboard",
),
path("online-request-notifications/", online_request_notification_views.notifications_list, name="online_request_notifications"),
path("online-request-notifications/<int:pk>/open/", online_request_notification_views.open_notification, name="online_request_notification_open"),
path("online-request-notifications/mark-all-read/", online_request_notification_views.mark_all_notifications_read, name="online_request_notifications_mark_all_read"),
path(
    "online-requests/",
    online_request_views.request_list,
    name="online_request_list",
),
path(
    "online-requests/<int:pk>/print/",
    online_request_views.request_print,
    name="online_request_print",
),
path(
    "online-requests/<int:pk>/pdf/",
    online_request_views.request_pdf,
    name="online_request_pdf",
),
path(
    "online-requests/<int:pk>/route/",
    online_request_views.route_request,
    name="online_request_route",
),
path("online-requests/<int:pk>/report/", online_request_action_views.submit_employee_report, name="online_request_employee_report"),
path("online-requests/<int:pk>/president-decision/", online_request_action_views.president_decision, name="online_request_president_decision"),
path(
    "online-requests/<int:pk>/",
    online_request_views.request_detail,
    name="online_request_detail",
),
path(
    "online-requests/<int:pk>/review/",
    online_request_views.start_review,
    name="online_request_start_review",
),
path(
    "online-requests/<int:pk>/register/",
    online_request_views.register_request,
    name="online_request_register",
),
path(
    "online-requests/<int:pk>/reject/",
    online_request_views.reject_request,
    name="online_request_reject",
),
path(
    "online-requests/<int:pk>/rejection-sms/retry/",
    online_request_views.retry_rejection_sms,
    name="online_request_rejection_sms_retry",
),
path("online-requests/<int:pk>/return/", online_request_correction_views.return_for_correction, name="online_request_return"),
path(
    "online-requests/<int:pk>/attachments/<int:attachment_id>/download/",
    online_request_views.download_attachment,
    name="online_request_attachment_download",
),

    path("deliveries/<int:pk>/edit-letter/", views.edit_delivery_letter, name="edit_delivery_letter"),
path(
    "deliveries/<int:pk>/members/search/",
    member_delivery_views.search_members,
    name="member_search",
),
    path("online-requests/<int:pk>/attachments/archive/", online_request_archive_views.download_archive, name="online_request_attachment_archive"),
path(
    "management/export.xlsx",
    management_dashboard_export,
    name="management_dashboard_export",
),

    path("management/online-request-templates/", online_request_template_management_views.online_request_template_list, name="online_request_template_list"),
    path("management/online-request-templates/new/", online_request_template_management_views.online_request_template_create, name="online_request_template_create"),
    path("management/online-request-templates/<int:pk>/edit/", online_request_template_management_views.online_request_template_edit, name="online_request_template_edit"),
    path("management/online-request-templates/<int:pk>/toggle/", online_request_template_management_views.online_request_template_toggle, name="online_request_template_toggle"),
    # HMB_PWA_STAFF_NOTIFICATION_URLS_V1
    path("staff-notifications/", staff_delivery_notification_views.notifications_list, name="staff_delivery_notifications"),
    path("staff-notifications/<int:pk>/open/", staff_delivery_notification_views.open_notification, name="staff_delivery_notification_open"),
    path("staff-notifications/mark-all-read/", staff_delivery_notification_views.mark_all_read, name="staff_delivery_notifications_mark_all_read"),

]

# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
