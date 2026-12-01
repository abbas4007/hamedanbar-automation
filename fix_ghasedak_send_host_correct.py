from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
if not (ROOT / "manage.py").is_file():
    raise SystemExit("ERROR: Put this script in the Django project root (next to manage.py).")

OLD = "https://api.ghasedaksms.com/v2/send/verify"
NEW = "https://api.smsapp.ir/v2/send/verify"
FILES = [
    Path("apps/accounts/sms_backends.py"),
    Path("apps/accounts/test_sms_backends.py"),
]

changed = []
for relative_path in FILES:
    path = ROOT / relative_path
    if not path.exists():
        if relative_path.name == "test_sms_backends.py":
            print(f"SKIP: {relative_path} not found")
            continue
        raise SystemExit(f"ERROR: Required file not found: {relative_path}")

    original = path.read_text(encoding="utf-8-sig")
    count = original.count(OLD)
    if count:
        updated = original.replace(OLD, NEW)
        path.write_text(updated, encoding="utf-8-sig", newline="")
        changed.append((str(relative_path), count))
    elif NEW in original:
        print(f"OK: {relative_path} already uses the correct SMSApp endpoint")
    elif relative_path.name == "sms_backends.py":
        raise SystemExit(
            "ERROR: Expected old endpoint was not found in sms_backends.py. "
            "No further files were modified. Inspect the endpoint before patching."
        )
    else:
        print(f"INFO: No endpoint literal to update in {relative_path}")

for name, count in changed:
    print(f"UPDATED: {name} ({count} exact occurrence(s))")

print("Correct endpoint: " + NEW)
print("No API key, payload fields, OTP logic, rate limits, .env, or staff password-reset code was changed.")
