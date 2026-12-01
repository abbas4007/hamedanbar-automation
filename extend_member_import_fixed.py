from pathlib import Path
import re

ROOT = Path.cwd()
STAGED = {}


def _load(relative_path: str) -> str:
    if relative_path not in STAGED:
        STAGED[relative_path] = (ROOT / relative_path).read_text(encoding="utf-8-sig")
    return STAGED[relative_path]


def replace_once(relative_path: str, old: str, new: str, *, expected: int = 1) -> None:
    source = _load(relative_path)
    count = source.count(old)
    if count != expected:
        raise RuntimeError(
            f"{relative_path}: expected {expected} occurrence(s), found {count}; no files have been written."
        )
    STAGED[relative_path] = source.replace(old, new)
    print(f"Prepared {relative_path}: {expected} replacement(s)")


def replace_regex_once(relative_path: str, pattern: str, replacement: str, *, expected: int = 1) -> None:
    source = _load(relative_path)
    updated, count = re.subn(pattern, replacement, source, count=expected)
    if count != expected:
        raise RuntimeError(
            f"{relative_path}: expected {expected} regex replacement(s), found {count}; no files have been written."
        )
    STAGED[relative_path] = updated
    print(f"Prepared {relative_path}: {count} regex replacement(s)")


def append_once(relative_path: str, marker: str, block: str) -> None:
    source = _load(relative_path)
    if marker in source:
        print(f"Already present in {relative_path}; skipped append")
        return
    STAGED[relative_path] = source.rstrip() + "\n\n" + block.strip() + "\n"
    print(f"Prepared appended tests in {relative_path}")


def write_all() -> None:
    for relative_path, content in STAGED.items():
        (ROOT / relative_path).write_text(content, encoding="utf-8")
        print(f"Wrote {relative_path}")


# 1) Generalize the existing importer while preserving lawyer as the default.
p = "apps/accounts/management/commands/import_lawyers.py"
replace_once(
    p,
    '        "Import lawyer accounts and their MemberProfile records from Excel. \"',
    '        "Import member accounts and their MemberProfile records from Excel. \"',
)
replace_once(
    p,
    '# This command imports lawyers, not trainees.\nMEMBER_TYPE = "lawyer"\n',
    '# The default remains lawyer for backward compatibility with existing imports.\n'
    'MEMBER_TYPE = "lawyer"\n'
    'MEMBER_TYPE_LABELS = {"lawyer": "وکیل", "trainee": "کارآموز"}\n',
)
replace_once(
    p,
    '        parser.add_argument(\n            "excel_file",\n            type=str,\n            help="مسیر فایل Excel",\n        )\n',
    '        parser.add_argument(\n            "excel_file",\n            type=str,\n            help="مسیر فایل Excel",\n        )\n\n'
    '        parser.add_argument(\n'
    '            "--member-type",\n'
    '            choices=tuple(MEMBER_TYPE_LABELS),\n'
    '            default=MEMBER_TYPE,\n'
    '            help="نوع عضو: lawyer یا trainee؛ پیش‌فرض lawyer",\n'
    '        )\n',
)
replace_once(
    p,
    '        group_name=MEMBERS_GROUP_NAME,\n        report_csv=None,\n    ):\n',
    '        group_name=MEMBERS_GROUP_NAME,\n        report_csv=None,\n        member_type=MEMBER_TYPE,\n    ):\n',
)
replace_once(
    p,
    '        if MEMBER_TYPE not in allowed_member_types:\n'
    '            raise CommandError(\n'
    '                f"مقدار {MEMBER_TYPE!r} در choices فیلد member_type "\n'
    '                "مدل پرونده عضویت تعریف نشده است."\n'
    '            )\n',
    '        if member_type not in MEMBER_TYPE_LABELS:\n'
    '            raise CommandError("نوع عضو برای واردسازی معتبر نیست.")\n\n'
    '        if member_type not in allowed_member_types:\n'
    '            raise CommandError(\n'
    '                f"مقدار {member_type!r} در choices فیلد member_type "\n'
    '                "مدل پرونده عضویت تعریف نشده است."\n'
    '            )\n',
)
replace_once(
    p,
    '            member_type_field=member_type_field,\n'
    '            member_type=MEMBER_TYPE,\n'
    '        )\n\n'
    '        invalid_row_numbers = {',
    '            member_type_field=member_type_field,\n'
    '            member_type=member_type,\n'
    '        )\n\n'
    '        invalid_row_numbers = {',
)
replace_once(
    p,
    '            "member_type_field": member_type_field,\n'
    '            "records": records,',
    '            "member_type_field": member_type_field,\n'
    '            "member_type": member_type,\n'
    '            "records": records,',
)
replace_once(
    p,
    '        profile_config = preview["profile_config"]\n'
    '        member_type_field = preview["member_type_field"]\n'
    '        valid_records = preview["valid_records"]',
    '        profile_config = preview["profile_config"]\n'
    '        member_type_field = preview["member_type_field"]\n'
    '        member_type = preview.get("member_type", MEMBER_TYPE)\n'
    '        if member_type not in MEMBER_TYPE_LABELS:\n'
    '            raise CommandError("نوع عضو در پیش‌نمایش معتبر نیست؛ فایل را دوباره بررسی کنید.")\n'
    '        valid_records = preview["valid_records"]',
)
replace_once(
    p,
    '                    "نوع پرونده موجود با نوع وکیل در فایل واردسازی "\n'
    '                    "متفاوت است؛ مقدار قبلی بدون تأیید بازنویسی نشد.",',
    '                    f"نوع پرونده موجود با نوع {MEMBER_TYPE_LABELS[member_type]} "\n'
    '                    "در فایل واردسازی متفاوت است؛ مقدار قبلی بدون تأیید بازنویسی نشد.",',
)
replace_once(
    p,
    '            options["excel_file"],\n'
    '            sheet_name=options["sheet_name"],',
    '            options["excel_file"],\n'
    '            member_type=options["member_type"],\n'
    '            sheet_name=options["sheet_name"],',
)
replace_once(
    p,
    '        self.stdout.write(f"نوع پرونده: {MEMBER_TYPE}")',
    '        self.stdout.write(\n'
    '            f"نوع پرونده: {MEMBER_TYPE_LABELS[options[\'member_type\']]}"\n'
    '        )',
)
replace_regex_once(
    p,
    r'"نوع پرونده موجود با نوع وکیل در فایل "\s*"واردسازی متفاوت است؛ مقدار قبلی "\s*"بازنویسی نخواهد شد\."',
    'f"نوع پرونده موجود با نوع {MEMBER_TYPE_LABELS[member_type]} در فایل واردسازی متفاوت است؛ مقدار قبلی بازنویسی نخواهد شد."',
)

