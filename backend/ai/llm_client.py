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


def _chat_completion_once(profile: dict[str, Any], messages: list[dict[str, str]]) -> tuple[str, str | None, bool]:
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
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(f"模型接口返回错误: {data['error']}")
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"模型未返回有效 choices: {raw[:200]}")
    choice = choices[0]
    msg = choice.get("message") or {}
    content = str(msg.get("content") or "").strip()
    had_reasoning = bool(msg.get("reasoning_content"))
    finish_reason = choice.get("finish_reason")
    return content, finish_reason, had_reasoning


def chat_completion(profile: dict[str, Any], messages: list[dict[str, str]]) -> str:
    content, finish_reason, had_reasoning = _chat_completion_once(profile, messages)
    if not content and had_reasoning and finish_reason == "length":
        cur_max = int(profile.get("max_tokens", 2048))
        if cur_max < 8192:
            boosted = {
                **profile,
                "max_tokens": max(8192, min(16384, cur_max * 4)),
                "timeout_sec": max(120, int(profile.get("timeout_sec", 60))),
            }
            content, finish_reason, had_reasoning = _chat_completion_once(boosted, messages)
    if not content:
        if had_reasoning and finish_reason == "length":
            raise RuntimeError("模型思考过程耗尽了 max_tokens 未输出正文，请在「模型与设置」中调大 max_tokens（建议 8192 及以上）")
        raise RuntimeError("模型返回了空内容，请检查模型配置或稍后重试")
    return content


def _stream_chat_completion_once(
    profile: dict[str, Any], messages: list[dict[str, str]]
) -> tuple[Generator[str, None, None], dict[str, Any]]:
    req = _build_request(profile, messages, stream=True)
    timeout = max(10, int(profile.get("timeout_sec", 120)))
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"模型接口返回 HTTP {exc.code}: {detail}") from exc
    except Exception as exc:
        raise RuntimeError(f"连接模型接口失败: {exc}") from exc

    state: dict[str, Any] = {
        "yielded": False,
        "had_reasoning": False,
        "finish_reason": None,
        "error": None,
    }

    def _gen() -> Generator[str, None, None]:
        non_sse_lines: list[str] = []
        try:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                if not line.startswith("data:"):
                    if not line.startswith(":") and not line.startswith("event:"):
                        non_sse_lines.append(line)
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except Exception:
                    continue
                if isinstance(chunk, dict) and chunk.get("error"):
                    state["error"] = str(chunk["error"])
                    break
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                if choice.get("finish_reason"):
                    state["finish_reason"] = choice.get("finish_reason")
                delta = choice.get("delta") or {}
                if delta.get("reasoning_content"):
                    state["had_reasoning"] = True
                piece = delta.get("content")
                if not piece and isinstance(choice.get("message"), dict):
                    msg = choice["message"]
                    if msg.get("reasoning_content"):
                        state["had_reasoning"] = True
                    piece = msg.get("content")
                if piece:
                    state["yielded"] = True
                    yield str(piece)

            # Handle gateways that return plain JSON even when stream=true
            if not state["yielded"] and non_sse_lines:
                raw_json = "\n".join(non_sse_lines)
                try:
                    data = json.loads(raw_json)
                    if isinstance(data, dict) and data.get("error"):
                        state["error"] = str(data["error"])
                    else:
                        choices = (data.get("choices") or []) if isinstance(data, dict) else []
                        if choices:
                            choice = choices[0]
                            state["finish_reason"] = choice.get("finish_reason")
                            msg = choice.get("message") or {}
                            if msg.get("reasoning_content"):
                                state["had_reasoning"] = True
                            piece = msg.get("content")
                            if piece:
                                state["yielded"] = True
                                yield str(piece)
                except Exception:
                    pass
        finally:
            resp.close()

    return _gen(), state


def stream_chat_completion(
    profile: dict[str, Any], messages: list[dict[str, str]]
) -> Generator[str, None, None]:
    gen, state = _stream_chat_completion_once(profile, messages)
    for piece in gen:
        yield piece

    if state["error"]:
        raise RuntimeError(f"模型流式接口返回错误: {state['error']}")

    if not state["yielded"] and state["had_reasoning"] and state["finish_reason"] == "length":
        cur_max = int(profile.get("max_tokens", 2048))
        if cur_max < 8192:
            boosted = {
                **profile,
                "max_tokens": max(8192, min(16384, cur_max * 4)),
                "timeout_sec": max(120, int(profile.get("timeout_sec", 60))),
            }
            gen2, state2 = _stream_chat_completion_once(boosted, messages)
            for piece in gen2:
                yield piece
            state = state2
            if state["error"]:
                raise RuntimeError(f"模型流式接口返回错误: {state['error']}")

    if not state["yielded"]:
        if state["had_reasoning"] and state["finish_reason"] == "length":
            raise RuntimeError("模型思考过程耗尽了 max_tokens 未输出正文，请在「模型与设置」中调大 max_tokens（建议 8192 及以上）")
        raise RuntimeError("模型流式返回了空内容，请检查模型配置或稍后重试")


def test_connection(profile: dict[str, Any]) -> dict[str, Any]:
    if not is_profile_usable(profile):
        return {"ok": False, "error": "请填写完整的 Base URL、Model 名称与 API Key（本地模型可留空 Key）"}
    t0 = time.perf_counter()
    try:
        reply = chat_completion(
            {**profile, "max_tokens": 256, "temperature": 0.0, "timeout_sec": 30},
            [{"role": "user", "content": "请回复 OK"}],
        )
        return {
            "ok": True,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "reply": reply[:80],
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
