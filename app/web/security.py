import re
from typing import Any

_SENSITIVE_PATTERNS = (
    re.compile(r"(?i)(bot_token|access_token|refresh_token|api_key|api_hash|rpc_secret)(\s*[:=]\s*)(['\"]?)([^'\"\s,}]+)"),
    re.compile(r"(?i)\b(?:sk|Bearer)[-_]?[A-Za-z0-9._-]{8,}\b"),
    re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"),
)


def redact_text(value: str) -> str:
    redacted = value
    for pattern in _SENSITIVE_PATTERNS[:1]:
        redacted = pattern.sub(r"\1\2\3***REDACTED***", redacted)
    for pattern in _SENSITIVE_PATTERNS[1:]:
        redacted = pattern.sub("***REDACTED***", redacted)
    return redacted


def redact_config_value(key: str, value: Any) -> Any:
    sensitive_keys = (
        "token",
        "secret",
        "password",
        "api_key",
        "api_hash",
        "app_id",
    )
    if any(marker in key.lower() for marker in sensitive_keys):
        return "***REDACTED***" if value else value
    if isinstance(value, dict):
        return {child_key: redact_config_value(child_key, child_value) for child_key, child_value in value.items()}
    if isinstance(value, list):
        return [redact_config_value(key, item) if isinstance(item, dict) else item for item in value]
    return value
