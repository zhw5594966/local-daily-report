"""Main-process client managing the persistent local indra-ocr worker."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.ocr.indra_worker import LEN_HEADER, REQ_HEADER, REQUIRED_MODEL_FILES


@dataclass
class OcrResult:
    ok: bool
    text: str = ""
    line_count: int = 0
    elapsed_ms: int = 0
    error: str = ""


class IndraOcrClient:
    """Manages a single warm indra-ocr subprocess with auto-restart."""

    def __init__(self, python_exe: str, model_dir: str):
        self.python_exe, self.model_dir = self._resolve_paths(python_exe, model_dir)
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._req_id = 0
        self._load_ms: int | None = None
        self._last_error: str = ""
        self._consecutive_failures = 0
        self._next_retry_ts = 0.0
        worker_dir = Path(__file__).resolve().parent
        if getattr(sys, "frozen", False):
            worker_dir = worker_dir.parents[1] / "ocr"
        self._worker_script = str(worker_dir / "indra_worker.py")

    @staticmethod
    def _resolve_paths(python_exe: str, model_dir: str) -> tuple[str, str]:
        if getattr(sys, "frozen", False):
            root = Path(__file__).resolve().parents[2] / "ocr"
            return str(root / "runtime" / "python.exe"), str(root / "models")
        return python_exe, model_dir

    def configure(self, python_exe: str, model_dir: str) -> None:
        python_exe, model_dir = self._resolve_paths(python_exe, model_dir)
        with self._lock:
            changed = (python_exe != self.python_exe) or (model_dir != self.model_dir)
            self.python_exe = python_exe
            self.model_dir = model_dir
            if changed:
                self._stop_locked()
                self._consecutive_failures = 0
                self._next_retry_ts = 0.0

    def check_environment(self) -> dict[str, Any]:
        py_path = Path(self.python_exe)
        model_path = Path(self.model_dir)
        missing_models = [f for f in REQUIRED_MODEL_FILES if not (model_path / f).is_file()]
        return {
            "python_exe": str(py_path),
            "python_exists": py_path.is_file(),
            "model_dir": str(model_path),
            "model_dir_exists": model_path.is_dir(),
            "missing_models": missing_models,
            "ready": py_path.is_file() and Path(self._worker_script).is_file() and not missing_models,
            "worker_running": self._proc is not None and self._proc.poll() is None,
            "load_ms": self._load_ms,
            "last_error": self._last_error,
        }

    def _read_exact(self, stream, size: int) -> bytes:
        buf = bytearray()
        while len(buf) < size:
            chunk = stream.read(size - len(buf))
            if not chunk:
                raise EOFError("OCR Worker 管道提前关闭")
            buf.extend(chunk)
        return bytes(buf)

    def _read_reply_locked(self) -> dict[str, Any]:
        assert self._proc is not None and self._proc.stdout is not None
        raw_len = self._read_exact(self._proc.stdout, LEN_HEADER.size)
        (length,) = LEN_HEADER.unpack(raw_len)
        raw_body = self._read_exact(self._proc.stdout, length)
        return json.loads(raw_body.decode("utf-8"))

    def _ensure_started_locked(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        if time.time() < self._next_retry_ts:
            return False

        env_info = self.check_environment()
        if not env_info["ready"]:
            self._last_error = (
                f"OCR 路径不可用: python={env_info['python_exists']}, "
                f"missing={env_info['missing_models']}"
            )
            return False

        creationflags = 0
        if os.name == "nt":
            creationflags = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]

        try:
            self._proc = subprocess.Popen(
                [self.python_exe, self._worker_script, "--model-dir", self.model_dir],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                creationflags=creationflags,
            )
            ready = self._read_reply_locked()
            if not ready.get("ok"):
                self._last_error = str(ready.get("error", "OCR Worker 启动失败"))
                self._stop_locked()
                self._record_failure_locked()
                return False
            self._load_ms = int(ready.get("load_ms", 0))
            self._last_error = ""
            self._consecutive_failures = 0
            return True
        except Exception as exc:
            self._last_error = f"启动 OCR Worker 失败: {exc}"
            self._stop_locked()
            self._record_failure_locked()
            return False

    def _record_failure_locked(self) -> None:
        self._consecutive_failures += 1
        delay = min(60.0, 2.0 ** min(self._consecutive_failures, 5))
        self._next_retry_ts = time.time() + delay

    def _stop_locked(self) -> None:
        if self._proc is not None:
            for stream in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
            try:
                self._proc.terminate()
                self._proc.wait(timeout=3)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None

    def recognize_bgra(self, width: int, height: int, bgra_bytes: bytes) -> OcrResult:
        if width <= 0 or height <= 0 or len(bgra_bytes) != width * height * 4:
            return OcrResult(ok=False, error="无效的 BGRA 图像数据")

        with self._lock:
            if not self._ensure_started_locked():
                return OcrResult(ok=False, error=self._last_error or "OCR Worker 未就绪")
            assert self._proc is not None and self._proc.stdin is not None
            self._req_id += 1
            req_id = self._req_id
            try:
                self._proc.stdin.write(REQ_HEADER.pack(req_id, width, height))
                self._proc.stdin.write(bgra_bytes)
                self._proc.stdin.flush()
                reply = self._read_reply_locked()
                if not reply.get("ok"):
                    err = str(reply.get("error", "OCR 推理错误"))
                    self._last_error = err
                    return OcrResult(ok=False, error=err, elapsed_ms=int(reply.get("elapsed_ms", 0)))
                self._last_error = ""
                return OcrResult(
                    ok=True,
                    text=str(reply.get("text", "")),
                    line_count=int(reply.get("line_count", 0)),
                    elapsed_ms=int(reply.get("elapsed_ms", 0)),
                )
            except Exception as exc:
                self._last_error = f"OCR 管道通信异常: {exc}"
                self._stop_locked()
                self._record_failure_locked()
                return OcrResult(ok=False, error=self._last_error)

    def ping(self) -> OcrResult:
        with self._lock:
            if not self._ensure_started_locked():
                return OcrResult(ok=False, error=self._last_error or "OCR Worker 未就绪")
            assert self._proc is not None and self._proc.stdin is not None
            self._req_id += 1
            try:
                self._proc.stdin.write(REQ_HEADER.pack(self._req_id, 0, 0))
                self._proc.stdin.flush()
                reply = self._read_reply_locked()
                return OcrResult(ok=bool(reply.get("ok")), elapsed_ms=int(reply.get("elapsed_ms", 0)))
            except Exception as exc:
                self._last_error = f"OCR Ping 失败: {exc}"
                self._stop_locked()
                return OcrResult(ok=False, error=self._last_error)

    def shutdown(self) -> None:
        with self._lock:
            self._stop_locked()
