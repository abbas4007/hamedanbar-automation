from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import FieldDoesNotExist
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.managers import (
    LEGACY_LAWYERS_GROUP_NAME,
    MEMBERS_GROUP_NAME,
)
from apps.accounts.member_import import resolve_member_profile_config


class Command(BaseCommand):
    help = (
        "Create missing MemberProfile records and repair empty member_type "
        "for existing accounts. Dry-run is the default; pass --commit to write."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--profile-model",
            default="members.MemberProfile",
            help="Label مدل پرونده عضویت؛ پیش‌فرض members.MemberProfile",
        )

        parser.add_argument(
            "--group",
            action="append",
            default=None,
            help=(
                "نام گروه کاربران هدف. امکان تکرار گزینه وجود دارد. "
                "در حالت پیش‌فرض Members و Lawyers بررسی می‌شوند."
            ),
        )

        parser.add_argument(
            "--user-field",
            default=None,
            help="نام فیلد ارتباط OneToOne به User",
        )

        parser.add_argument(
            "--member-type",
            required=True,
            choices=("lawyer", "trainee"),
            help="نوع پرونده‌ای که باید ایجاد یا تکمیل شود.",
        )

        parser.add_argument(
            "--commit",
            action="store_true",
            help="ثبت واقعی تغییرات در دیتابیس",
        )

    def handle(self, *args, **options):
        config = resolve_member_profile_config(
            options["profile_model"],
            user_field_name=options["user_field"],
            require_identifiers=False,
        )

        try:
            member_type_field = config.model._meta.get_field(
                "member_type"
            )
        except FieldDoesNotExist as exc:
            raise CommandError(
                "مدل پرونده عضویت دارای فیلد member_type نیست."
            ) from exc

        member_type = options["member_type"]

        allowed_types = {
            str(value)
            for value, label in member_type_field.choices
        }

        if member_type not in allowed_types:
            raise CommandError(
                f"نوع عضو {member_type!r} در choices مدل تعریف نشده است."
            )

        # اگر کاربر گروهی تعیین نکرده باشد، گروه جدید و گروه قدیمی بررسی می‌شوند.
        requested_group_names = options["group"] or [
            MEMBERS_GROUP_NAME,
            LEGACY_LAWYERS_GROUP_NAME,
        ]

        # حذف نام‌های تکراری، بدون تغییر ترتیب.
        requested_group_names = list(
            dict.fromkeys(
                name.strip()
                for name in requested_group_names
                if name and name.strip()
            )
        )

        existing_group_names = set(
            Group.objects.filter(
                name__in=requested_group_names
            ).values_list("name", flat=True)
        )

        group_names = [
            name
            for name in requested_group_names
            if name in existing_group_names
        ]

        missing_groups = [
            name
            for name in requested_group_names
            if name not in existing_group_names
        ]

        if missing_groups:
            self.stdout.write(
                self.style.WARNING(
                    "گروه‌های زیر وجود ندارند و بررسی نمی‌شوند: "
                    + "، ".join(missing_groups)
                )
            )

        if not group_names:
            self.stdout.write(
                self.style.WARNING(
                    "هیچ‌یک از گروه‌های هدف در دیتابیس وجود ندارد؛ "
                    "عملیاتی انجام نشد."
                )
            )
            return

        User = get_user_model()

        users = list(
            User._default_manager
            .filter(groups__name__in=group_names)
            .distinct()
            .order_by("pk")
        )

        profile_lookup = {
            f"{config.user_field.name}__in": users,
        }

        profiles = config.model.objects.filter(**profile_lookup)

        profiles_by_user_id = {
            getattr(profile, config.user_attname): profile
            for profile in profiles
        }

        to_create = []
        to_repair = []
        conflicts = []

        for user in users:
            profile = profiles_by_user_id.get(user.pk)

            if profile is None:
                to_create.append(user)
                continue

            current_type = getattr(
                profile,
                member_type_field.name,
                None,
            )

            if current_type in (None, ""):
                to_repair.append(user)

            elif current_type != member_type:
                conflicts.append(
                    (
                        user.pk,
                        user.username,
                        current_type,
                    )
                )

        self.stdout.write(
            f"مدل پرونده: {config.model._meta.label}"
        )
        self.stdout.write(
            f"فیلد ارتباط کاربر: {config.user_field.name}"
        )
        self.stdout.write(
            f"گروه‌های هدف: {', '.join(group_names)}"
        )
        self.stdout.write(
            f"نوع عضو موردنظر: {member_type}"
        )
        self.stdout.write(
            f"حساب‌های بررسی‌شده: {len(users)}"
        )
        self.stdout.write(
            f"پرونده‌های جدید: {len(to_create)}"
        )
        self.stdout.write(
            f"پرونده‌های نیازمند اصلاح: {len(to_repair)}"
        )
        self.stdout.write(
            f"تعارض نوع عضویت: {len(conflicts)}"
        )

        self.stdout.write(
            self.style.WARNING(
                "\nتوجه: گروه فقط حساب‌ها را انتخاب می‌کند؛ "
                "نوع عضویت پرونده‌های جدید از گزینه --member-type "
                "گرفته می‌شود. پیش از ثبت، نوع واقعی تمام حساب‌های "
                "انتخاب‌شده را کنترل کن."
            )
        )

        if conflicts:
            self.stdout.write(
                self.style.WARNING("\nپرونده‌های دارای تعارض:")
            )

            for user_id, username, current_type in conflicts[:100]:
                self.stdout.write(
                    f"  User ID={user_id} | {username} | "
                    f"نوع فعلی: {current_type}"
                )

            if len(conflicts) > 100:
                self.stdout.write(
                    f"  ... و {len(conflicts) - 100} مورد دیگر"
                )

        # پیش‌نمایش، رفتار پیش‌فرض است.
        if not options["commit"]:
            self.stdout.write(
                self.style.WARNING(
                    "\nپیش‌نمایش تمام شد؛ دیتابیس تغییر نکرد."
                )
            )
            return

        if conflicts:
            raise CommandError(
                "به علت وجود تعارض نوع عضویت، عملیات انجام نشد. "
                "ابتدا پرونده‌های متعارض را بررسی کن."
            )

        if not to_create and not to_repair:
            self.stdout.write(
                self.style.SUCCESS(
                    "تمام پرونده‌ها از نظر نوع عضویت صحیح هستند."
                )
            )
            return

        created = 0
        repaired = 0

        try:
            with transaction.atomic():
                for user in users:
                    lookup = {
                        config.user_field.name: user,
                    }

                    profile = (
                        config.model.objects
                        .select_for_update()
                        .filter(**lookup)
                        .first()
                    )

                    if profile is None:
                        profile = config.model(
                            **lookup,
                            **{
                                member_type_field.name: member_type,
                            },
                        )

                        profile.full_clean()
                        profile.save()

                        created += 1
                        continue

                    current_type = getattr(
                        profile,
                        member_type_field.name,
                        None,
                    )

                    if current_type in (None, ""):
                        setattr(
                            profile,
                            member_type_field.name,
                            member_type,
                        )

                        profile.full_clean()
                        profile.save()

                        repaired += 1

                    elif current_type != member_type:
                        raise ValueError(
                            f"تعارض نوع عضویت برای کاربر {user.pk}"
                        )

        except Exception as exc:
            raise CommandError(
                "عملیات ناموفق بود؛ تمام تغییرات این اجرا بازگردانی شد. "
                f"جزئیات: {exc}"
            ) from exc

        self.stdout.write(
            self.style.SUCCESS(
                "\nعملیات با موفقیت انجام شد."
            )
        )
        self.stdout.write(
            f"پرونده جدید: {created}"
        )
        self.stdout.write(
            f"پرونده اصلاح‌شده: {repaired}"
        )