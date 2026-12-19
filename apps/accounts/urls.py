from django.urls import path
from . import staff_permission_views
from . import views
from . import staff_views
from . import staff_profile_photo_windows
from apps.members import portal_views as member_portal_views
from apps.members import lawyer_portal_views
from apps.members import online_request_views
from apps.members import online_request_correction_views
from apps.members import online_request_archive_views
from apps.members import notification_views
from . import staff_lawyer_views
from . import staff_lawyer_photo_views
from . import staff_password_reset_views
from . import staff_member_profile_views
from . import staff_organization_views

app_name = "accounts"

urlpatterns = [
    path("staff/management/", staff_organization_views.staff_management_home, name="staff_management_home"),
    path("staff/management/associations/", staff_organization_views.staff_association_list, name="staff_associations"),
    path("staff/management/associations/new/", staff_organization_views.staff_association_create, name="staff_association_create"),
    path("staff/management/associations/<int:pk>/edit/", staff_organization_views.staff_association_edit, name="staff_association_edit"),
    path("staff/management/units/", staff_organization_views.staff_org_unit_list, name="staff_org_units"),
    path("staff/management/units/new/", staff_organization_views.staff_org_unit_create, name="staff_org_unit_create"),
    path("staff/management/units/<int:pk>/edit/", staff_organization_views.staff_org_unit_edit, name="staff_org_unit_edit"),
    path("staff/management/units/<int:pk>/deactivate/", staff_organization_views.staff_org_unit_deactivate, name="staff_org_unit_deactivate"),
    path("staff/management/memberships/", staff_organization_views.staff_membership_list, name="staff_memberships"),
    path("staff/management/memberships/new/", staff_organization_views.staff_membership_create, name="staff_membership_create"),
    path("staff/management/memberships/<int:pk>/", staff_organization_views.staff_membership_detail, name="staff_membership_detail"),
    path("staff/management/memberships/<int:pk>/edit/", staff_organization_views.staff_membership_edit, name="staff_membership_edit"),
    path("staff/management/memberships/<int:pk>/deactivate/", staff_organization_views.staff_membership_deactivate, name="staff_membership_deactivate"),
    path("staff/management/assignments/new/", staff_organization_views.staff_unit_assignment_create, name="staff_unit_assignment_create"),
    path("staff/management/memberships/<int:membership_id>/transfer-primary/", staff_organization_views.staff_primary_assignment_transfer, name="staff_primary_assignment_transfer"),
    path("staff/management/assignments/<int:pk>/end/", staff_organization_views.staff_unit_assignment_end, name="staff_unit_assignment_end"),
    path("staff/management/assignments/<int:pk>/title/", staff_organization_views.staff_unit_assignment_title_update, name="staff_unit_assignment_title_update"),
    path("staff/management/positions/", staff_organization_views.staff_org_position_list, name="staff_org_positions"),
    path("staff/management/positions/new/", staff_organization_views.staff_org_position_create, name="staff_org_position_create"),
    path("staff/management/positions/<int:pk>/edit/", staff_organization_views.staff_org_position_edit, name="staff_org_position_edit"),
    path("staff/management/positions/<int:pk>/deactivate/", staff_organization_views.staff_org_position_deactivate, name="staff_org_position_deactivate"),
    path("staff/management/appointments/", staff_organization_views.staff_org_appointment_list, name="staff_org_appointments"),
    # HMB_ORG_MEMBER_APPOINTMENT_SEARCH_V1
    path("staff/management/appointments/member-search/", staff_organization_views.staff_org_member_search, name="staff_org_member_search"),
    path("staff/management/appointments/new/", staff_organization_views.staff_org_appointment_create, name="staff_org_appointment_create"),
    path("staff/management/appointments/<int:pk>/end/", staff_organization_views.staff_org_appointment_end, name="staff_org_appointment_end"),
    path("staff/management/leadership/", staff_organization_views.staff_org_leadership_list, name="staff_org_leadership"),
    path("staff/management/leadership/new/", staff_organization_views.staff_org_leadership_create, name="staff_org_leadership_create"),
    path("staff/management/leadership/<int:pk>/end/", staff_organization_views.staff_org_leadership_end, name="staff_org_leadership_end"),
    path("staff/management/reception-settings/", staff_organization_views.staff_reception_setting_list, name="staff_reception_settings"),
    path("staff/management/reception-settings/new/", staff_organization_views.staff_reception_setting_create, name="staff_reception_setting_create"),
    path("staff/management/reception-settings/<int:pk>/edit/", staff_organization_views.staff_reception_setting_edit, name="staff_reception_setting_edit"),
    path("staff/management/security/otp-codes/", staff_organization_views.staff_otp_audit, name="staff_otp_audit"),
    path("staff/management/security/development-sms/", staff_organization_views.staff_development_sms, name="staff_development_sms"),
    path("staff/login/", views.staff_login, name = "staff_login"),
    path("lawyer/login/", views.lawyer_login, name = "lawyer_login"),
    path("lawyer/verify-otp/", views.verify_otp, name = "verify_otp"),
    path("lawyer/resend-otp/", views.resend_otp, name = "resend_otp"),
    path("logout/", views.logout_view, name = "logout"),
    path("staff/users/", staff_views.staff_user_list, name = "staff_users"),
    path("staff/users/create/", staff_views.staff_user_create, name = "staff_user_create"),
    path("staff/users/<int:pk>/edit/", staff_views.staff_user_update, name = "staff_user_update"),
    path("staff/users/<int:pk>/toggle-active/", staff_views.staff_user_toggle_active,
         name = "staff_user_toggle_active"),
    path(
        "staff/permissions/",
        staff_permission_views.staff_permission_matrix,
        name = "staff_permissions",
    ),
    path("dashboard/", lawyer_portal_views.dashboard, name = "lawyer_dashboard"),
    path("lawyer/portal/", lawyer_portal_views.dashboard, name = "lawyer_portal_home"),
    path("lawyer/profile/", lawyer_portal_views.profile, name = "lawyer_profile"),
    path("lawyer/profile/photo/", lawyer_portal_views.profile_photo, name = "lawyer_profile_photo"),
    path("lawyer/inbox/", member_portal_views.lawyer_inbox, name = "lawyer_inbox"),
    path(
        "lawyer/inbox/<int:pk>/",
        member_portal_views.lawyer_delivery_detail,
        name = "lawyer_delivery_detail",
    ),
    path(
        "lawyer/inbox/<int:delivery_id>/attachments/<int:attachment_id>/download/",
        member_portal_views.lawyer_attachment_download,
        name = "lawyer_attachment_download",
    ),
    
    # Online requests submitted by lawyers
    path(
        "lawyer/requests/",
        online_request_views.my_requests,
        name = "lawyer_online_requests",
    ),
    path(
        "lawyer/requests/new/",
        online_request_views.new_request,
        name = "lawyer_online_request_new",
    ),
    path(
        "lawyer/requests/<int:pk>/print/",
        online_request_views.request_print,
        name = "lawyer_online_request_print",
    ),
    path(
        "lawyer/requests/<int:pk>/pdf/",
        online_request_views.request_pdf,
        name = "lawyer_online_request_pdf",
    ),
    path("lawyer/requests/<int:pk>/correction/", online_request_correction_views.submit_correction,
         name = "lawyer_online_request_correction"),
    path(
        "lawyer/requests/<int:pk>/",
        online_request_views.request_detail,
        name = "lawyer_online_request_detail",
    ),
    path(
        "lawyer/requests/<int:pk>/attachments/<int:attachment_id>/download/",
        online_request_views.download_attachment,
        name = "lawyer_online_request_attachment_download",
    ),

    path("lawyer/notifications/", notification_views.notifications_list, name = "lawyer_notifications"),
    path("lawyer/notifications/<int:pk>/open/", notification_views.open_notification,
         name = "lawyer_notification_open"),
    path("lawyer/notifications/mark-all-read/", notification_views.mark_all_notifications_read,
         name = "lawyer_notifications_mark_all_read"),
    path("lawyer/requests/<int:pk>/attachments/archive/", online_request_archive_views.download_archive,
         name = "lawyer_online_request_attachment_archive"),

    path(
        "staff/profile-photo-windows/",
        staff_profile_photo_windows.profile_photo_window_list,
        name = "profile_photo_windows",
    ),
    path(
        "staff/profile-photo-windows/<int:pk>/edit/",
        staff_profile_photo_windows.profile_photo_window_edit,
        name = "profile_photo_window_edit",
    ),
    path(
        "staff/profile-photo-windows/<int:pk>/delete/",
        staff_profile_photo_windows.profile_photo_window_delete,
        name = "profile_photo_window_delete",
    ),
    path(
        "staff/lawyers/",
        staff_lawyer_views.staff_lawyer_management,
        name = "staff_lawyers",
    ),
    path(
        "staff/lawyers/import/commit/",
        staff_lawyer_views.staff_lawyer_import_commit,
        name = "staff_lawyer_import_commit",
    ),
    path(
        "staff/lawyers/photos/",
        staff_lawyer_photo_views.staff_lawyer_photo_management,
        name = "staff_lawyer_photos",
    ),
    path(
        "staff/lawyers/photos/chunk/",
        staff_lawyer_photo_views.staff_lawyer_photo_chunk_upload,
        name = "staff_lawyer_photo_chunk_upload",
    ),
    path(
        "staff/lawyers/photos/<str:token>/preview/",
        staff_lawyer_photo_views.staff_lawyer_photo_preview,
        name = "staff_lawyer_photo_preview",
    ),
    path(
        "staff/lawyers/photos/commit/",
        staff_lawyer_photo_views.staff_lawyer_photo_commit,
        name = "staff_lawyer_photo_commit",
    ),
    path(
        "staff/lawyers/photos/cancel/",
        staff_lawyer_photo_views.staff_lawyer_photo_cancel,
        name = "staff_lawyer_photo_cancel",
    ),
    path(
        "staff/password-reset/",
        staff_password_reset_views.staff_password_reset_request,
        name = "staff_password_reset_request",
    ),
    path(
        "staff/password-reset/verify/",
        staff_password_reset_views.staff_password_reset_verify,
        name = "staff_password_reset_verify",
    ),
    path(
        "staff/password-reset/new-password/",
        staff_password_reset_views.staff_password_reset_new_password,
        name = "staff_password_reset_new_password",
    ),
    path(
        "staff/member-profiles/",
        staff_member_profile_views.staff_member_profile_list,
        name = "staff_member_profiles",
    ),
    path(
        "staff/member-profiles/<int:pk>/",
        staff_member_profile_views.staff_member_profile_detail,
        name = "staff_member_profile_detail",
    ),

]
