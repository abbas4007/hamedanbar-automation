"""Reusable pagination helpers for staff and member correspondence lists."""
from __future__ import annotations

from django import template
from django.http import QueryDict

register = template.Library()


@register.simple_tag
def pagination_url(request, page_number, page_param="page"):
    """Preserve active filters while changing only the selected page."""
    params = request.GET.copy() if request is not None else QueryDict(mutable=True)
    params[str(page_param or "page")] = str(page_number)
    return f"?{params.urlencode()}"


@register.simple_tag
def pagination_page_items(page_obj):
    """Return a compact page range with explicit ellipsis markers."""
    page_range = page_obj.paginator.get_elided_page_range(
        number=page_obj.number, on_each_side=2, on_ends=1
    )
    return [
        {"number": item, "is_ellipsis": False}
        if isinstance(item, int)
        else {"number": None, "is_ellipsis": True}
        for item in page_range
    ]
