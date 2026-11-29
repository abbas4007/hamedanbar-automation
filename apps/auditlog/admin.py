from django.contrib import admin

from .models import AuditEvent


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "actor_username_snapshot",
        "action",
        "target_summary",
        "ip_address",
        "result",
        "source",
    )
    list_filter = ("category", "action", "result", "source", "created_at")
    search_fields = (
        "actor_username_snapshot",
        "actor_id_snapshot",
        "target_app",
        "target_model",
        "target_object_id",
        "target_label",
        "action",
        "summary",
        "ip_address",
        "route_name",
    )
    date_hierarchy = "created_at"
    ordering = ("-created_at", "-pk")
    list_select_related = ("actor",)
    list_per_page = 50
    show_full_result_count = False
    actions = None

    readonly_fields = (
        "event_id", "created_at", "actor", "actor_id_snapshot",
        "actor_username_snapshot", "action", "category", "result", "summary",
        "target_app", "target_model", "target_object_id", "target_label",
        "ip_address", "ip_source", "user_agent", "http_method", "route_name",
        "request_path", "request_id", "source", "changed_fields", "changes", "metadata",
    )
    fieldsets = (
        ("رویداد", {"fields": ("event_id", "created_at", "action", "category", "result", "summary", "source")}),
        ("انجام‌دهنده", {"fields": ("actor", "actor_id_snapshot", "actor_username_snapshot", "ip_address", "ip_source", "user_agent")}),
        ("رکورد هدف", {"fields": ("target_app", "target_model", "target_object_id", "target_label", "changed_fields", "changes")}),
        ("درخواست", {"fields": ("http_method", "route_name", "request_path", "request_id", "metadata")}),
    )

    def target_summary(self, obj):
        return obj.target_label or f"{obj.target_app}.{obj.target_model} #{obj.target_object_id}"
    target_summary.short_description = "رکورد هدف"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return bool(
            request.user.is_active
            and (request.user.is_superuser or request.user.has_perm("auditlog.view_auditlog_sensitive"))
        )
