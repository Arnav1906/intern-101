"""Pattern-based secret removal. Lowers the risk of a leak; cannot rule it out."""

import re

MASK = "[REDACTED]"

_NAME = r"(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)"

_RULES = [
    # Private key blocks, including one whose END line is missing
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), MASK),
    # Well-known token formats
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), MASK),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"), MASK),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"), MASK),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), MASK),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}"), MASK),
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"), MASK),
    (re.compile(r"(\bBearer\s+)[A-Za-z0-9._~+/=-]{12,}", re.I), r"\g<1>" + MASK),
    # user:password@host in URLs and connection strings
    (re.compile(r"(://[^/\s:@'\"]*:)[^/\s@'\"]+(?=@)"), r"\g<1>" + MASK),
    # --password value
    (re.compile(r"(--" + _NAME + r"[= ]+[\"']?)[^\s\"']{6,}", re.I), r"\g<1>" + MASK),
    # name=value / "name": "value"; skips plain numbers and function calls
    (re.compile(r"(" + _NAME + r"[A-Za-z0-9_-]*[\"']?\s*[:=]\s*[\"']?)"
                r"(?!\d+\b)(?![^\s\"',;]*\()[^\s\"',;]{6,}", re.I), r"\g<1>" + MASK),
]


def redact(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text
