"""跨平台音频播放器（支持播放、暂停/继续、停止、时长与进度拖动）。

核心修复与增强：
- Windows WinMM MCI 全部命令收口到专用单线程事件循环中执行，避免 mciSendStringW
  跨线程调用导致的状态误判（错误码 263）与按钮失灵问题。
- pygame 后端在 stop() 时调用 unload()，避免 Windows 下退出清理临时目录时文件句柄占用。
- 支持播放进度回调 on_progress(pos_sec, dur_sec) 与 seek(target_sec)。
"""

from __future__ import annotations

import ctypes
import os
import platform
import queue
import shutil
import signal
import subprocess
import threading
import time
from typing import Any, Callable, Optional

from .audio_utils import get_audio_duration

try:
    import pygame  # type: ignore

    HAS_PYGAME = True
except Exception:
    HAS_PYGAME = False


class _WinMMWorker:
    """专用单线程 WinMM MCI 工作器，确保所有 MCI 调用始终在同一线程执行。"""

    def __init__(
        self,
        alias: str,
        on_ended: Callable[[], None],
        on_progress: Callable[[float, float], None],
    ) -> None:
        self._alias = alias
        self._on_ended = on_ended
        self._on_progress = on_progress
        self._queue: queue.Queue[tuple[str, tuple[Any, ...], Optional[dict[str, Any]]]] = (
            queue.Queue()
        )
        self._closed = False
        self._is_open = False
        self._playing = False
        self._paused = False
        self._duration_sec = 0.0
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    @staticmethod
    def _mci_send(command: str) -> tuple[int, str]:
        buf = ctypes.create_unicode_buffer(256)
        err = ctypes.windll.winmm.mciSendStringW(command, buf, 255, 0)  # type: ignore[attr-defined]
        return err, buf.value

    def call(self, cmd: str, *args: Any, timeout: float = 5.0) -> Any:
        if self._closed:
            return None
        ev = threading.Event()
        holder: dict[str, Any] = {"event": ev, "result": None, "error": None}
        self._queue.put((cmd, args, holder))
        if not ev.wait(timeout):
            raise TimeoutError(f"WinMM MCI 命令超时: {cmd}")
        if holder["error"] is not None:
            raise holder["error"]
        return holder["result"]

    def close_worker(self) -> None:
        if self._closed:
            return
        try:
            self.call("shutdown", timeout=2.0)
        except Exception:
            pass
        self._closed = True

    def _close_device(self) -> None:
        if self._is_open:
            self._mci_send(f"stop {self._alias}")
            self._mci_send(f"close {self._alias}")
            self._is_open = False
        self._playing = False
        self._paused = False
        self._duration_sec = 0.0

    def _query_ms(self, prop: str) -> float:
        err, val = self._mci_send(f"status {self._alias} {prop}")
        if err == 0 and val.strip().isdigit():
            return int(val.strip()) / 1000.0
        return 0.0

    def _loop(self) -> None:
        while True:
            try:
                cmd, args, holder = self._queue.get(timeout=0.15)
            except queue.Empty:
                self._poll_status()
                continue

            try:
                res = self._handle_cmd(cmd, args)
                if holder is not None:
                    holder["result"] = res
            except Exception as exc:
                if holder is not None:
                    holder["error"] = exc
            finally:
                if holder is not None:
                    holder["event"].set()

            if cmd == "shutdown":
                return

    def _handle_cmd(self, cmd: str, args: tuple[Any, ...]) -> Any:
        if cmd == "play":
            file_path: str = args[0]
            self._close_device()
            safe_path = os.path.abspath(file_path).replace('"', "")
            err, _ = self._mci_send(f'open "{safe_path}" alias {self._alias}')
            if err != 0:
                raise RuntimeError(
                    f"Windows MCI 打开音频失败 (错误码 {err})。"
                    "若播放 opus 格式，建议切换为 mp3/wav 或安装 pygame。"
                )
            self._is_open = True
            self._mci_send(f"set {self._alias} time format milliseconds")
            dur = self._query_ms("length")
            if dur <= 0:
                dur = get_audio_duration(file_path)
            self._duration_sec = dur

            err, _ = self._mci_send(f"play {self._alias}")
            if err != 0:
                self._close_device()
                raise RuntimeError(f"Windows MCI 播放失败 (错误码 {err})")
            self._playing = True
            self._paused = False
            self._on_progress(0.0, self._duration_sec)
            return self._duration_sec

        if cmd == "pause":
            if self._is_open and self._playing and not self._paused:
                self._mci_send(f"pause {self._alias}")
                self._paused = True
            return None

        if cmd == "resume":
            if self._is_open and self._paused:
                self._mci_send(f"resume {self._alias}")
                self._paused = False
                self._playing = True
            return None

        if cmd == "seek":
            target_sec: float = max(0.0, float(args[0]))
            if self._is_open:
                if self._duration_sec > 0:
                    target_sec = min(target_sec, max(0.0, self._duration_sec - 0.05))
                ms = int(target_sec * 1000)
                if self._paused:
                    self._mci_send(f"seek {self._alias} to {ms}")
                else:
                    self._mci_send(f"play {self._alias} from {ms}")
                    self._playing = True
                    self._paused = False
                self._on_progress(target_sec, self._duration_sec)
            return None

        if cmd == "stop":
            self._close_device()
            return None

        if cmd == "shutdown":
            self._close_device()
            return None

        return None

    def _poll_status(self) -> None:
        if not self._is_open or not self._playing or self._paused:
            return
        err, mode = self._mci_send(f"status {self._alias} mode")
        mode_lower = mode.strip().lower()
        if err != 0 or mode_lower not in ("playing", "paused"):
            dur = self._duration_sec
            self._close_device()
            self._on_progress(dur, dur)
            self._on_ended()
            return
        pos = self._query_ms("position")
        self._on_progress(pos, self._duration_sec)