# 2) Keep the selected member type with the staged file/session and reuse it on preview/commit.
p = "apps/accounts/staff_lawyer_views.py"
replace_once(
    p,
    'DEFAULT_MAX_UPLOAD_SIZE = 24 * 1024 * 1024\n',
    'DEFAULT_MAX_UPLOAD_SIZE = 24 * 1024 * 1024\n'
    'MEMBER_TYPE_LABELS = {"lawyer": "وکیل", "trainee": "کارآموز"}\n',
)
replace_once(
    p,
    'def _store_uploaded_file(uploaded_file, user):\n',
    'def _store_uploaded_file(uploaded_file, user, *, member_type="lawyer"):\n'
    '    if member_type not in MEMBER_TYPE_LABELS:\n'
    '        raise ValidationError("نوع عضو برای واردسازی معتبر نیست.")\n',
)
replace_once(
    p,
    '        "owner_id": user.pk,\n'
    '        "created_at": int(time.time()),',
    '        "owner_id": user.pk,\n'
    '        "member_type": member_type,\n'
    '        "created_at": int(time.time()),',
)
replace_once(
    p,
    '    if not isinstance(pending, dict):\n'
    '        return None\n\n'
    '    if pending.get("owner_id") != request.user.pk:',
    '    if not isinstance(pending, dict):\n'
    '        return None\n\n'
    '    # Older staged sessions without a type are treated as lawyer imports.\n'
    '    member_type = pending.get("member_type", "lawyer")\n'
    '    if member_type not in MEMBER_TYPE_LABELS:\n'
    '        _delete_pending_file(pending.get("token"))\n'
    '        request.session.pop(SESSION_KEY, None)\n'
    '        request.session.modified = True\n'
    '        return None\n'
    '    if "member_type" not in pending:\n'
    '        pending["member_type"] = member_type\n'
    '        request.session[SESSION_KEY] = pending\n'
    '        request.session.modified = True\n\n'
    '    if pending.get("owner_id") != request.user.pk:',
)
replace_once(
    p,
    '        if uploaded_file is None:\n'
    '            messages.error(request, "ابتدا فایل Excel را انتخاب کنید.")\n'
    '            return redirect("accounts:staff_lawyers")\n\n'
    '        try:\n'
    '            new_pending = _store_uploaded_file(\n'
    '                uploaded_file,\n'
    '                request.user,\n'
    '            )',
    '        if uploaded_file is None:\n'
    '            messages.error(request, "ابتدا فایل Excel را انتخاب کنید.")\n'
    '            return redirect("accounts:staff_lawyers")\n\n'
    '        member_type = (request.POST.get("member_type") or "lawyer").strip()\n'
    '        if member_type not in MEMBER_TYPE_LABELS:\n'
    '            messages.error(request, "نوع عضو انتخاب‌شده معتبر نیست.")\n'
    '            return redirect("accounts:staff_lawyers")\n\n'
    '        try:\n'
    '            new_pending = _store_uploaded_file(\n'
    '                uploaded_file,\n'
    '                request.user,\n'
    '                member_type=member_type,\n'
    '            )',
)
replace_once(
    p,
    '            {"has_preview": False},\n',
    '            {"has_preview": False, "selected_member_type": "lawyer"},\n',
    expected=2,
)
replace_once(
    p,
    '    pending, path = pending_result\n\n'
    '    try:\n'
    '        command = ImportLawyersCommand()\n'
    '        preview = command.prepare_import(path)',
    '    pending, path = pending_result\n\n'
    '    try:\n'
    '        command = ImportLawyersCommand()\n'
    '        preview = command.prepare_import(\n'
    '            path,\n'
    '            member_type=pending["member_type"],\n'
    '        )',
)
replace_once(
    p,
    '        "original_name": pending["original_name"],\n'
    '        "file_size": pending["size"],',
    '        "original_name": pending["original_name"],\n'
    '        "selected_member_type": pending["member_type"],\n'
    '        "member_type_label": MEMBER_TYPE_LABELS[pending["member_type"]],\n'
    '        "file_size": pending["size"],',
)
replace_once(
    p,
    '        preview = command.prepare_import(path)\n\n'
    '        if preview["issues"]:',
    '        preview = command.prepare_import(\n'
    '            path,\n'
    '            member_type=pending["member_type"],\n'
    '        )\n\n'
    '        if preview["issues"]:',
)

