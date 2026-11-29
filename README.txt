بازطراحی قالب چاپ درخواست آنلاین وکیل

۱) پوشه online_request_letter_redesign را در ریشه پروژه (کنار manage.py) استخراج کنید.
۲) از PowerShell در ریشه پروژه اجرا کنید:

.\.venv\Scripts\python.exe manage.py shell -c "exec(open('online_request_letter_redesign/apply_online_request_letter_redesign.py', encoding='utf-8-sig').read())"

۳) سپس:
.\.venv\Scripts\python.exe manage.py check

۴) صفحه چاپ درخواست آنلاین را دوباره باز کنید و با Ctrl+F5 تازه‌سازی کنید.

این بسته قالب apps/members/templates/members/online_request_print.html را جایگزین می‌کند
و لوگو را در apps/members/static/members/images/hamadan-bar-logo.png قرار می‌دهد.
قبل از جایگزینی، از فایل‌های موجود نسخه پشتیبان می‌سازد.
هیچ View، Model، Migration یا داده‌ای تغییر نمی‌کند.
