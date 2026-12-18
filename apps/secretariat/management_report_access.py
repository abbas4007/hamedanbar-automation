from django.core.exceptions import PermissionDenied

from apps.organizations.models import Association, OrganizationalUnit
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.leadership_permissions import active_association_leadership
from apps.organizations.appointment_permissions import active_organizational_appointments

def get_management_report_scope(user):
    """
    دسترسی به گزارش مدیریتی:
    - Superuser: تمام کانون‌های فعال
    - President / Internal Manager: تمام واحدهای کانون‌هایی که در آن‌ها سمت فعال دارند
    - سایر کاربران: بدون دسترسی
    """

    if (
        not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
    ):
        raise PermissionDenied("حساب کاربری فعال نیست.")

    if user.is_superuser:
        active_association_ids = Association.objects.filter(
            is_active=True,
        ).values_list("pk", flat=True)

        scope_label = "تمام واحدهای کانون‌های فعال"


    else :

        # Internal Manager: employee leadership assignment.

        internal_leadership = active_association_leadership(user).filter(

            role = AssociationLeadershipAssignment.Role.INTERNAL_MANAGER

        )

        # President: professional organizational appointment.

        president_appointments = active_organizational_appointments(

            user,

            position_code = "president",

        )

        active_association_ids = set(

            internal_leadership.values_list("association_id", flat = True)

        )

        active_association_ids.update(

            appointment.association_id

            for appointment in president_appointments

        )

        if not active_association_ids :
            raise PermissionDenied(

                "فقط رئیس و مدیر داخلی کانون به گزارش مدیریتی دسترسی دارند."

            )

        scope_label = "تمام واحدهای کانون‌های دارای سمت مدیریتی فعال"

    units = (
        OrganizationalUnit.objects.filter(
            association_id__in=active_association_ids,
            association__is_active=True,
            is_active=True,
        )
        .select_related("association")
        .distinct()
        .order_by("association__name", "name")
    )

    return {
        # این پرچم در گزارش‌های فعلی برای نمایش آمار درخواست‌های آنلاین
        # و شیت‌های مربوط به آن استفاده می‌شود.
        "is_global_manager": True,
        "active_association_ids": active_association_ids,
        "units": units,
        "unit_ids": units.values_list("pk", flat=True),
        "scope_label": scope_label,
    }