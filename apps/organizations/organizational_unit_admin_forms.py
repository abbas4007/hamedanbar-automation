from django import forms
from django.db.models import Q

from .models import Association, OrganizationalUnit


class OrganizationalUnitAdminForm(forms.ModelForm):
    """Clear, association-aware admin form for the organizational tree."""

    class Meta:
        model = OrganizationalUnit
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        association_field = self.fields.get("association")
        active_associations = Association.objects.filter(is_active=True).order_by("name")

        if association_field is not None:
            association_queryset = active_associations
            if self.instance.pk and self.instance.association_id:
                association_queryset = Association.objects.filter(
                    Q(is_active=True) | Q(pk=self.instance.association_id)
                ).order_by("name")
            association_field.queryset = association_queryset
            association_field.label = "کانون"
            association_field.help_text = (
                "در سامانه تک‌کانونی، کانون فعال به‌صورت پیش‌فرض انتخاب می‌شود."
            )

        association_id = self._selected_association_id(active_associations)
        if association_field is not None and association_id and not self.is_bound:
            if not self.instance.pk and not self.initial.get("association"):
                self.initial["association"] = association_id

        parent_field = self.fields.get("parent")
        if parent_field is not None:
            parent_filter = Q(is_active=True)
            if self.instance.parent_id:
                parent_filter |= Q(pk=self.instance.parent_id)
            parents = OrganizationalUnit.objects.select_related(
                "association"
            ).filter(parent_filter)
            if association_id:
                parents = parents.filter(association_id=association_id)

            if self.instance.pk:
                parents = parents.exclude(pk__in=self._self_and_descendant_ids())

            parent_field.queryset = parents.order_by("name")
            parent_field.label = "واحد بالادستی"
            parent_field.empty_label = "بدون واحد بالادستی (واحد ریشه)"
            parent_field.help_text = (
                "برای واحدهای اصلی مانند دبیرخانه، دادسرا یا هیئت‌مدیره خالی بگذارید."
            )

        if "unit_type" in self.fields:
            self.fields["unit_type"].label = "نوع واحد سازمانی"
            self.fields["unit_type"].help_text = (
                "نوع واحد برای دسته‌بندی و کنترل ارجاع‌ها استفاده می‌شود."
            )
        if "is_routable" in self.fields:
            self.fields["is_routable"].label = "قابل ارجاع در گردش نامه"
            self.fields["is_routable"].help_text = (
                "واحدهای گروهی/ساختاری که صندوق دریافت نامه ندارند، غیرفعال بمانند."
            )

    def _selected_association_id(self, active_associations):
        association_field = self.fields.get("association")
        if self.is_bound and association_field is not None:
            raw_value = self.data.get(self.add_prefix("association"))
            try:
                return int(raw_value) if raw_value else None
            except (TypeError, ValueError):
                return None

        if self.instance.pk and self.instance.association_id:
            return self.instance.association_id

        initial_value = self.initial.get("association")
        if getattr(initial_value, "pk", None):
            return initial_value.pk
        if initial_value:
            try:
                return int(initial_value)
            except (TypeError, ValueError):
                pass

        # This installation currently operates one association. Select it
        # automatically, while retaining the FK for data integrity.
        if active_associations.count() == 1:
            return active_associations.values_list("pk", flat=True).first()
        return None

    def _self_and_descendant_ids(self):
        """Prevent choosing this unit or any descendant as its own parent."""
        if not self.instance.pk:
            return set()

        result = {self.instance.pk}
        frontier = {self.instance.pk}
        while frontier:
            child_ids = set(
                OrganizationalUnit.objects.filter(parent_id__in=frontier)
                .exclude(pk__in=result)
                .values_list("pk", flat=True)
            )
            if not child_ids:
                break
            result.update(child_ids)
            frontier = child_ids
        return result

