from django import template
from django.utils.safestring import mark_safe

from apps.secretariat.rich_text import sanitize_rich_html

register = template.Library()


@register.filter(name="sanitize_rich_html")
def sanitize_rich_html_filter(value):
    """Render only allow-listed HTML, after sanitizing it at presentation time too."""
    return mark_safe(sanitize_rich_html(value))
