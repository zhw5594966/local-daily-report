"""OpenAI Chat Completions compatible HTTP client (sync & streaming SSE)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Generator

from backend.db.repository import Repository


def is_local_endpoint(base_url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(base_url).hostname or "").lower()
        return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1")
    except Exception:
        return False


def is_profile_usable(profile: dict[str, Any] | None) -> bool:
    if not profile:
        return False
    base_url = str(profile.get("base_url", "")).strip()
    model = str(profile.get("model", "")).strip()
    api_key = str(profile.get("api_key", "")).strip()
    if not base_url or not model:
        return False
    if is_local_endpoint(base_url):
        return True
    return bool(api_key)


def resolve_llm_profile(repo: Repository, purpose: str = "summary") -> dict[str, Any] | None:
    llm_cfg = repo.get_setting("llm", {})
    profiles = llm_cfg.get("profiles", [])
    if not profiles:
        return None
    target_id = (
        llm_cfg.get("report_profile_id") if purpose == "report" else llm_cfg.get("summary_profile_id")
    )
    for p in profiles:
        if p.get("id") == target_id:
            return p
    return profiles[0]


def _endpoint_url(base_url: str) -> str:
    clean = base_url.strip().rstrip("/")
    if clean.endswith("/chat/completions"):
        return clean
    return f"{clean}/chat/completions"


def _build_request(profile: dict[str, Any], messages: list[dict[str, str]], stream: bool) -> urllib.request.Request:
    url = _endpoint_url(str(profile.get("base_url", "")))
    payload: dict[str, Any] = {
        "model": str(profile.get("model", "")),
        "messages": messages,
        "temperature": float(profile.get("temperature", 0.3)),
        "max_tokens": int(profile.get("max_tokens", 2048)),
        "stream": stream,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if stream else "application/json",
        "User-Agent": "LocalDailyReportAssistant/1.0",
    }
    api_key = str(profile.get("api_key", "")).strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return urllib.request.Request(url, data=body, headers=headers, method="POST")


def chat_completion(profile: dict[str, Any], messages: list[dict[str, str]]) -> str:
    req = _build_request(profile, messages, stream=False)
    timeout = max(5, int(profile.get("timeout_sec", 60)))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"模型接口返回 HTTP {exc.code}: {detail}") from exc
    except Exception as exc:
        raise RuntimeError(f"连接模型接口失败: {exc}") from exc

    data = json.loads(raw)
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"模型未返回有效 choices: {raw[:200]}")
    msg = choices[0].get("message") or {}
    return str(msg.get("content") or "").strip()


def stream_chat_completion(
    profile: dict[str, Any], messages: list[dict[str, str]]
) -> Generator[str, None, None]:
    req = _build_request(profile, messages, stream=True)
    timeout = max(10, int(profile.get("timeout_sec", 90)))
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"模型接口返回 HTTP {exc.code}: {detail}") from exc
    except Exception as exc:
        raise RuntimeError(f"连接模型接口失败: {exc}") from exc

    try:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except Exception:
                continue
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            piece = delta.get("content")
            if piece:
                yield str(piece)
    finally:
        resp.close()


def test_connection(profile: dict[str, Any]) -> dict[str, Any]:
    if not is_profile_usable(profile):
        return {"ok": False, "error": "请填写完整的 Base URL、Model 名称与 API Key（本地模型可留空 Key）"}
    t0 = time.perf_counter()
    try:
        reply = chat_completion(
            {**profile, "max_tokens": 32, "temperature": 0.0, "timeout_sec": 20},
            [{"role": "user", "content": "请回复 OK"}],
        )
        return {
            "ok": True,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "reply": reply[:80],
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
