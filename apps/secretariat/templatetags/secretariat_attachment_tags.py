from django import template

register = template.Library()


@register.filter
def without_signature_attachment(attachments):
    """Return ordinary lawyer attachments, excluding the stored signature image."""
    if attachments is None:
        return ()

    # Related managers are passed as a queryset by the template (.all).
    exclude = getattr(attachments, "exclude", None)
    if callable(exclude):
        return exclude(original_name="امضای وکیل.png")

    try:
        return [
            item for item in attachments
            if getattr(item, "original_name", None) != "امضای وکیل.png"
        ]
    except TypeError:
        return ()
