from django.core.management.base import BaseCommand

from apps.secretariat.models import OnlineRequest, OnlineRequestTemplate


class Command(BaseCommand):
    help = "Create initial editable online-request templates without overwriting admin changes."

    def handle(self, *args, **options):
        category_by_code = {
            "internship_license": OnlineRequestTemplate.Category.EDUCATION,
            "supervisor": OnlineRequestTemplate.Category.EDUCATION,
            "license_renewal": OnlineRequestTemplate.Category.PROFESSIONAL,
            "exam": OnlineRequestTemplate.Category.EDUCATION,
            "transfer": OnlineRequestTemplate.Category.ADMINISTRATIVE,
            "suspension": OnlineRequestTemplate.Category.PROFESSIONAL,
            "legal_aid": OnlineRequestTemplate.Category.ADMINISTRATIVE,
            "complaint": OnlineRequestTemplate.Category.ADMINISTRATIVE,
            "election": OnlineRequestTemplate.Category.ADMINISTRATIVE,
            "certificate": OnlineRequestTemplate.Category.MEMBERSHIP,
            "other": OnlineRequestTemplate.Category.OTHER,
        }
        created = 0
        for index, (code, label) in enumerate(OnlineRequest.RequestType.choices, start=1):
            if code in {"certificate", "other"}:
                default_subject = label
            else:
                default_subject = f"درخواست {label}"
            defaults = {
                "title": label,
                "category": category_by_code.get(code, OnlineRequestTemplate.Category.OTHER),
                "description": "لطفاً شرح درخواست را در کادر زیر وارد کنید. متن نهایی پیش از ارسال قابل ویرایش است.",
                "default_subject": default_subject,
                "body_template": (
                    "<p>ریاست محترم کانون وکلای دادگستری استان همدان</p>"
                    f"<p><strong>موضوع:</strong> {default_subject}</p>"
                    "<p>با سلام و احترام؛</p>"
                    "<p>اینجانب [[member.full_name]]، دارای شماره پروانه/عضویت [[member.license_number]]، "
                    "بدین‌وسیله درخواست خود را به شرح زیر تقدیم می‌کنم:</p>"
                    "<p>[[field:details]]</p>"
                    "<p>خواهشمند است دستور فرمایید موضوع بررسی و اقدام مقتضی انجام شود.</p>"
                    "<p>با احترام</p>"
                ),
                "fields_schema": [
                    {"name": "details", "label": "شرح درخواست و توضیحات تکمیلی", "type": "textarea", "required": True}
                ],
                "required_documents": [],
                "is_active": True,
                "sort_order": index * 10,
            }
            _obj, was_created = OnlineRequestTemplate.objects.get_or_create(code=code, defaults=defaults)
            created += int(was_created)

        specialised = [
            {
                "code": "membership_certificate",
                "title": "گواهی عضویت",
                "category": OnlineRequestTemplate.Category.MEMBERSHIP,
                "description": "مشخص کنید گواهی برای چه مرجع و با چه هدفی لازم است.",
                "default_subject": "درخواست صدور گواهی عضویت",
                "body_template": (
                    "<p>ریاست محترم کانون وکلای دادگستری استان همدان</p>"
                    "<p><strong>موضوع:</strong> درخواست صدور گواهی عضویت</p>"
                    "<p>با سلام و احترام؛</p>"
                    "<p>اینجانب [[member.full_name]]، دارای شماره پروانه/عضویت [[member.license_number]]، "
                    "تقاضای صدور گواهی عضویت جهت ارائه به [[field:recipient]] را دارم.</p>"
                    "<p>هدف از دریافت گواهی: [[field:purpose]]</p>"
                    "<p>خواهشمند است دستور فرمایید گواهی مورد درخواست صادر شود.</p>"
                    "<p>با احترام</p>"
                ),
                "fields_schema": [
                    {"name": "recipient", "label": "گواهی خطاب به کدام مرجع صادر شود؟", "type": "text", "required": True},
                    {"name": "purpose", "label": "هدف از دریافت گواهی", "type": "textarea", "required": True},
                ],
                "required_documents": [],
                "is_active": True,
                "sort_order": 110,
            },
            {
                "code": "loan_request",
                "title": "درخواست وام",
                "category": OnlineRequestTemplate.Category.FINANCIAL,
                "description": "مبلغ، علت درخواست و مدت بازپرداخت پیشنهادی را وارد کنید. شرایط نهایی طبق ضوابط کانون بررسی می‌شود.",
                "default_subject": "درخواست بررسی و پرداخت تسهیلات",
                "body_template": (
                    "<p>ریاست محترم کانون وکلای دادگستری استان همدان</p>"
                    "<p><strong>موضوع:</strong> درخواست بررسی و پرداخت تسهیلات</p>"
                    "<p>با سلام و احترام؛</p>"
                    "<p>اینجانب [[member.full_name]]، دارای شماره پروانه/عضویت [[member.license_number]]، "
                    "درخواست بررسی امکان پرداخت تسهیلات به مبلغ [[field:amount]] را دارم.</p>"
                    "<p>علت درخواست: [[field:reason]]</p>"
                    "<p>مدت بازپرداخت پیشنهادی: [[field:repayment_months]] ماه</p>"
                    "<p>خواهشمند است درخواست اینجانب مطابق ضوابط و امکانات کانون بررسی شود.</p>"
                    "<p>با احترام</p>"
                ),
                "fields_schema": [
                    {"name": "amount", "label": "مبلغ درخواستی (عدد و واحد را مشخص کنید)", "type": "text", "required": True},
                    {"name": "reason", "label": "علت درخواست وام", "type": "textarea", "required": True},
                    {"name": "repayment_months", "label": "مدت بازپرداخت پیشنهادی (ماه)", "type": "number", "required": True},
                ],
                "required_documents": [],
                "is_active": True,
                "sort_order": 120,
            },
        ]
        for values in specialised:
            _obj, was_created = OnlineRequestTemplate.objects.get_or_create(
                code=values["code"], defaults=values
            )
            created += int(was_created)

        self.stdout.write(self.style.SUCCESS(
            f"قالب‌های اولیه آماده شدند؛ {created} قالب جدید ایجاد شد. قالب‌های قبلی و ویرایش‌های مدیر بازنویسی نشدند."
        ))
