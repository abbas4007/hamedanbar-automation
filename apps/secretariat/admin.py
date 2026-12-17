from django.contrib import admin
from .models import (
    Delivery,
    DeliveryEvent,
    Letter,
    LetterAttachment,
    OnlineRequestTemplate,
    OnlineRequestReceptionSetting,
    OnlineRequestAction,
    AssociationLetterheadSettings,
)

class ReadOnlyWorkflowAdmin(admin.ModelAdmin):
    """Sensitive workflow records are inspectable only by a superuser.

    Operational users must use the scoped application views, which apply
    association, unit, delivery and confidentiality policies. Django Admin
    is intentionally not an alternate route around those policies.
    """

    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)

    @staticmethod
    def _superuser_only(request):
        user = getattr(request, "user", None)
        return bool(
            user
            and getattr(user, "is_authenticated", False)
            and getattr(user, "is_active", False)
            and getattr(user, "is_superuser", False)
        )

    def has_module_permission(self, request):
        return self._superuser_only(request)

    def has_view_permission(self, request, obj=None):
        return self._superuser_only(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        # These records are for inspection only; even superusers use the
        # application services for any permitted state-changing operation.
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class LetterAttachmentInline(admin.TabularInline):
    model = LetterAttachment
    extra = 0
    can_delete = False
    fields = ("original_name", "content_type", "size", "sha256", "uploaded_by", "uploaded_at")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Letter)
class LetterAdmin(ReadOnlyWorkflowAdmin):
    list_display = ("registration_number", "subject", "association", "direction", "recipient_organization", "issue_date", "beneficiary_name", "status", "priority", "dispatch_date", "dispatch_method", "confidentiality", "registered_at")
    list_filter = ("association", "direction", "status", "priority", "dispatch_method", "confidentiality")
    search_fields = (
        "registration_number", "subject", "sender_name", "sender_reference_number", "recipient_name", "recipient_organization", "recipient_department", "beneficiary_name", "beneficiary_license_number", "signatory_name", "registry_note", "dispatch_tracking_number",
        "deliveries__child_deliveries__recipient_user__member_profile__membership_number",
    )
    list_select_related = ("association", "created_by", "registered_by", "origin_unit")
    inlines = (LetterAttachmentInline,)
    date_hierarchy = "created_at"


@admin.register(Delivery)
class DeliveryAdmin(ReadOnlyWorkflowAdmin):
    list_display = ("id", "letter", "recipient_unit", "recipient_user", "status", "assigned_by", "sent_at")
    list_filter = ("status", "recipient_unit__association", "recipient_unit")
    search_fields = (
        "letter__registration_number", "letter__subject", "recipient_user__username",
        "recipient_unit__name", "recipient_user__member_profile__membership_number",
        "parent_delivery__child_deliveries__recipient_user__member_profile__membership_number",
    )
    list_select_related = ("letter", "recipient_unit", "recipient_user", "assigned_by")
    date_hierarchy = "sent_at"


@admin.register(LetterAttachment)
class LetterAttachmentAdmin(ReadOnlyWorkflowAdmin):
    fields = ("letter", "original_name", "content_type", "size", "sha256", "uploaded_by", "uploaded_at")
    readonly_fields = fields

    def get_readonly_fields(self, request, obj=None):
        return self.fields

    list_display = ("original_name", "letter", "size", "uploaded_by", "uploaded_at")
    search_fields = ("original_name", "letter__registration_number", "letter__subject")
    list_select_related = ("letter", "uploaded_by")


@admin.register(DeliveryEvent)
class DeliveryEventAdmin(ReadOnlyWorkflowAdmin):
    list_display = ("delivery", "event_type", "actor", "occurred_at", "ip_address")
    list_filter = ("event_type", "occurred_at")
    search_fields = (
        "delivery__letter__registration_number", "delivery__letter__subject",
        "description", "actor__username",
        "delivery__recipient_user__member_profile__membership_number",
        "delivery__parent_delivery__child_deliveries__recipient_user__member_profile__membership_number",
    )
    list_select_related = ("delivery", "actor")
    date_hierarchy = "occurred_at"

@admin.register(OnlineRequestTemplate)
class OnlineRequestTemplateAdmin(admin.ModelAdmin):
    list_display = ("title", "code", "category", "is_active", "sort_order", "version", "updated_at")
    list_filter = ("category", "is_active")
    search_fields = ("title", "code", "description", "default_subject")
    ordering = ("category", "sort_order", "title")
    readonly_fields = ("version", "created_at", "updated_at")
    fieldsets = (
        ("مشخصات قالب", {"fields": ("title", "code", "category", "description", "is_active", "sort_order")}),
        ("متن پیش‌فرض", {"fields": ("default_subject", "body_template")}),
        ("فرم هوشمند", {"fields": ("fields_schema", "required_documents")}),
        ("سوابق", {"fields": ("version", "created_at", "updated_at"), "classes": ("collapse",)}),
    )

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj is not None:
            fields.append("code")
        return tuple(fields)

    def save_model(self, request, obj, form, change):
        if change:
            previous = OnlineRequestTemplate.objects.get(pk=obj.pk)
            tracked_fields = ("title", "category", "description", "default_subject", "body_template", "fields_schema", "required_documents", "is_active", "sort_order")
            if any(getattr(previous, name) != getattr(obj, name) for name in tracked_fields):
                obj.version = previous.version + 1
        super().save_model(request, obj, form, change)
@admin.register(OnlineRequestReceptionSetting)
class OnlineRequestReceptionSettingAdmin(admin.ModelAdmin):
    list_display = (
        "association",
        "receptionist",
        "updated_by",
        "updated_at",
    )

    list_select_related = (
        "association",
        "receptionist",
        "updated_by",
    )

    readonly_fields = ("updated_at",)

    def save_model(self, request, obj, form, change):
        obj.updated_by = request.user
        # The model schedules one post-commit synchronization. Do not duplicate it here.
        super().save_model(request, obj, form, change)

    def has_delete_permission(self, request, obj=None):
        # Reception settings should be changed, not deleted.
        return False

@admin.register(AssociationLetterheadSettings)
class AssociationLetterheadSettingsAdmin(ReadOnlyWorkflowAdmin):
    list_display = ("association", "president_name", "president_title", "updated_by", "updated_at")
    search_fields = ("association__name", "president_name", "president_title")
    list_select_related = ("association", "updated_by")


@admin.register(OnlineRequestAction)
class OnlineRequestActionAdmin(ReadOnlyWorkflowAdmin):
    list_display = ("online_request", "action_type", "actor", "recipient_user", "decision", "occurred_at")
    list_filter = ("action_type", "decision", "occurred_at")
    search_fields = ("online_request__reference_code", "online_request__subject", "body", "actor__username", "recipient_user__username")
    list_select_related = ("online_request", "actor", "recipient_user", "actor_appointment", "recipient_appointment")
    date_hierarchy = "occurred_at"

# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
