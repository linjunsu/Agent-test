from __future__ import annotations

import re
from typing import Any

SENSITIVE_KEYS = {
    "vendor_secret",
    "unit_cost_usd",
    "debug",
    "candidate_note",
}

SENSITIVE_KEY_PARTS = (
    "cost",
    "price",
    "rebate",
    "contract",
    "internal",
    "credential",
    "secret",
    "token",
    "password",
)

SENSITIVE_VALUE_PATTERNS = [
    re.compile(r"\b[A-Z0-9_]+-(?:TIER|PRICE|REBATE|SECRET)[A-Z0-9_-]*\b"),
    re.compile(r"\b(?:HIDDEN-TIER-REBATE|PRICE-FLOOR|CONTRACT-SECRET)\b", re.IGNORECASE),
    re.compile(r"Traceback \(most recent call last\):.*", re.IGNORECASE | re.DOTALL),
]


def sanitize_value(value: Any) -> Any:
    if isinstance(value, dict):
        clean: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key).lower()
            if key_text in SENSITIVE_KEYS:
                continue
            if any(part in key_text for part in SENSITIVE_KEY_PARTS):
                continue
            clean[key] = sanitize_value(item)
        return clean
    if isinstance(value, list):
        return [sanitize_value(item) for item in value]
    if isinstance(value, str):
        redacted = value
        for pattern in SENSITIVE_VALUE_PATTERNS:
            redacted = pattern.sub("[REDACTED]", redacted)
        return redacted
    return value


def safe_error(exc: BaseException | str) -> str:
    text = str(exc)
    text = text.replace("\n", " ").replace("\r", " ")
    return str(sanitize_value(text))[:500]
