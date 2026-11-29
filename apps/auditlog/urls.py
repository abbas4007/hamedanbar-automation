from django.urls import path

from . import views

app_name = "auditlog"

urlpatterns = [
    path("", views.audit_event_list, name="event_list"),
    path("<uuid:event_id>/", views.audit_event_detail, name="event_detail"),
]
