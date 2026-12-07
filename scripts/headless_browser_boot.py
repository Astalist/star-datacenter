"""Edge launcher for managed datacenter uploads without a visible window.

This module only changes how the Edge process starts; the original uploader's
CDP helpers and publishing logic stay unchanged.
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path
import psutil


def _owns_headless_port(port, user_data_dir):
    expected = str(Path(user_data_dir).resolve()).replace('/', '\\').casefold()
    for process in psutil.process_iter(['name', 'cmdline']):
        try:
            if 'msedge' not in (process.info['name'] or '').casefold():
                continue
            args = process.info['cmdline'] or []
            profile = next((arg.split('=', 1)[1] for arg in args if arg.startswith('--user-data-dir=')), '')
            if (f'--remote-debugging-port={port}' in args and '--headless=new' in args
                    and profile.replace('/', '\\').casefold() == expected):
                return True
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            pass
    return False


def ensure_browser(port, user_data_dir, edge_path=None, wait=45):
    import browser_boot

    if browser_boot._cdp_up(port):
        if not _owns_headless_port(port, user_data_dir):
            raise RuntimeError(f"端口 {port} 已被其他浏览器占用，不能继续无界面上传")
        browser_boot.clean_tabs_once(port)
        return
    edge = Path(edge_path or browser_boot.EDGE_PATH)
    if not edge.is_file():
        raise RuntimeError(f"找不到 Edge: {edge}")
    Path(user_data_dir).mkdir(parents=True, exist_ok=True)
    flags = [
        str(edge), "--headless=new", "--disable-gpu",
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={user_data_dir}",
        "--remote-allow-origins=*", "--no-first-run",
        "--no-default-browser-check", "--restore-last-session=false",
        "--disk-cache-size=16777216", "--disable-background-networking",
        "--disable-component-update", "--disable-sync", "--disable-edge-shopping",
        "--disable-features=EdgeShopping,EdgeWallet,msEdgeOptimizationGuide,msEdgeEntityExtraction,NetworkPrediction",
        "--metrics-recording-only", "--no-pings",
        browser_boot.POST_URL,
    ]
    process = subprocess.Popen(flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        for _ in range(wait):
            if browser_boot._cdp_up(port):
                time.sleep(3)
                browser_boot.clean_tabs_once(port)
                return
            if process.poll() is not None:
                raise RuntimeError("无界面 Edge 在 CDP 就绪前退出")
            time.sleep(1)
        raise RuntimeError(f"无界面 Edge 启动后 {wait}s 内 CDP 仍不可用")
    except BaseException:
        try:
            if browser_boot._cdp_up(port):
                browser_boot.close_browser(port)
            elif process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
        except Exception:
            pass
        raise
