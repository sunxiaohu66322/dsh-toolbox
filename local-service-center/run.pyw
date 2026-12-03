"""本地服务控制中心 · 启动入口（双击或用快捷方式运行，不弹黑框）。"""
from __future__ import annotations

import ctypes
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def _single_instance() -> bool:
    """用系统命名互斥量挡住第二个实例，避免两个窗口同时改同一份配置。"""
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, "Local\\LocalServiceCenter.SingleInstance")
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return False
        globals()["_MUTEX_HANDLE"] = handle
        return True
    except Exception:
        return True


def _crash_log(text: str) -> None:
    try:
        from app import paths
        p = paths.LOG_DIR / "crash.log"
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"\n===== {paths.now_str()} =====\n{text}\n")
    except Exception:
        pass
    try:
        (HERE / "启动失败.log").write_text(text, encoding="utf-8")
    except Exception:
        pass


def main() -> int:
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication, QMessageBox

    from app import paths
    from app.ui import theme
    from app.ui.main_window import MainWindow

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(paths.APP_NAME)
    app.setApplicationDisplayName(paths.APP_NAME)
    app.setQuitOnLastWindowClosed(True)
    app.setStyleSheet(theme.STYLE)

    try:
        from app.ui.icon import ensure_assets
        assets = ensure_assets()
        if assets.get("png"):
            app.setWindowIcon(QIcon(assets["png"]))
    except Exception:
        pass

    win = MainWindow()
    win.show()

    # 带 --page watch 时：开机/双击快捷方式直达 DSH 监控页（替代原 9190 网页控制台入口）
    if "--page" in sys.argv:
        try:
            idx = sys.argv.index("--page")
            key = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else ""
            if key in getattr(win, "pages", {}):
                win.goto(key)
        except Exception:
            pass

    # 带 --selftest 时：自己验一遍再把结果写文件，然后退出（正常启动不走进这里）
    if "--selftest" in sys.argv:
        from app import paths as _paths
        from app import selftest
        out = _paths.DATA_DIR / "selftest-result.txt"
        bad = selftest.run(win, app, out)
        win.close()
        return 1 if bad else 0

    return app.exec()


def _wake_existing_window() -> bool:
    """第二个实例被单实例挡住时：不弹「已经在运行」的死提示，
    而是直接找到已在运行的那个窗口，把它还原、拉到最前。

    2026-10-28 修：主人反馈「exe 打不开」——其实程序一直在跑（可能缩在托盘），
    双击只弹了一句提示就退出，看起来就是打不开。以后双击 = 唤出窗口。
    """
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        EnumWindows = user32.EnumWindows
        EnumWindowsProc = ctypes.WINFUNCTYPE(
            ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        GetWindowText = user32.GetWindowTextW
        GetWindowTextLength = user32.GetWindowTextLengthW
        IsWindowVisible = user32.IsWindowVisible

        target = "本地服务控制中心"
        found = []

        def _cb(hwnd, _lparam):
            try:
                if not IsWindowVisible(hwnd):
                    return True
                n = GetWindowTextLength(hwnd)
                if n == 0 or n > 200:
                    return True
                buf = ctypes.create_unicode_buffer(n + 1)
                GetWindowText(hwnd, buf, n + 1)
                if target in (buf.value or ""):
                    found.append(hwnd)
            except Exception:
                pass
            return True

        EnumWindows(EnumWindowsProc(_cb), 0)
        if not found:
            return False
        hwnd = found[0]
        SW_RESTORE = 9
        user32.ShowWindow(hwnd, SW_RESTORE)
        # AttachThreadInput 技巧：跨进程抢前台，Windows 才肯把窗口提到最前
        try:
            cur_tid = kernel32_GetCurrentThreadId()
            tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
            if cur_tid != tgt_tid:
                user32.AttachThreadInput(tgt_tid, cur_tid, True)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                user32.AttachThreadInput(tgt_tid, cur_tid, False)
            else:
                user32.SetForegroundWindow(hwnd)
        except Exception:
            user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def kernel32_GetCurrentThreadId():
    import ctypes
    return ctypes.windll.kernel32.GetCurrentThreadId()


if __name__ == "__main__":
    if "--selftest" not in sys.argv and not _single_instance():
        woke = _wake_existing_window()
        if not woke:
            try:
                import ctypes as _c
                _c.windll.user32.MessageBoxW(
                    None, "本地服务控制中心已经在运行了，但没找到它的窗口。\n"
                    "请到屏幕右下角托盘里找它的图标，双击图标即可打开。",
                    "已经在运行", 0x40)
            except Exception:
                pass
        sys.exit(0)
    try:
        sys.exit(main())
    except Exception:
        text = traceback.format_exc()
        _crash_log(text)
        try:
            import ctypes as _c
            _c.windll.user32.MessageBoxW(
                None,
                "程序启动失败，错误信息已写到：\n"
                "本地服务控制中心\\data\\logs\\crash.log\n\n" + text[-1500:],
                "启动失败", 0x10)
        except Exception:
            pass
        sys.exit(1)
