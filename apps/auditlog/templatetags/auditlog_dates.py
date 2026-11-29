from django import template

from ..jalali_dates import format_jalali_date, format_jalali_datetime, format_jalali_time

register = template.Library()


@register.filter(name="jalali_date")
def jalali_date(value):
    return format_jalali_date(value)


@register.filter(name="jalali_time")
def jalali_time(value):
    return format_jalali_time(value)


@register.filter(name="jalali_datetime")
def jalali_datetime(value):
    return format_jalali_datetime(value)


@register.filter(name="fa_digits")
def fa_digits(value):
    from ..jalali_dates import persian_digits
    return persian_digits(value)
