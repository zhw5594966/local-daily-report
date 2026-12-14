"""PySide6 + QtWebEngineWidgets standalone desktop shell with Windows system tray."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import datetime as dt
import hashlib
import os
import sys
import threading
import webbrowser
from pathlib import Path

from backend.ai.report_generator import export_report_to_dir, generate_report_sync
from backend.api.server import set_windows_autostart
from backend.collectors.win32_tracker import enable_dpi_awareness
from backend.config import APP_NAME, APP_SLUG, DEFAULT_PORT, default_data_dir
from backend.main import AppRuntime


def _ensure_streams_for_pythonw() -> None:
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def _acquire_single_instance_mutex():
    if os.name != "nt":
        return None, True
    kernel32 = ctypes.windll.kernel32
    data_dir = os.path.normcase(str(default_data_dir().resolve()))
    data_key = hashlib.sha256(data_dir.encode("utf-8")).hexdigest()[:16]
    kernel32.CreateMutexW.restype = ctypes.wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
    handle = kernel32.CreateMutexW(None, False, f"Local\\{APP_SLUG}_{data_key}")
    ERROR_ALREADY_EXISTS = 183
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        return handle, False
    return handle, True


def run_desktop(minimized: bool = False, port: int = DEFAULT_PORT) -> int:
    _ensure_streams_for_pythonw()
    enable_dpi_awareness()

    mutex_handle, is_primary = _acquire_single_instance_mutex()
    if not is_primary:
        # Already running: open existing web UI in browser as immediate feedback
        webbrowser.open(f"http://127.0.0.1:{port}")
        return 0

    from PySide6.QtCore import QObject, Qt, QUrl, Signal
    from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMenu, QSystemTrayIcon

    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName(APP_NAME)
    qt_app.setQuitOnLastWindowClosed(False)

    def make_app_icon() -> QIcon:
        pix = QPixmap(64, 64)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor("#16a34a"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(4, 4, 56, 56, 16, 16)
        p.setPen(QColor("#ffffff"))
        font = QFont("Microsoft YaHei UI", 28, QFont.Weight.Bold)
        p.setFont(font)
        p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "日")
        p.end()
        return QIcon(pix)

    app_icon = make_app_icon()
    qt_app.setWindowIcon(app_icon)

    class UiBridge(QObject):
        notify_signal = Signal(str, str)
        pick_folder_signal = Signal(str, object)

    bridge = UiBridge()
    tray = QSystemTrayIcon(app_icon, qt_app)
    tray.setToolTip(f"{APP_NAME} · 本地静默记录中")

    def on_notify(title: str, msg: str) -> None:
        bridge.notify_signal.emit(title, msg)

    def pick_folder_from_worker(initial_dir: str) -> str:
        box = {"result": "", "event": threading.Event()}
        bridge.pick_folder_signal.emit(initial_dir, box)
        box["event"].wait(timeout=120)
        return box["result"]

    def handle_pick_folder(initial_dir: str, box: dict) -> None:
        try:
            chosen = QFileDialog.getExistingDirectory(window, "选择报告自动输出文件夹", initial_dir or "")
            box["result"] = chosen or ""
        finally:
            box["event"].set()

    runtime = AppRuntime(
        port=port,
        on_notify=on_notify,
        pick_folder_callback=pick_folder_from_worker,
    )
    url = runtime.start()

    class MainWindow(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle(f"{APP_NAME} · 本地离线隐私版")
            self.resize(1360, 860)
            self.setMinimumSize(1024, 680)
            self.web = QWebEngineView(self)
            self.web.setUrl(QUrl(url))
            self.setCentralWidget(self.web)
            self._shown_tray_hint = False

        def closeEvent(self, event) -> None:  # type: ignore[override]
            event.ignore()
            self.hide()
            if not self._shown_tray_hint:
                self._shown_tray_hint = True
                tray.showMessage(
                    APP_NAME,
                    "已最小化到系统托盘，继续在后台静默记录工作轨迹。",
                    QSystemTrayIcon.MessageIcon.Information,
                    3000,
                )

    window = MainWindow()
    bridge.notify_signal.connect(
        lambda t, m: tray.showMessage(t, m, QSystemTrayIcon.MessageIcon.Information, 4000)
    )
    bridge.pick_folder_signal.connect(handle_pick_folder)

    # Tray menu
    menu = QMenu()
    act_open = QAction("打开主界面", menu)
    act_pause = QAction("暂停自动记录", menu)
    act_gen_today = QAction("立即生成今日日报", menu)
    act_open_dir = QAction("打开报告导出目录", menu)
    act_browser = QAction("在浏览器中打开", menu)
    act_autostart = QAction("开机自动启动", menu)
    act_autostart.setCheckable(True)
    act_autostart.setChecked(bool(runtime.repo.get_setting("capture", {}).get("autostart", False)))
    act_quit = QAction("退出软件", menu)

    def show_window() -> None:
        window.show()
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized | Qt.WindowState.WindowActive)
        window.raise_()
        window.activateWindow()

    def toggle_pause() -> None:
        now_paused = not runtime.collector.is_paused()
        runtime.collector.set_paused(now_paused)
        act_pause.setText("恢复自动记录" if now_paused else "暂停自动记录")
        tray.setToolTip(f"{APP_NAME} · {'已暂停' if now_paused else '本地静默记录中'}")

    def quick_generate_today() -> None:
        def _worker():
            try:
                today_s = dt.date.today().strftime("%Y-%m-%d")
                rep = generate_report_sync(
                    runtime.repo, "daily", f"{today_s} 00:00", f"{today_s} 23:59", None, "", True, "manual"
                )
                out_dir = str(runtime.repo.get_setting("default_report_output_dir"))
                out_path = export_report_to_dir(
                    rep["content_md"], out_dir, "{type}_{date}.md", "daily", rep["template_name"], True
                )
                runtime.repo.update_report(int(rep["id"]), {"exported_path": str(out_path)})
                on_notify("今日日报已生成", f"已保存至 {out_path}")
            except Exception as exc:
                on_notify("日报生成失败", str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def open_export_dir() -> None:
        out_dir = Path(str(runtime.repo.get_setting("default_report_output_dir")))
        out_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(out_dir))  # type: ignore[attr-defined]

    def toggle_autostart(checked: bool) -> None:
        res = set_windows_autostart(checked)
        if res.get("ok"):
            runtime.repo.update_settings({"capture": {"autostart": checked}})
        else:
            act_autostart.setChecked(not checked)
            on_notify("开机自启设置失败", str(res.get("error", "")))

    def quit_all() -> None:
        tray.hide()
        runtime.stop()
        qt_app.quit()

    act_open.triggered.connect(show_window)
    act_pause.triggered.connect(toggle_pause)
    act_gen_today.triggered.connect(quick_generate_today)
    act_open_dir.triggered.connect(open_export_dir)
    act_browser.triggered.connect(lambda: webbrowser.open(url))
    act_autostart.triggered.connect(toggle_autostart)
    act_quit.triggered.connect(quit_all)

    menu.addAction(act_open)
    menu.addAction(act_pause)
    menu.addSeparator()
    menu.addAction(act_gen_today)
    menu.addAction(act_open_dir)
    menu.addAction(act_browser)
    menu.addSeparator()
    menu.addAction(act_autostart)
    menu.addSeparator()
    menu.addAction(act_quit)

    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: show_window()
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick)
        else None
    )
    tray.show()

    if not minimized:
        window.show()

    exit_code = qt_app.exec()
    runtime.stop()
    if mutex_handle and os.name == "nt":
        ctypes.windll.kernel32.CloseHandle(mutex_handle)
    return int(exit_code)


def main() -> int:
    parser = argparse.ArgumentParser(description="本地日报助手桌面端")
    parser.add_argument("--minimized", action="store_true", help="启动后仅驻留系统托盘")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    return run_desktop(minimized=args.minimized, port=args.port)


if __name__ == "__main__":
    sys.exit(main())
