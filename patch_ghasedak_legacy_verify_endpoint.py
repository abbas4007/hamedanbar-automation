from __future__ import annotations

from pathlib import Path

ROOT = Path.cwd()
BACKEND = ROOT / "apps" / "accounts" / "sms_backends.py"
TESTS = ROOT / "apps" / "accounts" / "test_sms_backends.py"
OLD_URL = "https://api.ghasedaksms.com/v2/send/verify"
NEW_URL = "https://api.ghasedak.me/v2/verification/send/simple?agent=python"

for path in (BACKEND, TESTS):
    if not path.is_file():
        raise SystemExit(f"Required file not found: {path}")

backend_text = BACKEND.read_text(encoding="utf-8-sig")
tests_text = TESTS.read_text(encoding="utf-8-sig")

backend_count = backend_text.count(OLD_URL)
tests_count = tests_text.count(OLD_URL)

if backend_count == 0 and tests_count == 0:
    if NEW_URL in backend_text and NEW_URL in tests_text:
        print("Legacy Ghasedak verification endpoint is already configured; no files changed.")
        raise SystemExit(0)
    raise SystemExit(
        "Expected old endpoint was not found in both backend and tests. "
        "No files were changed; inspect the current implementation manually."
    )

if backend_count != 1 or tests_count != 1:
    raise SystemExit(
        f"Unexpected endpoint occurrence count (backend={backend_count}, tests={tests_count}). "
        "No files were changed."
    )

backend_text = backend_text.replace(OLD_URL, NEW_URL, 1)
tests_text = tests_text.replace(OLD_URL, NEW_URL, 1)

# Update the local docstring/comment so it documents the exact official SDK route.
backend_text = backend_text.replace(
    "POST /v2/send/verify with form fields receptor, type, template and param1.",
    "POST /v2/verification/send/simple?agent=python with form fields receptor, type, template and param1.",
    1,
)

BACKEND.write_text(backend_text, encoding="utf-8-sig", newline="\n")
TESTS.write_text(tests_text, encoding="utf-8-sig", newline="\n")

print("Updated the legacy Ghasedak OTP endpoint in exactly two files:")
print("- apps/accounts/sms_backends.py")
print("- apps/accounts/test_sms_backends.py")
print(f"Endpoint: {NEW_URL}")
print("Payload, API-key header, template name, param1 and OTP logic were not changed.")
print("No settings, environment variables, rate limits, or staff password-reset behavior changed.")
