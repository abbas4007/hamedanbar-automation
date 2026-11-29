from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.managers import (
    MEMBERS_GROUP_NAME,
    EMPLOYEES_GROUP_NAME,
    MANAGERS_GROUP_NAME,
)


class Command(BaseCommand):
    help = (
        "Create the core account groups and grant Managers "
        "limited staff-account permissions."
    )

    def handle(self, *args, **options):
        User = get_user_model()

        role_groups = {}

        # ایجاد گروه‌های اصلی سامانه
        for name in (
            MEMBERS_GROUP_NAME,
            EMPLOYEES_GROUP_NAME,
            MANAGERS_GROUP_NAME,
        ):
            group, created = Group.objects.get_or_create(name=name)
            role_groups[name] = group

            status = "ایجاد شد" if created else "از قبل وجود داشت"

            self.stdout.write(f"گروه {name}: {status}")

        content_type = ContentType.objects.get_for_model(User)

        required_codenames = (
            f"view_{User._meta.model_name}",
            f"add_{User._meta.model_name}",
            f"change_{User._meta.model_name}",
        )

        permissions = list(
            Permission.objects.filter(
                content_type=content_type,
                codename__in=required_codenames,
            )
        )

        found = {
            permission.codename
            for permission in permissions
        }

        missing = set(required_codenames) - found

        if missing:
            raise CommandError(
                "مجوزهای پیش‌فرض مدل User پیدا نشدند: "
                + ", ".join(sorted(missing))
                + ". ابتدا migrate را اجرا کن."
            )

        # مدیران مجاز به مشاهده، ایجاد و ویرایش حساب کارکنان هستند.
        managers_group = role_groups[MANAGERS_GROUP_NAME]

        managers_group.permissions.add(*permissions)

        # حذف مجوز حذف فیزیکی کاربر؛ غیرفعال‌سازی جایگزین آن است.
        delete_permission = Permission.objects.filter(
            content_type=content_type,
            codename=f"delete_{User._meta.model_name}",
        ).first()

        if delete_permission:
            managers_group.permissions.remove(delete_permission)

        # گروه اعضا و کارکنان نباید مجوز مدیریت حساب کاربران را داشته باشند.
        restricted_groups = (
            MEMBERS_GROUP_NAME,
            EMPLOYEES_GROUP_NAME,
        )

        for group_name in restricted_groups:
            group = role_groups[group_name]

            group.permissions.remove(*permissions)

            if delete_permission:
                group.permissions.remove(delete_permission)

        self.stdout.write(
            self.style.SUCCESS(
                "مجوزهای مشاهده، ایجاد و ویرایش حساب کاربری "
                "به گروه Managers اختصاص یافت."
            )
        )

        self.stdout.write(
            "گروه‌های Members و Employees مجوز مدیریت حساب کاربران ندارند."
        )