class AudioPlayer:
    """跨平台音频播放器，支持播放、暂停/继续、停止、进度查询与拖动。"""

    def __init__(
        self,
        on_state_change: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[float, float], None]] = None,
    ) -> None:
        self._on_state_change = on_state_change
        self._on_progress = on_progress
        self._system = platform.system()
        self._backend = self._detect_backend()
        self._state = "stopped"  # stopped | playing | paused
        self._current_file: Optional[str] = None
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._mci_alias = f"fish_audio_clip_{os.getpid()}"
        self._lock = threading.Lock()
        self._monitor_token = 0

        self._duration_sec = 0.0
        self._position_sec = 0.0
        self._pygame_seek_offset = 0.0
        self._subprocess_start_ts = 0.0
        self._subprocess_paused_at = 0.0

        self._winmm_worker: Optional[_WinMMWorker] = None

        if self._backend == "pygame":
            try:
                pygame.mixer.init()
            except Exception:
                self._backend = self._detect_native_backend()

        if self._backend == "winmm":
            self._winmm_worker = _WinMMWorker(
                alias=self._mci_alias,
                on_ended=self._handle_winmm_ended,
                on_progress=self._emit_progress,
            )

    @property
    def backend_name(self) -> str:
        return self._backend

    @property
    def state(self) -> str:
        return self._state

    @property
    def duration_sec(self) -> float:
        return self._duration_sec

    @property
    def position_sec(self) -> float:
        return self._position_sec

    @property
    def supports_seek(self) -> bool:
        return self._backend in ("winmm", "pygame")

    def _detect_backend(self) -> str:
        if HAS_PYGAME:
            return "pygame"
        return self._detect_native_backend()

    def _detect_native_backend(self) -> str:
        if self._system == "Windows":
            return "winmm"
        if self._system == "Darwin" and shutil.which("afplay"):
            return "afplay"
        for cmd in ("ffplay", "mpv", "mpg123", "paplay", "aplay"):
            if shutil.which(cmd):
                return cmd
        return "none"

    def _set_state(self, new_state: str) -> None:
        self._state = new_state
        if self._on_state_change:
            self._on_state_change(new_state)

    def _emit_progress(self, pos: float, dur: float) -> None:
        self._position_sec = max(0.0, pos)
        if dur > 0:
            self._duration_sec = dur
        if self._on_progress:
            self._on_progress(self._position_sec, self._duration_sec)

    def _handle_winmm_ended(self) -> None:
        with self._lock:
            if self._state != "stopped":
                self._set_state("stopped")

    def play(self, file_path: str) -> None:
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"音频文件不存在: {file_path}")

        self.stop()

        with self._lock:
            self._current_file = file_path
            self._monitor_token += 1
            token = self._monitor_token
            self._duration_sec = get_audio_duration(file_path)
            self._position_sec = 0.0

            if self._backend == "pygame":
                pygame.mixer.music.load(file_path)
                pygame.mixer.music.play()
                self._pygame_seek_offset = 0.0
                self._emit_progress(0.0, self._duration_sec)
                self._set_state("playing")
                threading.Thread(
                    target=self._watch_pygame, args=(token,), daemon=True
                ).start()
                return

            if self._backend == "winmm" and self._winmm_worker is not None:
                dur = self._winmm_worker.call("play", file_path)
                if dur and dur > 0:
                    self._duration_sec = dur
                self._set_state("playing")
                return

            if self._backend in (
                "afplay",
                "ffplay",
                "mpv",
                "mpg123",
                "paplay",
                "aplay",
            ):
                cmd = self._build_subprocess_cmd(self._backend, file_path)
                self._proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._subprocess_start_ts = time.monotonic()
                self._emit_progress(0.0, self._duration_sec)
                self._set_state("playing")
                threading.Thread(
                    target=self._watch_subprocess,
                    args=(self._proc, token),
                    daemon=True,
                ).start()
                return

            raise RuntimeError(
                "未检测到可用的音频播放后端。请安装 pygame (pip install pygame) "
                "或系统命令行播放器 (ffplay / mpv)。"
            )

    @staticmethod
    def _build_subprocess_cmd(backend: str, file_path: str) -> list[str]:
        if backend == "afplay":
            return ["afplay", file_path]
        if backend == "ffplay":
            return ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", file_path]
        if backend == "mpv":
            return ["mpv", "--no-video", "--really-quiet", file_path]
        if backend == "mpg123":
            return ["mpg123", "-q", file_path]
        if backend == "paplay":
            return ["paplay", file_path]
        return ["aplay", "-q", file_path]

    def seek(self, target_sec: float) -> None:
        """跳转到指定播放位置（秒）。仅在 winmm / pygame 后端下生效。"""
        with self._lock:
            if self._state == "stopped":
                return
            clamped = max(0.0, target_sec)
            if self._duration_sec > 0:
                clamped = min(clamped, max(0.0, self._duration_sec - 0.05))

            if self._backend == "winmm" and self._winmm_worker is not None:
                self._winmm_worker.call("seek", clamped)
                return

            if self._backend == "pygame":
                try:
                    was_paused = self._state == "paused"
                    pygame.mixer.music.play(start=clamped)
                    self._pygame_seek_offset = clamped
                    if was_paused:
                        pygame.mixer.music.pause()
                    self._emit_progress(clamped, self._duration_sec)
                except Exception:
                    pass

    def pause_or_resume(self) -> None:
        with self._lock:
            if self._state == "stopped":
                return

            if self._backend == "pygame":
                if self._state == "playing":
                    pygame.mixer.music.pause()
                    self._set_state("paused")
                elif self._state == "paused":
                    pygame.mixer.music.unpause()
                    self._set_state("playing")
                return

            if self._backend == "winmm" and self._winmm_worker is not None:
                if self._state == "playing":
                    self._winmm_worker.call("pause")
                    self._set_state("paused")
                elif self._state == "paused":
                    self._winmm_worker.call("resume")
                    self._set_state("playing")
                return

            if self._proc and self._proc.poll() is None and self._system != "Windows":
                if self._state == "playing":
                    os.kill(self._proc.pid, signal.SIGSTOP)
                    self._subprocess_paused_at = time.monotonic()
                    self._set_state("paused")
                elif self._state == "paused":
                    os.kill(self._proc.pid, signal.SIGCONT)
                    if self._subprocess_paused_at > 0:
                        self._subprocess_start_ts += (
                            time.monotonic() - self._subprocess_paused_at
                        )
                    self._set_state("playing")

    def stop(self) -> None:
        with self._lock:
            self._monitor_token += 1

            if self._backend == "pygame":
                try:
                    pygame.mixer.music.stop()
                    # 显式释放文件句柄，防止 Windows 退出清理临时文件时失败
                    if hasattr(pygame.mixer.music, "unload"):
                        pygame.mixer.music.unload()
                except Exception:
                    pass

            elif self._backend == "winmm" and self._winmm_worker is not None:
                try:
                    self._winmm_worker.call("stop")
                except Exception:
                    pass

            elif self._proc is not None:
                try:
                    if self._state == "paused" and self._system != "Windows":
                        os.kill(self._proc.pid, signal.SIGCONT)
                    if self._proc.poll() is None:
                        self._proc.terminate()
                        try:
                            self._proc.wait(timeout=1.0)
                        except subprocess.TimeoutExpired:
                            self._proc.kill()
                except Exception:
                    pass
                finally:
                    self._proc = None

            self._position_sec = 0.0
            self._emit_progress(0.0, self._duration_sec)
            self._set_state("stopped")

    def close(self) -> None:
        """程序退出时释放播放器资源。"""
        self.stop()
        if self._winmm_worker is not None:
            self._winmm_worker.close_worker()
            self._winmm_worker = None
        if self._backend == "pygame":
            try:
                pygame.mixer.quit()
            except Exception:
                pass

    def _watch_pygame(self, token: int) -> None:
        while True:
            time.sleep(0.15)
            with self._lock:
                if token != self._monitor_token:
                    return
                if self._state == "playing":
                    pos_ms = pygame.mixer.music.get_pos()
                    if pos_ms >= 0:
                        pos = self._pygame_seek_offset + pos_ms / 1000.0
                        if self._duration_sec > 0:
                            pos = min(pos, self._duration_sec)
                        self._emit_progress(pos, self._duration_sec)
                    if not pygame.mixer.music.get_busy():
                        self._emit_progress(self._duration_sec, self._duration_sec)
                        self._set_state("stopped")
                        return

    def _watch_subprocess(self, proc: subprocess.Popen[bytes], token: int) -> None:
        while proc.poll() is None:
            time.sleep(0.2)
            with self._lock:
                if token != self._monitor_token:
                    return
                if self._state == "playing":
                    elapsed = time.monotonic() - self._subprocess_start_ts
                    if self._duration_sec > 0:
                        elapsed = min(elapsed, self._duration_sec)
                    self._emit_progress(elapsed, self._duration_sec)
        with self._lock:
            if token == self._monitor_token:
                self._proc = None
                self._emit_progress(self._duration_sec, self._duration_sec)
                self._set_state("stopped")
