"""Pattern-based secret removal. Lowers the risk of a leak; cannot rule it out."""

import re

MASK = "[REDACTED]"
KEEP_PREFIX = r"\g<1>" + MASK

_NAME = r"(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)"
# Upper-case env names only, so words like "author" or "monkey" are left alone
_ENV = r"\b[A-Z0-9_]*_(?:PASS|PASSPHRASE|AUTH|KEY|CREDENTIALS?|DSN)"
# An unquoted value: skips plain numbers and function calls
_VALUE = r"(?!\d+\b)(?![^\s\"',;]*\()[^\s\"',;]{6,}"

_RULES = [
    # Private key blocks, including one whose END line is missing
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?"
                r"(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S), MASK),
    # Well-known token formats
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), MASK),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"), MASK),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"), MASK),
    (re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{10,}"), MASK),
    (re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}"), MASK),
    (re.compile(r"\b(?:npm|hf)_[A-Za-z0-9]{30,}"), MASK),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), MASK),
    (re.compile(r"(hooks\.slack\.com/services/)[A-Za-z0-9/_-]+"), KEEP_PREFIX),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}"), MASK),
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"), MASK),
    # HTTP auth headers; a digit or symbol is required so prose is left alone
    (re.compile(r"(\b(?:Bearer|Basic)\s+)(?=[A-Za-z0-9._~+/=-]*[0-9+/=])[A-Za-z0-9._~+/=-]{12,}", re.I),
     KEEP_PREFIX),
    # user:password@host in URLs, and Azure connection strings
    (re.compile(r"(://[^/\s:@'\"]*:)[^/\s@'\"]+(?=@)"), KEEP_PREFIX),
    (re.compile(r"(\b(?:AccountKey|SharedAccessKey|SharedAccessSignature)=)[^;\s\"']+", re.I), KEEP_PREFIX),
    # Command-line password arguments
    (re.compile(r"(\b(?:mysql|mysqldump|mariadb)\b[^\n|;&]*?\s-p)(?!\s)[^\s\"']+"), KEEP_PREFIX),
    (re.compile(r"(\bdocker\s+login\b[^\n|;&]*?\s-p[= ]+[\"']?)[^\s\"']+"), KEEP_PREFIX),
    (re.compile(r"(\bcurl\b[^\n|;&]*?\s(?:-u|--user)[= ]+[\"']?[^\s:\"']+:)[^\s\"']+"), KEEP_PREFIX),
    (re.compile(r"(--" + _NAME + r"[= ]+[\"']?)[^\s\"']{6,}", re.I), KEEP_PREFIX),
    # SQL
    (re.compile(r"(\b(?:PASSWORD|IDENTIFIED\s+BY)\s+')[^'\n]+", re.I), KEEP_PREFIX),
    # name = "quoted value", which may contain spaces
    (re.compile(r"(" + _NAME + r"[A-Za-z0-9_-]*[\"']?\s*[:=]\s*([\"']))(?!\d+\2)[^\"'\n]{6,}(?=\2)", re.I),
     KEEP_PREFIX),
    # name=value and NAME_KEY=value
    (re.compile(r"(" + _NAME + r"[A-Za-z0-9_-]*[\"']?\s*[:=]\s*[\"']?)" + _VALUE, re.I), KEEP_PREFIX),
    (re.compile(r"(" + _ENV + r"\s*=\s*[\"']?)" + _VALUE), KEEP_PREFIX),
]


def redact(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text
