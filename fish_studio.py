#!/usr/bin/env python3
"""
Fish Audio Studio (酷炫桌面版) 启动入口。

启动优先级:
  1. 若已安装 pywebview (`pip install pywebview`) -> 启动原生 Windows WebView2 桌面窗口
  2. 否则自动检测系统内置 Microsoft Edge / Chrome -> 以独立桌面应用模式 (--app) 启动
  3. 均不可用时回退到系统默认浏览器打开本地工作站
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

from fish_audio_app.web_server import start_studio_server


def _find_chromium_app_browser() -> str | None:
    """查找 Windows / macOS / Linux 下支持 --app 独立窗口模式的 Edge 或 Chrome。"""
    candidates: list[str] = []
    if platform.system() == "Windows":
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        candidates.extend(
            [
                rf"{pf86}\Microsoft\Edge\Application\msedge.exe",
                rf"{pf}\Microsoft\Edge\Application\msedge.exe",
                rf"{pf}\Google\Chrome\Application\chrome.exe",
                rf"{pf86}\Google\Chrome\Application\chrome.exe",
                rf"{local}\Google\Chrome\Application\chrome.exe",
            ]
        )
    for name in ("msedge", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            candidates.append(found)

    for path in candidates:
        if path and Path(path).exists():
            return path
    return None


def main() -> None:
    server, state, url, _token = start_studio_server()
    try:
        # 优先使用 pywebview 原生桌面窗口
        try:
            import webview  # type: ignore

            webview.create_window(
                title="Fish Audio Studio — 语音合成与多角色剧本工作站",
                url=url,
                width=1280,
                height=860,
                min_size=(1024, 720),
                background_color="#0B0E14",
            )
            webview.start()
            return
        except ImportError:
            pass

        # 回退到系统 Edge / Chrome 独立桌面 App 窗口（零依赖、无地址栏）
        browser = _find_chromium_app_browser()
        if browser:
            print(f"[Fish Audio Studio] 已在桌面应用窗口启动: {url}")
            print("提示: 安装 `pip install pywebview` 可获得更原生的内置桌面窗口。关闭窗口或按 Ctrl+C 退出。")
            proc = subprocess.Popen(
                [
                    browser,
                    f"--app={url}",
                    "--window-size=1280,860",
                ]
            )
            try:
                proc.wait()
            except KeyboardInterrupt:
                pass
            return

        # 最终回退到默认浏览器
        print(f"[Fish Audio Studio] 本地服务已启动: {url} (按 Ctrl+C 退出)")
        webbrowser.open(url)
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        state.cleanup()


if __name__ == "__main__":
    main()
