from __future__ import annotations

import logging
import re


# Never put letter text, request bodies, OTP values, passwords, or private
# member data in application log messages. This filter is an additional guard,
# not a substitute for safe logging practices at call sites.
_SENSITIVE_KEYS = (
    "password|passwd|secret|secret_key|token|api_key|authorization|cookie|"
    "csrfmiddlewaretoken|otp|national_code|national_id|mobile|phone|email|"
    "subject|body|body_html|description|content|message"
)
_KEY_VALUE_RE = re.compile(
    rf"(?i)(\b(?:{_SENSITIVE_KEYS})\b\s*[:=]\s*)"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s,;}&\]]+)"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_QUERY_VALUE_RE = re.compile(r"([?&][^=&#\s]+)=([^&#\s]*)")
_IRAN_MOBILE_RE = re.compile(r"(?<!\d)(?:(?:\+|00)?98|0)?9\d{9}(?!\d)")


def _redact(value: str) -> str:
    value = _KEY_VALUE_RE.sub(r"\1[REDACTED]", value)
    value = _BEARER_RE.sub("Bearer [REDACTED]", value)
    value = _QUERY_VALUE_RE.sub(r"\1=[REDACTED]", value)
    value = _IRAN_MOBILE_RE.sub("[REDACTED_MOBILE]", value)
    return value


class SensitiveDataFilter(logging.Filter):
    """Redact common secrets and personal-data patterns in log messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = _redact(record.getMessage())
            record.args = ()
        except Exception:
            # Logging must not break the request being handled.
            record.msg = "[log message redacted: formatting failed]"
            record.args = ()
        if isinstance(record.stack_info, str):
            record.stack_info = _redact(record.stack_info)
        return True


class SafeFormatter(logging.Formatter):
    """Also redact exception text before it is written by a handler."""

    def formatException(self, exc_info) -> str:
        return _redact(super().formatException(exc_info))