# 3) Update the existing management page, retaining all current flow and endpoints.
p = "apps/accounts/templates/accounts/staff_lawyer_management.html"
replace_once(p, "{% block title %}مدیریت وکلا | سامانه ابلاغ کانون{% endblock %}", "{% block title %}مدیریت اعضا | سامانه ابلاغ کانون{% endblock %}")
replace_once(p, '<h1 class="h4 fw-bold mt-2 mb-1">مدیریت وکلا</h1>', '<h1 class="h4 fw-bold mt-2 mb-1">مدیریت اعضا</h1>')
replace_once(p, 'واردسازی و بررسی اطلاعات اعضای وکیل کانون', 'واردسازی و بررسی اطلاعات وکلا و کارآموزان کانون')
replace_once(p, '<h2 class="h5 fw-bold mb-2">واردسازی اطلاعات از Excel</h2>', '<h2 class="h5 fw-bold mb-2">واردسازی اطلاعات اعضا از Excel</h2>')
replace_once(
    p,
    '            فایل اطلاعات وکلا را انتخاب کنید تا پیش از ثبت در پایگاه داده،\n'
    '            اطلاعات و خطاهای آن بررسی شوند.',
    '            نوع عضویت را انتخاب کنید و فایل Excel مربوط به همان گروه را بارگذاری کنید؛\n'
    '            اطلاعات و خطاها پیش از ثبت در پایگاه داده بررسی می‌شوند.',
)
replace_once(
    p,
    '            <div class="mb-3">\n'
    '                <label for="excelFile" class="form-label fw-semibold">\n'
    '                    فایل Excel اطلاعات وکلا\n'
    '                </label>',
    '            <div class="mb-3">\n'
    '                <label for="memberType" class="form-label fw-semibold">نوع عضویت</label>\n'
    '                <select name="member_type" id="memberType" class="form-select" required>\n'
    '                    <option value="lawyer" {% if selected_member_type == "lawyer" %}selected{% endif %}>وکیل</option>\n'
    '                    <option value="trainee" {% if selected_member_type == "trainee" %}selected{% endif %}>کارآموز</option>\n'
    '                </select>\n'
    '                <div class="form-text">نوع عضویت انتخاب‌شده برای تمام ردیف‌های این فایل اعمال می‌شود.</div>\n'
    '            </div>\n\n'
    '            <div class="mb-3">\n'
    '                <label for="excelFile" class="form-label fw-semibold">\n'
    '                    فایل Excel اطلاعات اعضا\n'
    '                </label>',
)
replace_once(
    p,
    '                        فایل: {{ original_name }}\n'
    '                    </p>',
    '                        فایل: {{ original_name }}\n'
    '                    </p>\n'
    '                    <p class="text-secondary small mb-0">نوع عضویت: <strong>{{ member_type_label }}</strong></p>',
)
replace_once(
    p,
    '                                تأیید و ثبت {{ valid_count }} وکیل',
    '                                تأیید و ثبت {{ valid_count }} {{ member_type_label }}',
)

