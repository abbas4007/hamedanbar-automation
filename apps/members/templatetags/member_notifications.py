from django import template

from apps.members.notification_tags import member_notification_summary

register = template.Library()
register.simple_tag(member_notification_summary)
