from django.core.management.base import BaseCommand
from django.db import transaction

from apps.secretariat.models import OnlineRequest, OnlineRequestTemplate


DISABLED_CODES = {
    "internship_license",  # امور پرونده کارآموزی
    "supervisor",          # تعیین وکیل سرپرست
}


CONTACT_TEMPLATE = {
    "code": "contact_information_change",
    "title": "تغییر نشانی و اطلاعات تماس",
    "category": OnlineRequestTemplate.Category.ADMINISTRATIVE,
    "description": "فقط مواردی را که قصد تغییرشان را دارید تکمیل کنید؛ حداقل یکی از موارد الزامی است. متن درخواست به‌صورت خودکار تنظیم و در ویرایشگر قابل اصلاح است.",
    "default_subject": "درخواست ثبت تغییر نشانی و اطلاعات تماس",
    "body_template": (
        "<p>ریاست محترم کانون وکلای دادگستری استان همدان</p>"
        "<p><strong>موضوع:</strong> درخواست ثبت تغییر نشانی و اطلاعات تماس</p>"
        "<p>با سلام و احترام؛</p>"
        "<p>اینجانب [[member.full_name]]، دارای شماره پروانه/عضویت [[member.license_number]]، "
        "بدین‌وسیله درخواست ثبت تغییر اطلاعات تماس خود را به شرح زیر تقدیم می‌کنم:</p>"
        "[[if:field:new_office_address]]<p><strong>نشانی جدید دفتر:</strong> [[field:new_office_address]]</p>[[endif:field:new_office_address]]"
        "[[if:field:new_fixed_phone]]<p><strong>شماره تلفن ثابت جدید:</strong> [[field:new_fixed_phone]]</p>[[endif:field:new_fixed_phone]]"
        "[[if:field:new_mobile]]<p><strong>شماره همراه جدید:</strong> [[field:new_mobile]]</p>[[endif:field:new_mobile]]"
        "<p>خواهشمند است دستور فرمایید اطلاعات فوق پس از بررسی، در سوابق عضویت و سامانه‌های مربوط اصلاح شود.</p>"
        "<p>با احترام</p>"
    ),
    "fields_schema": [
        {
            "name": "new_office_address",
            "label": "نشانی جدید دفتر",
            "type": "textarea",
            "required": False,
            "help_text": "در صورت درخواست تغییر نشانی، نشانی کامل و کدپستی را وارد کنید.",
        },
        {
            "name": "new_fixed_phone",
            "label": "شماره تلفن ثابت جدید",
            "type": "text",
            "required": False,
            "help_text": "همراه با پیش‌شماره شهر؛ فقط در صورت تغییر تکمیل شود.",
        },
        {
            "name": "new_mobile",
            "label": "شماره همراه جدید",
            "type": "text",
            "required": False,
            "help_text": "فقط در صورت تغییر شماره همراه تکمیل شود.",
        },
    ],
    "required_documents": [],
    "is_active": True,
    "sort_order": 25,
}


class Command(BaseCommand):
    help = "Deactivate retired request types and add/update the default lawyer contact-change template."

    @transaction.atomic
    def handle(self, *args, **options):
        deactivated = 0
        updated_defaults = 0
        preserved_custom = 0

        for code in DISABLED_CODES:
            template = OnlineRequestTemplate.objects.filter(code=code).first()
            if template and template.is_active:
                template.is_active = False
                template.version += 1
                template.save(update_fields=("is_active", "version", "updated_at"))
                deactivated += 1

        # Change only uncustomized, initial generic templates. Version > 1 means an
        # administrator has edited the template, so their work is left untouched.
        for code, _label in OnlineRequest.RequestType.choices:
            if code in DISABLED_CODES:
                continue
            template = OnlineRequestTemplate.objects.filter(code=code).first()
            if not template:
                continue
            if template.version != 1:
                if any(
                    isinstance(item, dict) and item.get("name") == "details"
                    for item in (template.fields_schema or [])
                ):
                    preserved_custom += 1
                continue
            schema = template.fields_schema or []
            cleaned_schema = [
                item for item in schema
                if not (isinstance(item, dict) and item.get("name") == "details")
            ]
            if cleaned_schema != schema:
                template.fields_schema = cleaned_schema
                template.body_template = (
                    "<p>ریاست محترم کانون وکلای دادگستری استان همدان</p>"
                    f"<p><strong>موضوع:</strong> {template.default_subject or template.title}</p>"
                    "<p>با سلام و احترام؛</p>"
                    "<p>اینجانب [[member.full_name]]، دارای شماره پروانه/عضویت [[member.license_number]]، "
                    f"بدین‌وسیله درخواست «{template.title}» را مطرح می‌کنم.</p>"
                    "<p>خواهشمند است پس از بررسی سوابق و مدارک موجود، مطابق ضوابط و مقررات مربوط اقدام مقتضی معمول فرمایید.</p>"
                    "<p>با احترام</p>"
                )
                template.description = (
                    "متن رسمی درخواست به‌صورت خودکار آماده می‌شود و در ویرایشگر پایین صفحه قابل ویرایش است؛ "
                    "واردکردن شرح جداگانه الزامی نیست."
                )
                template.version += 1
                template.save(update_fields=("fields_schema", "body_template", "description", "version", "updated_at"))
                updated_defaults += 1

        contact, created = OnlineRequestTemplate.objects.get_or_create(
            code=CONTACT_TEMPLATE["code"],
            defaults=CONTACT_TEMPLATE,
        )
        if not created and contact.version == 1:
            for field_name in (
                "title", "category", "description", "default_subject", "body_template",
                "fields_schema", "required_documents", "is_active", "sort_order",
            ):
                setattr(contact, field_name, CONTACT_TEMPLATE[field_name])
            contact.version += 1
            contact.save(update_fields=(
                "title", "category", "description", "default_subject", "body_template",
                "fields_schema", "required_documents", "is_active", "sort_order",
                "version", "updated_at",
            ))

        self.stdout.write(self.style.SUCCESS(
            "اصلاح قالب‌ها انجام شد: "
            f"{deactivated} نوع غیرفعال، {updated_defaults} قالب عمومی اصلاح، "
            f"{('قالب تغییر اطلاعات تماس ایجاد شد' if created else 'قالب تغییر اطلاعات تماس از قبل موجود بود')}."
        ))
        if preserved_custom:
            self.stdout.write(self.style.WARNING(
                f"{preserved_custom} قالبِ ویرایش‌شده توسط مدیر به دلیل نسخه بالاتر از ۱ دست‌نخورده ماند؛ در صورت نیاز آن‌ها را از پنل قالب‌ها اصلاح کنید."
            ))