# 4) Strengthen existing page tests for trainee selection and session-bound commit type.
p = "apps/accounts/test_staff_lawyer_management.py"
replace_once(
    p,
    '        self.assertEqual(\n'
    '            getattr(profile, profile_config.membership_number_field.name),\n'
    '            "MEM-PREVIEW-061",\n'
    '        )\n\n'
    '        self.assertFalse(staged_path.exists())',
    '        self.assertEqual(\n'
    '            getattr(profile, profile_config.membership_number_field.name),\n'
    '            "MEM-PREVIEW-061",\n'
    '        )\n'
    '        self.assertEqual(profile.member_type, profile_config.model.MemberType.LAWYER)\n\n'
    '        self.assertFalse(staged_path.exists())',
)
append_once(
    p,
    'def test_trainee_type_is_preserved_from_upload_through_commit',
    '''    def test_trainee_type_is_preserved_from_upload_through_commit(self):
        User = get_user_model()
        profile_config = resolve_member_profile_config()

        upload_response = self.client.post(
            self.url,
            {
                "excel_file": self.upload_excel("trainees.xlsx"),
                "member_type": "trainee",
            },
        )
        self.assertEqual(upload_response.status_code, 302)

        pending = self.client.session[SESSION_KEY]
        self.assertEqual(pending["member_type"], "trainee")

        preview_response = self.client.get(self.url)
        self.assertEqual(preview_response.status_code, 200)
        self.assertContains(preview_response, "کارآموز")

        # A forged value in the commit POST must not override the staged choice.
        response = self.client.post(
            reverse("accounts:staff_lawyer_import_commit"),
            {"confirm_import": "1", "member_type": "lawyer"},
        )
        self.assertEqual(response.status_code, 302)

        user = User.objects.get(mobile="09120000061")
        profile = profile_config.model.objects.get(
            **{profile_config.user_field.name: user}
        )
        self.assertEqual(profile.member_type, profile_config.model.MemberType.TRAINEE)

    def test_invalid_member_type_is_rejected_before_staging_upload(self):
        response = self.client.post(
            self.url,
            {
                "excel_file": self.upload_excel(),
                "member_type": "not-a-member-type",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertNotIn(SESSION_KEY, self.client.session)
''',
)

# 5) Exercise the management-command option as well as the staff UI.
p = "apps/accounts/test_import_lawyers.py"
append_once(
    p,
    'def test_management_command_can_import_trainees',
    '''    def test_management_command_can_import_trainees(self):
        mobile = "09120000091"
        excel_path = self.make_excel(
            "trainee_import.xlsx",
            [[mobile, "کارآموز", "آزمایشی", "1234567806", "TR-IMPORT-091"]],
        )

        call_command(
            "import_lawyers",
            str(excel_path),
            "--member-type=trainee",
            "--commit",
            stdout=StringIO(),
        )

        user = self.User._default_manager.get(mobile=mobile)
        profile = self.Profile.objects.get(
            **{self.profile_config.user_field.name: user}
        )
        self.assertEqual(profile.member_type, self.Profile.MemberType.TRAINEE)
''',
)

write_all()
print("\nPatch applied. No database models or migrations were changed.")
