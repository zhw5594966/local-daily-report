"""Persistent local indra-ocr worker over binary stdin/stdout pipe.

Launched with D:\\indra-ocr-tool\\runtime\\python.exe so the ONNX model loads
once and stays warm in memory. Raw BGRA frames arrive over stdin and are
discarded immediately after inference (zero disk writes).
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import time
from pathlib import Path

REQUIRED_MODEL_FILES = (
    "det.onnx",
    "order.onnx",
    "meta.json",
    "script.onnx",
    "rec.onnx",
    "rec_cjk.onnx",
)
MAX_PIXELS = 32 * 1024 * 1024
MAX_DIM = 1920
REQ_HEADER = struct.Struct("<QII")  # req_id, width, height
LEN_HEADER = struct.Struct("<I")


def load_engine(model_dir: Path):
    missing = [name for name in REQUIRED_MODEL_FILES if not (model_dir / name).is_file()]
    if missing:
        raise FileNotFoundError(f"模型文件缺失: {', '.join(missing)}")
    import indra_ocr

    return indra_ocr.load(path=model_dir, providers=["CPUExecutionProvider"])


def recognize_bgra(engine, width: int, height: int, pixels: bytes) -> tuple[str, int]:
    import cv2
    import numpy as np

    bgra = np.frombuffer(pixels, dtype=np.uint8).reshape((height, width, 4))
    bgr = cv2.cvtColor(bgra, cv2.COLOR_BGRA2BGR)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    # Downscale ultra-wide / 4K frames gently to keep CPU latency crisp while preserving readability
    h, w = gray.shape
    if max(w, h) > MAX_DIM:
        scale = MAX_DIM / float(max(w, h))
        gray = cv2.resize(gray, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
        h, w = gray.shape

    # Pad small crops into document-like canvas (proven optimization from D:\indra-ocr-tool)
    if w < 640 or h < 400 or w > h * 3 or h > w * 3:
        fill = int(np.median(gray))
        margin = max(32, min(h, w) // 4)
        pw = max(640, w + 2 * margin)
        ph = max(400, h + 2 * margin)
        if pw > ph * 3:
            ph = (pw + 2) // 3
        elif ph > pw * 3:
            pw = (ph + 2) // 3
        canvas = np.full((ph, pw), fill, dtype=np.uint8)
        xo = (pw - w) // 2
        yo = (ph - h) // 2
        canvas[yo : yo + h, xo : xo + w] = gray
    else:
        canvas = gray

    result = engine.ocr(canvas, turn=False)
    lines: list[tuple[tuple[float, float, float, float], str]] = []
    for line in result.lines:
        text = (line.text or "").strip()
        if not text:
            continue
        left, top, right, bottom = map(float, line.box)
        if right - left >= 1 and bottom - top >= 1:
            lines.append(((left, top, right, bottom), text))

    if not lines:
        return "", 0

    heights = sorted(box[3] - box[1] for box, _ in lines)
    band = max(6.0, heights[len(heights) // 2]) * 0.75
    ordered = sorted(
        lines,
        key=lambda item: (round((item[0][1] + item[0][3]) / (2.0 * band)), item[0][0]),
    )

    merged_rows: list[str] = []
    cur_band: int | None = None
    cur_parts: list[str] = []
    for box, text in ordered:
        b = round((box[1] + box[3]) / (2.0 * band))
        if cur_band is None or b == cur_band:
            cur_parts.append(text)
            cur_band = b
        else:
            merged_rows.append(" ".join(cur_parts))
            cur_parts = [text]
            cur_band = b
    if cur_parts:
        merged_rows.append(" ".join(cur_parts))

    return "\n".join(merged_rows), len(lines)


def write_reply(sink, payload: dict) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    sink.write(LEN_HEADER.pack(len(raw)))
    sink.write(raw)
    sink.flush()


def main() -> int:
    parser = argparse.ArgumentParser(description="Persistent indra-ocr pipe worker")
    parser.add_argument("--model-dir", required=True, help="Path to indra-ocr models directory")
    args = parser.parse_args()

    source = sys.stdin.buffer
    sink = sys.stdout.buffer
    if os.name == "nt":
        import msvcrt

        msvcrt.setmode(source.fileno(), os.O_BINARY)
        msvcrt.setmode(sink.fileno(), os.O_BINARY)

    # Keep stdout clean for framed binary protocol; redirect library logs to stderr
    sys.stdout = sys.stderr

    model_dir = Path(args.model_dir)
    t0 = time.perf_counter()
    try:
        engine = load_engine(model_dir)
        load_ms = int((time.perf_counter() - t0) * 1000)
        write_reply(sink, {"event": "ready", "ok": True, "load_ms": load_ms})
    except Exception as exc:
        write_reply(sink, {"event": "ready", "ok": False, "error": f"Indra OCR 初始化失败: {exc}"})
        return 1

    while True:
        header = source.read(REQ_HEADER.size)
        if not header:
            return 0
        if len(header) != REQ_HEADER.size:
            return 1
        req_id, width, height = REQ_HEADER.unpack(header)
        if width == 0 and height == 0:
            # Ping health check
            write_reply(sink, {"req_id": req_id, "ok": True, "text": "", "line_count": 0, "elapsed_ms": 0})
            continue
        if width * height > MAX_PIXELS:
            write_reply(sink, {"req_id": req_id, "ok": False, "error": "图像尺寸超过限制"})
            return 1
        byte_len = width * height * 4
        pixels = bytearray()
        while len(pixels) < byte_len:
            chunk = source.read(byte_len - len(pixels))
            if not chunk:
                return 1
            pixels.extend(chunk)

        t1 = time.perf_counter()
        try:
            text, line_count = recognize_bgra(engine, width, height, bytes(pixels))
            elapsed_ms = int((time.perf_counter() - t1) * 1000)
            write_reply(
                sink,
                {
                    "req_id": req_id,
                    "ok": True,
                    "text": text,
                    "line_count": line_count,
                    "elapsed_ms": elapsed_ms,
                },
            )
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - t1) * 1000)
            write_reply(
                sink,
                {
                    "req_id": req_id,
                    "ok": False,
                    "error": str(exc),
                    "elapsed_ms": elapsed_ms,
                },
            )
        finally:
            del pixels


if __name__ == "__main__":
    sys.exit(main())
