from pathlib import Path
import shutil
import sys

ROOT = Path.cwd()
ADMIN_FILE = ROOT / "apps" / "organizations" / "admin.py"
SOURCE_DIR = Path(__file__).resolve().parent / "apps" / "organizations"

if not (ROOT / "manage.py").is_file() or not ADMIN_FILE.is_file():
    print("ERROR: Run this script from the Django project root (same folder as manage.py).")
    sys.exit(1)

admin_text = ADMIN_FILE.read_text(encoding="utf-8-sig")
import_line = "from .employee_admin import EmployeeManagementAdminMixin\n"
class_old = "class StaffMembershipAdmin(admin.ModelAdmin):"
class_new = "class StaffMembershipAdmin(EmployeeManagementAdminMixin, admin.ModelAdmin):"

if import_line not in admin_text:
    anchor = "from .appointment_services import (\n    assign_appointment,\n    end_appointment,\n)\n"
    if anchor not in admin_text:
        print("ERROR: Could not find the expected appointment_services import block in admin.py.")
        sys.exit(1)
    admin_text = admin_text.replace(anchor, anchor + import_line, 1)

if class_old in admin_text:
    admin_text = admin_text.replace(class_old, class_new, 1)
elif class_new not in admin_text:
    print("ERROR: Could not find StaffMembershipAdmin declaration; no project files changed.")
    sys.exit(1)

# Install the helper module and templates.
target_module = ROOT / "apps" / "organizations" / "employee_admin.py"
target_templates = ROOT / "apps" / "organizations" / "templates" / "admin" / "organizations" / "staffmembership"

source_module = SOURCE_DIR / "employee_admin.py"
if target_module.exists() and target_module.read_bytes() != source_module.read_bytes():
    backup = target_module.with_suffix(".py.before_employee_admin.bak")
    if not backup.exists():
        shutil.copy2(target_module, backup)

shutil.copy2(source_module, target_module)
target_templates.mkdir(parents=True, exist_ok=True)
for filename in ("change_list.html", "quick_manage.html"):
    shutil.copy2(
        SOURCE_DIR / "templates" / "admin" / "organizations" / "staffmembership" / filename,
        target_templates / filename,
    )

backup_admin = ADMIN_FILE.with_suffix(".py.before_employee_admin.bak")
if not backup_admin.exists():
    shutil.copy2(ADMIN_FILE, backup_admin)
ADMIN_FILE.write_text(admin_text, encoding="utf-8")

print("Employee management admin workflow installed.")
print("Updated: apps/organizations/admin.py")
print("Added: apps/organizations/employee_admin.py")
print("Added templates: apps/organizations/templates/admin/organizations/staffmembership/")
print("No database migration is required.")
print("Next: python manage.py check")
