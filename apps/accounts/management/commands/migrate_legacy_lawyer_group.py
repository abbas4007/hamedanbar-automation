"""Safely migrate users from the legacy Lawyers group to Members.

Run without --commit first. The command never creates MemberProfile records;
it only moves group membership after verifying that every legacy account has
an existing member profile.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.managers import MEMBERS_GROUP_NAME, LEGACY_LAWYERS_GROUP_NAME
from apps.members.models import MemberProfile


class Command(BaseCommand):
    help = (
        "Move eligible accounts from the legacy Lawyers group to Members. "
        "Defaults to a dry-run; use --commit to write changes."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Apply the migration. Without this option, only preview changes.",
        )
        parser.add_argument(
            "--keep-legacy-group",
            action="store_true",
            help="Keep the now-empty Lawyers group after moving memberships.",
        )

    def handle(self, *args, **options):
        legacy = Group.objects.filter(name=LEGACY_LAWYERS_GROUP_NAME).first()
        if legacy is None:
            self.stdout.write(self.style.SUCCESS("گروه قدیمی Lawyers وجود ندارد؛ کاری لازم نیست."))
            return

        canonical = Group.objects.filter(name=MEMBERS_GROUP_NAME).first()
        if canonical is None:
            self.stdout.write(
                f"گروه {MEMBERS_GROUP_NAME} وجود ندارد و فقط در صورت اجرای --commit ایجاد خواهد شد."
            )

        # Permissions are not copied implicitly: doing so could grant unintended
        # access to every member. Require manual review if the legacy group has any.
        legacy_permissions = list(legacy.permissions.values_list("codename", flat=True))
        if legacy_permissions:
            raise CommandError(
                "گروه Lawyers هنوز مجوز دارد؛ برای جلوگیری از تغییر ناخواسته دسترسی، "
                "ابتدا مجوزها را بررسی و تعیین تکلیف کن: "
                + ", ".join(legacy_permissions)
            )

        User = get_user_model()
        user_ids = list(legacy.user_set.order_by("pk").values_list("pk", flat=True))
        profiles = {
            profile.user_id: profile
            for profile in MemberProfile.objects.filter(user_id__in=user_ids)
        }
        missing_profile_ids = [user_id for user_id in user_ids if user_id not in profiles]
        staff_ids = list(
            User.objects.filter(pk__in=user_ids)
            .filter(is_staff=True) | User.objects.filter(pk__in=user_ids, is_superuser=True)
        )
        # The queryset union above may contain model instances; normalize to IDs.
        staff_ids = [user.pk for user in staff_ids]

        if missing_profile_ids:
            raise CommandError(
                "مهاجرت متوقف شد؛ برای این حساب‌های عضو گروه Lawyers پرونده MemberProfile وجود ندارد: "
                + ", ".join(map(str, missing_profile_ids))
                + ". ابتدا اطلاعات عضویت آن‌ها را بررسی و تکمیل کن."
            )
        if staff_ids:
            raise CommandError(
                "مهاجرت متوقف شد؛ حساب کارکنان/مدیران در گروه Lawyers هستند: "
                + ", ".join(map(str, staff_ids))
            )

        self.stdout.write(f"حساب‌های گروه قدیمی: {len(user_ids)}")
        self.stdout.write(f"دارای پرونده عضویت: {len(profiles)}")
        already_in_members = 0
        to_move = []
        if canonical is not None:
            members_ids = set(canonical.user_set.filter(pk__in=user_ids).values_list("pk", flat=True))
        else:
            members_ids = set()
        for user_id in user_ids:
            if user_id in members_ids:
                already_in_members += 1
            else:
                to_move.append(user_id)
        self.stdout.write(f"از قبل عضو Members: {already_in_members}")
        self.stdout.write(f"نیازمند انتقال به Members: {len(to_move)}")

        if not options["commit"]:
            self.stdout.write(self.style.WARNING("پیش‌نمایش انجام شد؛ دیتابیس تغییر نکرد."))
            self.stdout.write("برای اجرای واقعی، دستور را با --commit اجرا کن.")
            return

        with transaction.atomic():
            # Re-fetch and revalidate under the write transaction.
            legacy = Group.objects.select_for_update().get(pk=legacy.pk)
            canonical, _ = Group.objects.get_or_create(name=MEMBERS_GROUP_NAME)
            current_ids = list(legacy.user_set.order_by("pk").values_list("pk", flat=True))
            current_profiles = set(
                MemberProfile.objects.filter(user_id__in=current_ids)
                .values_list("user_id", flat=True)
            )
            if set(current_ids) != set(user_ids) or current_profiles != set(current_ids):
                raise CommandError(
                    "اطلاعات گروه یا پرونده‌های عضویت هنگام اجرا تغییر کرده‌اند؛ "
                    "هیچ تغییری ثبت نشد. دوباره dry-run را اجرا کن."
                )
            if legacy.permissions.exists():
                raise CommandError("مجوزهای گروه Lawyers تغییر کرده‌اند؛ عملیات لغو شد.")

            if current_ids:
                canonical.user_set.add(*User.objects.filter(pk__in=current_ids))
                legacy.user_set.remove(*User.objects.filter(pk__in=current_ids))

            if not options["keep_legacy_group"]:
                legacy.refresh_from_db()
                if legacy.user_set.exists() or legacy.permissions.exists():
                    raise CommandError(
                        "گروه Lawyers پس از انتقال خالی نیست؛ حذف گروه انجام نشد."
                    )
                legacy.delete()

        self.stdout.write(self.style.SUCCESS("انتقال عضویت‌ها با موفقیت انجام شد."))
        self.stdout.write(f"حساب‌های منتقل‌شده/تطبیق‌داده‌شده: {len(user_ids)}")
        if options["keep_legacy_group"]:
            self.stdout.write("گروه خالی Lawyers طبق درخواست حفظ شد.")
        else:
            self.stdout.write("گروه خالی Lawyers نیز حذف شد.")
