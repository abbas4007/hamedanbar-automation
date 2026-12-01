from __future__ import annotations

from pathlib import Path

root = Path.cwd()
backend_path = root / "apps" / "accounts" / "sms_backends.py"
test_path = root / "apps" / "accounts" / "test_sms_backends.py"

if not backend_path.is_file():
    raise SystemExit(f"File not found: {backend_path}")

source = backend_path.read_text(encoding="utf-8-sig")
old = '''    # The legacy verify API returns a result field; accept only its documented
    # successful value rather than treating every HTTP 200 as a sent message.
    provider_result = result.get("result") if isinstance(result, dict) else None
    if str(provider_result).strip().lower() not in {"success", "successful"}:
        raise RuntimeError("قاصدک ارسال پیامک OTP را تأیید نکرد.")

    return result
'''
new = '''    # The legacy verify API normally returns a `result` field. Some API
    # deployments may return differently-cased or newer success fields, so
    # normalize keys but never treat HTTP 200 alone as a successful send.
    normalized_result = (
        {str(key).casefold(): value for key, value in result.items()}
        if isinstance(result, dict)
        else {}
    )
    provider_result = normalized_result.get("result")
    provider_success = (
        str(provider_result).strip().casefold() in {"success", "successful"}
        or normalized_result.get("issuccess") is True
    )

    if not provider_success:
        diagnostic = {
            "http_status": status_code,
            "response_type": type(result).__name__,
            "response_keys": sorted(normalized_result.keys()),
            "result": provider_result,
            "status": normalized_result.get("status"),
            "status_code": normalized_result.get("statuscode"),
            "code": normalized_result.get("code"),
            "message": normalized_result.get("message"),
            "error": normalized_result.get("error"),
        }
        diagnostic_text = json.dumps(diagnostic, ensure_ascii=False, default=str)
        # Do not leak the mobile number or one-time code into application logs.
        for sensitive_value in (mobile, str(code)):
            if sensitive_value:
                diagnostic_text = diagnostic_text.replace(
                    sensitive_value, "[REDACTED]"
                )
        raise RuntimeError(
            "قاصدک ارسال پیامک OTP را تأیید نکرد؛ پاسخ غیرحساس: "
            + diagnostic_text[:1000]
        )

    return result
'''

if old not in source:
    if "پاسخ غیرحساس:" in source:
        raise SystemExit("Diagnostic patch already appears to be installed; no changes made.")
    raise SystemExit(
        "Expected Ghasedak response-check block was not found. "
        "No files were changed; inspect apps/accounts/sms_backends.py manually."
    )

updated = source.replace(old, new, 1)
backend_path.write_text(updated, encoding="utf-8-sig", newline="\n")
print("Updated apps/accounts/sms_backends.py with safe provider-response diagnostics.")
print("HTTP 200 alone is not treated as delivery success; IsSuccess=true is also recognized.")
print("Mobile and OTP values are redacted from diagnostic errors.")
print("No settings, OTP logic, rate limits, or staff password-reset behavior changed.")
