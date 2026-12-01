from django import template
from django.core.exceptions import PermissionDenied

from apps.secretariat.management_report_access import (
    get_management_report_scope,
)
register = template.Library()

EMPLOYEES_GROUP_NAME = "Employees"
MANAGERS_GROUP_NAME = "Managers"


@register.filter
def can_access_management_dashboard(user):
    try:
        get_management_report_scope(user)
        return True
    except PermissionDenied:
        return False