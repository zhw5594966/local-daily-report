"""Secret & credential redactor ported from Memmy's secret-redactor."""

from __future__ import annotations

import re

_PEM_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
)
_BEARER_RE = re.compile(r"\b(Authorization\s*:\s*Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_ANTHROPIC_RE = re.compile(r"\bsk-ant-api\d{2}-[A-Za-z0-9_-]{32,}\b")
_OPENAI_RE = re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}\b")
_GOOGLE_RE = re.compile(r"\bAIza[A-Za-z0-9_-]{32,}\b")
_GITHUB_RE = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b")
_PASSWORD_RE = re.compile(
    r'\b([A-Za-z0-9_]*(?:password|passwd|secret|api_key|access_token)[A-Za-z0-9_]*\s*[:=]\s*)(?:"[^"\n]+"|\'[^\'\n]+\'|[^\s#&,;]+)',
    re.IGNORECASE,
)
_BASE64_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9_])")


def _looks_like_secret_b64(token: str) -> bool:
    if len(token) >= 120:
        return True
    has_upper = any("A" <= ch <= "Z" for ch in token)
    has_lower = any("a" <= ch <= "z" for ch in token)
    has_digit = any("0" <= ch <= "9" for ch in token)
    has_sym = ("+" in token) or ("/" in token) or token.endswith("=")
    return (has_upper and has_lower and has_digit) and (has_sym or len(token) >= 48)


def redact_secrets(text: str) -> str:
    """Redact common API keys, private keys, bearer tokens, passwords, and base64 secrets."""
    if not text:
        return ""
    out = _PEM_KEY_RE.sub("[REDACTED:ssh_private_key]", text)
    out = _BEARER_RE.sub(r"\1[REDACTED:authorization_bearer]", out)
    out = _ANTHROPIC_RE.sub("[REDACTED:anthropic_api_key]", out)
    out = _OPENAI_RE.sub("[REDACTED:openai_api_key]", out)
    out = _GOOGLE_RE.sub("[REDACTED:google_api_key]", out)
    out = _GITHUB_RE.sub("[REDACTED:github_token]", out)
    out = _PASSWORD_RE.sub(r"\1[REDACTED:secret]", out)
    out = _BASE64_CANDIDATE_RE.sub(
        lambda m: "[REDACTED:base64_secret]" if _looks_like_secret_b64(m.group(0)) else m.group(0),
        out,
    )
    return out
