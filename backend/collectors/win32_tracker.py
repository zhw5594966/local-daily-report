"""Win32 active window, process name, AFK idle, and lock-screen detector."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
from dataclasses import dataclass
from pathlib import Path

FRIENDLY_APP_NAMES: dict[str, str] = {
    "code.exe": "VS Code",
    "cursor.exe": "Cursor",
    "windsurf.exe": "Windsurf",
    "pycharm64.exe": "PyCharm",
    "idea64.exe": "IntelliJ IDEA",
    "webstorm64.exe": "WebStorm",
    "goland64.exe": "GoLand",
    "devenv.exe": "Visual Studio",
    "warp.exe": "Warp",
    "windowsterminal.exe": "Windows 终端",
    "wt.exe": "Windows 终端",
    "powershell.exe": "PowerShell",
    "pwsh.exe": "PowerShell",
    "cmd.exe": "命令提示符",
    "chrome.exe": "谷歌浏览器",
    "msedge.exe": "Edge 浏览器",
    "firefox.exe": "Firefox",
    "wechat.exe": "微信",
    "weixin.exe": "微信",
    "wxwork.exe": "企业微信",
    "qq.exe": "QQ",
    "dingtalk.exe": "钉钉",
    "feishu.exe": "飞书",
    "lark.exe": "飞书",
    "slack.exe": "Slack",
    "wemeetapp.exe": "腾讯会议",
    "zoom.exe": "Zoom",
    "winword.exe": "Word",
    "excel.exe": "Excel",
    "powerpnt.exe": "PowerPoint",
    "wps.exe": "WPS Office",
    "obsidian.exe": "Obsidian",
    "notion.exe": "Notion",
    "typora.exe": "Typora",
    "figma.exe": "Figma",
    "photoshop.exe": "Photoshop",
    "blender.exe": "Blender",
    "maya.exe": "Maya",
    "explorer.exe": "文件资源管理器",
    "notepad.exe": "记事本",
    "notepad++.exe": "Notepad++",
    "postman.exe": "Postman",
    "apifox.exe": "Apifox",
    "outlook.exe": "Outlook",
    "foxmail.exe": "Foxmail",
    "todesk.exe": "ToDesk",
    "qoder.exe": "Qoder",
    "paseo.exe": "Paseo",
}


@dataclass
class WindowSample:
    hwnd: int
    pid: int
    process_name: str
    app_display_name: str
    exe_path: str
    window_title: str
    rect: tuple[int, int, int, int]
    idle_seconds: float
    is_locked: bool


def enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def friendly_app_name(process_name: str) -> str:
    low = (process_name or "").lower()
    if low in FRIENDLY_APP_NAMES:
        return FRIENDLY_APP_NAMES[low]
    stem = Path(process_name).stem if process_name else "未知应用"
    return stem or "未知应用"


if os.name == "nt":
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    DESKTOP_SWITCHDESKTOP = 0x0100

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]

    kernel32.GetTickCount64.restype = ctypes.c_uint64
    user32.GetForegroundWindow.restype = wt.HWND
    user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    user32.IsIconic.argtypes = [wt.HWND]
    user32.OpenInputDesktop.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    user32.OpenInputDesktop.restype = wt.HANDLE
    user32.CloseDesktop.argtypes = [wt.HANDLE]
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wt.HANDLE,
        wt.DWORD,
        wt.LPWSTR,
        ctypes.POINTER(wt.DWORD),
    ]


def get_idle_seconds() -> float:
    if os.name != "nt":
        return 0.0
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not user32.GetLastInputInfo(ctypes.byref(lii)):
        return 0.0
    tick32 = kernel32.GetTickCount64() & 0xFFFFFFFF
    elapsed_ms = (tick32 - lii.dwTime) & 0xFFFFFFFF
    return elapsed_ms / 1000.0


def is_desktop_locked() -> bool:
    if os.name != "nt":
        return False
    hdesk = user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
    if not hdesk:
        return True
    user32.CloseDesktop(hdesk)
    return False


def _query_process_path(pid: int) -> str:
    if pid <= 0 or os.name != "nt":
        return ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf_size = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(handle)


def sample_foreground_window() -> WindowSample:
    """Capture current foreground window metadata and system idle state."""
    if os.name != "nt":
        return WindowSample(0, 0, "unknown", "Unknown", "", "", (0, 0, 0, 0), 0.0, False)

    locked = is_desktop_locked()
    idle_sec = get_idle_seconds()
    if locked:
        return WindowSample(0, 0, "LockApp.exe", "锁屏", "", "系统已锁屏", (0, 0, 0, 0), max(idle_sec, 999.0), True)

    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return WindowSample(0, 0, "idle", "桌面", "", "", (0, 0, 0, 0), idle_sec, False)

    pid_val = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
    pid = int(pid_val.value)
    exe_path = _query_process_path(pid)
    process_name = Path(exe_path).name if exe_path else f"pid_{pid}.exe"

    length = user32.GetWindowTextLengthW(hwnd)
    if length > 0:
        tbuf = ctypes.create_unicode_buffer(length + 2)
        user32.GetWindowTextW(hwnd, tbuf, length + 2)
        title = tbuf.value.strip()
    else:
        title = ""

    rect_obj = wt.RECT()
    if user32.IsIconic(hwnd) or not user32.GetWindowRect(hwnd, ctypes.byref(rect_obj)):
        rect = (0, 0, 0, 0)
    else:
        rect = (int(rect_obj.left), int(rect_obj.top), int(rect_obj.right), int(rect_obj.bottom))

    return WindowSample(
        hwnd=hwnd,
        pid=pid,
        process_name=process_name,
        app_display_name=friendly_app_name(process_name),
        exe_path=exe_path,
        window_title=title,
        rect=rect,
        idle_seconds=idle_sec,
        is_locked=False,
    )
