"""In-memory Windows GDI screen capture with frame-change deduplication.

Captures directly into RAM as top-down BGRA bytes and never writes screenshots to disk.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
from dataclasses import dataclass

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
DIB_RGB_COLORS = 0
BI_RGB = 0
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SM_CXSCREEN = 0
SM_CYSCREEN = 1


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wt.DWORD * 3),
    ]


@dataclass
class CapturedFrame:
    width: int
    height: int
    bgra: bytes


def _virtual_screen_bounds() -> tuple[int, int, int, int]:
    user32 = ctypes.windll.user32
    vx = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
    vy = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
    vw = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    vh = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    return vx, vy, vx + vw, vy + vh


def _primary_screen_bounds() -> tuple[int, int, int, int]:
    user32 = ctypes.windll.user32
    w = int(user32.GetSystemMetrics(SM_CXSCREEN))
    h = int(user32.GetSystemMetrics(SM_CYSCREEN))
    return 0, 0, w, h


def capture_region_bgra(rect: tuple[int, int, int, int] | None = None) -> CapturedFrame | None:
    """Capture a screen rectangle in memory as top-down BGRA bytes."""
    if os.name != "nt":
        return None

    vx0, vy0, vx1, vy1 = _virtual_screen_bounds()
    if rect is None:
        left, top, right, bottom = _primary_screen_bounds()
    else:
        left = max(vx0, rect[0])
        top = max(vy0, rect[1])
        right = min(vx1, rect[2])
        bottom = min(vy1, rect[3])

    width = right - left
    height = bottom - top
    if width < 120 or height < 80:
        return None

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return None

    hdc_mem = None
    hbitmap = None
    old_obj = None
    try:
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        if not hdc_mem:
            return None
        hbitmap = gdi32.CreateCompatibleBitmap(hdc_screen, width, height)
        if not hbitmap:
            return None
        old_obj = gdi32.SelectObject(hdc_mem, hbitmap)
        if not gdi32.BitBlt(hdc_mem, 0, 0, width, height, hdc_screen, left, top, SRCCOPY | CAPTUREBLT):
            return None

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # negative = top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB

        buf = ctypes.create_string_buffer(width * height * 4)
        lines = gdi32.GetDIBits(hdc_mem, hbitmap, 0, height, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
        if lines == 0:
            return None
        return CapturedFrame(width=width, height=height, bgra=buf.raw)
    finally:
        if hdc_mem and old_obj:
            gdi32.SelectObject(hdc_mem, old_obj)
        if hbitmap:
            gdi32.DeleteObject(hbitmap)
        if hdc_mem:
            gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(0, hdc_screen)


class FrameDiffChecker:
    """Fast downsampled luminance difference check to avoid OCR on static screens."""

    def __init__(self, grid_w: int = 64, grid_h: int = 36):
        self.grid_w = grid_w
        self.grid_h = grid_h
        self._last_by_key: dict[str, bytes] = {}

    def _signature(self, frame: CapturedFrame) -> bytes:
        try:
            import cv2
            import numpy as np

            arr = np.frombuffer(frame.bgra, dtype=np.uint8).reshape((frame.height, frame.width, 4))
            gray = cv2.cvtColor(arr, cv2.COLOR_BGRA2GRAY)
            small = cv2.resize(gray, (self.grid_w, self.grid_h), interpolation=cv2.INTER_AREA)
            return small.tobytes()
        except Exception:
            # Lightweight pure-Python fallback sampling
            step_x = max(1, frame.width // self.grid_w)
            step_y = max(1, frame.height // self.grid_h)
            out = bytearray()
            raw = frame.bgra
            stride = frame.width * 4
            for y in range(0, frame.height, step_y)[: self.grid_h]:
                row_off = y * stride
                for x in range(0, frame.width, step_x)[: self.grid_w]:
                    p = row_off + x * 4
                    out.append((raw[p] + raw[p + 1] + raw[p + 2]) // 3)
            return bytes(out)

    def change_ratio(self, key: str, frame: CapturedFrame) -> float:
        sig = self._signature(frame)
        prev = self._last_by_key.get(key)
        self._last_by_key[key] = sig
        if prev is None or len(prev) != len(sig) or not sig:
            return 1.0
        diff = sum(abs(a - b) for a, b in zip(prev, sig))
        return diff / (len(sig) * 255.0)
