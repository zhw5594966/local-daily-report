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
_WIN_DRIVE_PREFIX_RE = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z]:(?:[/\\][^\s\"'`<>|?*]*)?$"
)
_FILE_URL_PREFIX_RE = re.compile(r"file://[^\s?#\"'`<>()\[\]]*$", re.IGNORECASE)
_HTTP_URL_PATH_PREFIX_RE = re.compile(r"https?://[^\s?#\"'`<>()\[\]]*$", re.IGNORECASE)
_POSIX_PATH_PREFIX_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:\.{1,2})?/[^\s?#\"'`<>()\[\]]*$"
)
_FILE_EXT_SUFFIX_RE = re.compile(r"^\.[A-Za-z][A-Za-z0-9]{0,9}(?![A-Za-z0-9_])")


def _char_class(ch: str) -> int:
    if "A" <= ch <= "Z":
        return 0
    if "a" <= ch <= "z":
        return 1
    return 2


def _looks_like_random_b64_segments(segs: list[str]) -> bool:
    """Detect random base64 chunks accidentally split by '/' (high mixed-class churn)."""
    total_pairs = 0
    total_transitions = 0
    mixed_long_segs = 0
    for seg in segs:
        if len(seg) < 2:
            continue
        transitions = sum(
            1 for i in range(len(seg) - 1) if _char_class(seg[i]) != _char_class(seg[i + 1])
        )
        total_pairs += len(seg) - 1
        total_transitions += transitions
        has_upper = any("A" <= ch <= "Z" for ch in seg)
        has_lower = any("a" <= ch <= "z" for ch in seg)
        has_digit = any("0" <= ch <= "9" for ch in seg)
        if len(seg) >= 10 and has_upper and has_lower and has_digit and transitions >= 5:
            mixed_long_segs += 1
    if total_pairs == 0:
        return False
    ratio = total_transitions / total_pairs
    return ratio >= 0.48 or (mixed_long_segs >= 2 and ratio >= 0.35)


def _looks_like_path_or_url(text: str, start: int, end: int, token: str) -> bool:
    """Avoid redacting Windows/POSIX/UE file paths and URL paths as base64 secrets."""
    if token.endswith("="):
        return False

    prefix = text[max(0, start - 128) : start]
    suffix = text[end : end + 16]

    # 1. Windows drive paths (e.g., D:/Work/Repo/... or D:\Work\VeryLongAssetName.uasset)
    if _WIN_DRIVE_PREFIX_RE.search(prefix):
        if token.startswith("/") or prefix.endswith(("/", "\\")):
            return True

    # 2. Local file:// URLs
    if _FILE_URL_PREFIX_RE.search(prefix):
        return True

    # Reject '+' for non-local-path forms since '+' is a strong base64 signal.
    if "+" in token:
        return False

    # 3. HTTP(S) URL path segments (before any '?' query or '#' fragment)
    if _HTTP_URL_PATH_PREFIX_RE.search(prefix):
        return True

    # 4. Leading-slash paths (UE /Game/..., POSIX /Users/..., UNC //server/...)
    if token.startswith("/"):
        segs = [s for s in token.split("/") if s]
        if len(segs) >= 2 and all(len(s) <= 80 for s in segs):
            return not _looks_like_random_b64_segments(segs)
        if len(segs) == 1 and (
            _POSIX_PATH_PREFIX_RE.search(prefix) or _FILE_EXT_SUFFIX_RE.search(suffix)
        ):
            return not _looks_like_random_b64_segments(segs)
        return False

    # 5. Relative multi-segment paths (e.g., Work/RepoName/data/scenes/year2026/build.ma)
    if "/" in token:
        segs = [s for s in token.split("/") if s]
        if len(segs) >= 3 and all(len(s) <= 64 for s in segs):
            return not _looks_like_random_b64_segments(segs)
        if (
            len(segs) == 2
            and all(len(s) <= 64 for s in segs)
            and (_POSIX_PATH_PREFIX_RE.search(prefix) or _FILE_EXT_SUFFIX_RE.search(suffix))
        ):
            return not _looks_like_random_b64_segments(segs)

    return False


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
        lambda m: (
            m.group(0)
            if _looks_like_path_or_url(out, m.start(), m.end(), m.group(0))
            or not _looks_like_secret_b64(m.group(0))
            else "[REDACTED:base64_secret]"
        ),
        out,
    )
    return out
