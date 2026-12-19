"""Fish Audio Studio 本地后端服务（纯标准库 ThreadingHTTPServer）。

特性:
- 100% 复用 fish_audio_app 核心模块
- 支持标准 HTTP 206 Partial Content Range 请求（长音频拖动更顺滑）
- 支持持久化输出目录与跨会话历史索引 (history.json)
- 支持分段合成句间停顿调节 (pause_ms) 与一键打包导出分轨 ZIP
- 支持自定义 HTTP 代理配置
"""

from __future__ import annotations

import base64
import copy
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import urllib.parse
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

from .api_client import FishAudioClient
from .audio_utils import get_audio_duration, merge_audio_bytes
from .config_store import load_config, save_config
from .constants import (
    AUDIO_FORMATS,
    AVAILABLE_TTS_MODELS,
    DEFAULT_PARAMS,
    EMOTION_TAGS,
    LATENCY_MODES,
    MP3_BITRATES,
    MULTI_SPEAKER_UNSUPPORTED_MODELS,
    SAMPLE_RATES,
    TTS_ENDPOINT,
    VOICE_LANGUAGES,
    VOICE_SORT_OPTIONS,
)
from .script_parser import (
    extract_roles_from_script,
    parse_dialogue_script,
    parse_script_segments,
)

WEB_UI_DIR = Path(__file__).resolve().parent / "web_ui"
DEFAULT_OUTPUT_DIR = Path.home() / "FishAudioStudio" / "outputs"
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


@dataclass
class StudioClip:
    clip_id: str
    timestamp: str
    model: str
    voice_label: str
    audio_format: str
    text_preview: str
    file_path: str
    size_bytes: int
    elapsed_sec: float
    duration_sec: float
    is_script: bool
    raw_text: str
    payload_snapshot: dict[str, Any] = field(default_factory=dict)
    role_voices_snapshot: dict[str, list[str]] = field(default_factory=dict)
    segment_files: list[dict[str, str]] = field(default_factory=list)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "clip_id": self.clip_id,
            "timestamp": self.timestamp,
            "model": self.model,
            "voice_label": self.voice_label,
            "audio_format": self.audio_format,
            "text_preview": self.text_preview,
            "size_bytes": self.size_bytes,
            "elapsed_sec": round(self.elapsed_sec, 2),
            "duration_sec": round(self.duration_sec, 2),
            "is_script": self.is_script,
            "raw_text": self.raw_text,
            "payload_snapshot": self.payload_snapshot,
            "role_voices_snapshot": self.role_voices_snapshot,
            "has_segments": bool(self.segment_files),
            "segment_count": len(self.segment_files),
            "audio_url": f"/api/audio/{self.clip_id}",
            "segments_zip_url": f"/api/audio/{self.clip_id}/segments.zip"
            if self.segment_files
            else "",
        }

    def to_storage_dict(self) -> dict[str, Any]:
        data = self.to_public_dict()
        data["file_path"] = self.file_path
        data["segment_files"] = self.segment_files
        return data

    @classmethod
    def from_storage_dict(cls, data: dict[str, Any]) -> Optional["StudioClip"]:
        fpath = str(data.get("file_path", ""))
        if not fpath or not os.path.exists(fpath):
            return None
        return cls(
            clip_id=str(data.get("clip_id", "")),
            timestamp=str(data.get("timestamp", "")),
            model=str(data.get("model", "")),
            voice_label=str(data.get("voice_label", "")),
            audio_format=str(data.get("audio_format", "mp3")),
            text_preview=str(data.get("text_preview", "")),
            file_path=fpath,
            size_bytes=int(data.get("size_bytes", 0)),
            elapsed_sec=float(data.get("elapsed_sec", 0.0)),
            duration_sec=float(data.get("duration_sec", 0.0)),
            is_script=bool(data.get("is_script", False)),
            raw_text=str(data.get("raw_text", "")),
            payload_snapshot=dict(data.get("payload_snapshot") or {}),
            role_voices_snapshot=dict(data.get("role_voices_snapshot") or {}),
            segment_files=list(data.get("segment_files") or []),
        )


class StudioState:
    """工作站运行时状态（线程安全，支持持久化输出目录与跨会话历史）。"""

    def __init__(self) -> None:
        self.client = FishAudioClient()
        self.temp_dir = Path(tempfile.mkdtemp(prefix="fish_studio_tmp_"))
        self.lock = threading.Lock()
        self.clip_seq = 0
        self.clips: dict[str, StudioClip] = {}
        self.history_order: list[str] = []
        self.preview_files: dict[str, str] = {}
        self.logs: list[str] = []
        self.active_req_id = 0
        self.gen_status: dict[str, Any] = {
            "running": False,
            "stage": "就绪",
            "elapsed": 0.0,
            "bytes": 0,
            "req_id": 0,
        }
        self._gen_start_ts = 0.0

        cfg = load_config()
        self.persist_history = bool(cfg.get("persist_history", True))
        self.output_dir = Path(
            str(cfg.get("output_dir") or DEFAULT_OUTPUT_DIR)
        ).expanduser()
        self.proxy_url = str(cfg.get("proxy_url", "")).strip()

        if self.persist_history:
            self._load_persisted_history()
        self.add_log(
            f"Fish Studio 后端已就绪 | 输出目录: {self.output_dir} | API: {TTS_ENDPOINT}"
        )

    def _history_index_path(self) -> Path:
        return self.output_dir / "history.json"

    def _load_persisted_history(self) -> None:
        idx_path = self._history_index_path()
        if not idx_path.exists():
            return
        try:
            items = json.loads(idx_path.read_text(encoding="utf-8"))
            if not isinstance(items, list):
                return
            for item in items:
                if not isinstance(item, dict):
                    continue
                clip = StudioClip.from_storage_dict(item)
                if clip and clip.clip_id:
                    self.clips[clip.clip_id] = clip
                    self.history_order.append(clip.clip_id)
        except Exception:
            pass

    def save_persisted_history(self) -> None:
        if not self.persist_history:
            return
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            with self.lock:
                payload = [
                    self.clips[cid].to_storage_dict()
                    for cid in self.history_order[:120]
                    if cid in self.clips
                ]
            tmp = self._history_index_path().with_suffix(".tmp")
            tmp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(tmp, self._history_index_path())
        except Exception:
            pass

    def update_runtime_settings(self, cfg: dict[str, Any]) -> None:
        with self.lock:
            self.persist_history = bool(cfg.get("persist_history", True))
            out_str = str(cfg.get("output_dir") or "").strip()
            self.output_dir = (
                Path(out_str).expanduser() if out_str else DEFAULT_OUTPUT_DIR
            )
            self.proxy_url = str(cfg.get("proxy_url", "")).strip()

    def add_log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        with self.lock:
            self.logs.append(f"[{ts}] {msg}")
            if len(self.logs) > 300:
                self.logs = self.logs[-300:]

    def next_audio_file(self, prefix: str, ext: str, temporary: bool = False) -> Path:
        with self.lock:
            self.clip_seq += 1
            seq = self.clip_seq
            base_dir = (
                self.temp_dir
                if (temporary or not self.persist_history)
                else self.output_dir
            )
        base_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
        safe_prefix = "".join(ch if ch not in r'\/:*?"<>|' else "_" for ch in prefix)
        return base_dir / f"{safe_prefix}_{ts}_{seq:03d}.{ext}"

    def cleanup(self) -> None:
        self.save_persisted_history()
        shutil.rmtree(self.temp_dir, ignore_errors=True)


def _make_handler(state: StudioState, session_token: str) -> type[BaseHTTPRequestHandler]:
    class StudioRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, data: Any, status: int = 200) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_bytes(
            self,
            raw: bytes,
            content_type: str,
            status: int = 200,
            download_name: Optional[str] = None,
            support_range: bool = False,
        ) -> None:
            total = len(raw)
            range_hdr = self.headers.get("Range", "").strip() if support_range else ""
            if support_range and range_hdr and not download_name:
                m = RANGE_RE.match(range_hdr)
                if m:
                    start_s, end_s = m.group(1), m.group(2)
                    if start_s == "" and end_s != "":
                        suffix_len = int(end_s)
                        start = max(0, total - suffix_len)
                        end = total - 1
                    else:
                        start = int(start_s) if start_s else 0
                        end = int(end_s) if end_s else total - 1
                    if start >= total or start > end:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{total}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    end = min(end, total - 1)
                    chunk = raw[start : end + 1]
                    self.send_response(206)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.end_headers()
                    self.wfile.write(chunk)
                    return

            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(total))
            if support_range:
                self.send_header("Accept-Ranges", "bytes")
            if download_name:
                encoded = urllib.parse.quote(download_name)
                self.send_header(
                    "Content-Disposition",
                    f"attachment; filename*=UTF-8''{encoded}",
                )
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def _check_token(self) -> bool:
            hdr = self.headers.get("X-Studio-Token", "")
            if hdr == session_token:
                return True
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            return qs.get("token", [""])[0] == session_token

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path in ("/", "/index.html"):
                self._serve_index()
                return
            if path in ("/styles.css", "/app.js"):
                self._serve_static(path.lstrip("/"))
                return

            if not self._check_token():
                self._send_json({"error": "未授权的本地请求"}, status=403)
                return

            if path == "/api/bootstrap":
                cfg = load_config()
                if not cfg.get("api_key") and os.environ.get("FISH_API_KEY"):
                    cfg["api_key"] = os.environ["FISH_API_KEY"]
                cfg.setdefault("output_dir", str(DEFAULT_OUTPUT_DIR))
                cfg.setdefault("persist_history", True)
                cfg.setdefault("proxy_url", "")
                with state.lock:
                    history = [
                        state.clips[cid].to_public_dict()
                        for cid in state.history_order
                        if cid in state.clips
                    ]
                    logs = list(state.logs)
                self._send_json(
                    {
                        "constants": {
                            "models": AVAILABLE_TTS_MODELS,
                            "multi_speaker_unsupported": list(
                                MULTI_SPEAKER_UNSUPPORTED_MODELS
                            ),
                            "formats": AUDIO_FORMATS,
                            "mp3_bitrates": MP3_BITRATES,
                            "sample_rates": SAMPLE_RATES,
                            "latency_modes": LATENCY_MODES,
                            "languages": VOICE_LANGUAGES,
                            "sort_options": [
                                {"label": lbl, "value": val}
                                for lbl, val in VOICE_SORT_OPTIONS
                            ],
                            "emotion_tags": [
                                {"label": lbl, "tag": tag}
                                for lbl, tag in EMOTION_TAGS
                            ],
                            "defaults": DEFAULT_PARAMS,
                        },
                        "config": cfg,
                        "history": history,
                        "logs": logs,
                    }
                )
                return

            if path == "/api/status":
                with state.lock:
                    st = dict(state.gen_status)
                    if st["running"]:
                        st["elapsed"] = round(
                            time.perf_counter() - state._gen_start_ts, 1
                        )
                    logs = list(state.logs[-80:])
                self._send_json({"status": st, "logs": logs})
                return

            if path.startswith("/api/audio/") and path.endswith("/segments.zip"):
                clip_id = (
                    path.removeprefix("/api/audio/")
                    .removesuffix("/segments.zip")
                    .strip("/")
                )
                with state.lock:
                    clip = state.clips.get(clip_id)
                if not clip or not clip.segment_files:
                    self._send_json({"error": "没有可导出的分轨文件"}, status=404)
                    return
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                    for seg in clip.segment_files:
                        src = seg.get("path", "")
                        lbl = seg.get("label", "segment")
                        if src and os.path.exists(src):
                            safe_lbl = "".join(
                                ch if ch not in r'\/:*?"<>|' else "_" for ch in lbl
                            )
                            zf.write(src, arcname=f"{safe_lbl}.{clip.audio_format}")
                self._send_bytes(
                    buf.getvalue(),
                    "application/zip",
                    download_name=f"fish_segments_{clip.timestamp.replace(':', '')}.zip",
                )
                return

            if path.startswith("/api/audio/"):
                clip_id = path.removeprefix("/api/audio/").strip("/")
                qs = urllib.parse.parse_qs(parsed.query)
                as_download = qs.get("download", ["0"])[0] == "1"
                with state.lock:
                    clip = state.clips.get(clip_id)
                if not clip or not os.path.exists(clip.file_path):
                    self._send_json({"error": "音频不存在"}, status=404)
                    return
                raw = Path(clip.file_path).read_bytes()
                ctype = mimetypes.guess_type(clip.file_path)[0] or "audio/mpeg"
                dl_name = (
                    f"fish_studio_{clip.timestamp.replace(':', '')}.{clip.audio_format}"
                    if as_download
                    else None
                )
                self._send_bytes(
                    raw, ctype, download_name=dl_name, support_range=True
                )
                return

            if path.startswith("/api/preview-audio/"):
                pid = path.removeprefix("/api/preview-audio/").strip("/")
                with state.lock:
                    fpath = state.preview_files.get(pid)
                if not fpath or not os.path.exists(fpath):
                    self._send_json({"error": "试听音频不存在"}, status=404)
                    return
                raw = Path(fpath).read_bytes()
                ctype = mimetypes.guess_type(fpath)[0] or "audio/mpeg"
                self._send_bytes(raw, ctype, support_range=True)
                return

            self._send_json({"error": "接口不存在"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_token():
                self._send_json({"error": "未授权的本地请求"}, status=403)
                return

            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json({"error": f"无效的 JSON 请求体: {exc}"}, status=400)
                return

            if path == "/api/config":
                try:
                    save_config(body)
                    state.update_runtime_settings(body)
                    self._send_json({"ok": True})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=500)
                return

            if path == "/api/voices":
                self._handle_list_voices(body)
                return

            if path == "/api/voice-preview":
                self._handle_voice_preview(body)
                return

            if path == "/api/script/extract":
                roles = extract_roles_from_script(str(body.get("script", "")))
                self._send_json({"roles": roles})
                return

            if path == "/api/script/preview":
                self._handle_script_preview(body)
                return

            if path == "/api/synthesize":
                self._handle_synthesize(body)
                return

            if path == "/api/cancel":
                with state.lock:
                    state.active_req_id += 1
                    state.gen_status["running"] = False
                    state.gen_status["stage"] = "已取消"
                state.add_log("用户取消了当前合成请求。")
                self._send_json({"ok": True})
                return

            if path == "/api/history/delete":
                clip_id = str(body.get("clip_id", ""))
                with state.lock:
                    clip = state.clips.pop(clip_id, None)
                    if clip_id in state.history_order:
                        state.history_order.remove(clip_id)
                if clip and os.path.exists(clip.file_path):
                    try:
                        os.remove(clip.file_path)
                    except Exception:
                        pass
                state.save_persisted_history()
                self._send_json({"ok": True})
                return

            if path == "/api/logs/clear":
                with state.lock:
                    state.logs.clear()
                self._send_json({"ok": True})
                return

            self._send_json({"error": "接口不存在"}, status=404)

        def _serve_index(self) -> None:
            html_path = WEB_UI_DIR / "index.html"
            html = html_path.read_text(encoding="utf-8").replace(
                "__STUDIO_TOKEN__", session_token
            )
            self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8")

        def _serve_static(self, filename: str) -> None:
            target = WEB_UI_DIR / filename
            if not target.exists():
                self._send_json({"error": "静态资源不存在"}, status=404)
                return
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            if filename.endswith(".css"):
                ctype = "text/css; charset=utf-8"
            elif filename.endswith(".js"):
                ctype = "application/javascript; charset=utf-8"
            self._send_bytes(target.read_bytes(), ctype)

        def _handle_list_voices(self, body: dict[str, Any]) -> None:
            api_key = str(body.get("api_key", "")).strip()
            if not api_key:
                self._send_json({"error": "请先在设置页填入 Fish Audio API Key。"}, status=400)
                return
            proxy = str(body.get("proxy_url", state.proxy_url)).strip()
            title = str(body.get("title", ""))
            only_self = bool(body.get("only_self", False))
            page = int(body.get("page", 1))
            page_size = int(body.get("page_size", 24))
            sort_by = str(body.get("sort_by", "score"))
            language = str(body.get("language", ""))
            state.add_log(
                f"查询音色库: keyword='{title}', lang={language or '全部'}, sort={sort_by}, page={page}"
            )
            try:
                items, total = state.client.list_models(
                    api_key=api_key,
                    title=title,
                    only_self=only_self,
                    page_number=page,
                    page_size=page_size,
                    sort_by=sort_by,
                    language=language,
                    proxy_url=proxy,
                )
                normalized = []
                for item in items:
                    samples = item.get("samples") or []
                    sample_url = ""
                    for s in samples:
                        if isinstance(s, dict) and s.get("audio"):
                            sample_url = str(s["audio"])
                            break
                    normalized.append(
                        {
                            "id": item.get("_id") or item.get("id") or "",
                            "title": item.get("title") or "未命名音色",
                            "description": (item.get("description") or "")[:120],
                            "languages": item.get("languages") or [],
                            "tags": (item.get("tags") or [])[:4],
                            "task_count": item.get("task_count", 0),
                            "like_count": item.get("like_count", 0),
                            "author": (item.get("author") or {}).get("nickname", ""),
                            "sample_url": sample_url,
                        }
                    )
                self._send_json(
                    {
                        "items": normalized,
                        "total": max(total, len(normalized)),
                        "page": page,
                        "page_size": page_size,
                    }
                )
            except Exception as exc:
                state.add_log(f"查询音色失败: {exc}")
                self._send_json({"error": str(exc)}, status=502)

        def _handle_voice_preview(self, body: dict[str, Any]) -> None:
            url = str(body.get("sample_url", "")).strip()
            api_key = str(body.get("api_key", "")).strip()
            proxy = str(body.get("proxy_url", state.proxy_url)).strip()
            if not url:
                self._send_json({"error": "该音色未提供试听样例。"}, status=400)
                return
            try:
                data, ext = state.client.download_audio_url(
                    url, api_key=api_key, proxy_url=proxy
                )
                fpath = state.next_audio_file("preview", ext, temporary=True)
                fpath.write_bytes(data)
                pid = f"pv_{secrets.token_hex(6)}"
                with state.lock:
                    state.preview_files[pid] = str(fpath)
                self._send_json({"audio_url": f"/api/preview-audio/{pid}"})
            except Exception as exc:
                state.add_log(f"下载试听音频失败: {exc}")
                self._send_json({"error": str(exc)}, status=502)

        def _handle_script_preview(self, body: dict[str, Any]) -> None:
            script_text = str(body.get("script", ""))
            role_voices = body.get("role_voices") or {}
            role_map = {
                str(r): (str(v[0]) if isinstance(v, list) and v else str(v))
                for r, v in role_voices.items()
            }
            try:
                formatted, ref_ids, ordered = parse_dialogue_script(script_text, role_map)
                self._send_json(
                    {
                        "formatted_text": formatted,
                        "reference_ids": ref_ids,
                        "ordered_roles": ordered,
                    }
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)

        def _handle_synthesize(self, body: dict[str, Any]) -> None:
            api_key = str(body.get("api_key", "")).strip()
            if not api_key:
                self._send_json({"error": "请先在设置页填入 Fish Audio API Key。"}, status=400)
                return

            proxy = str(body.get("proxy_url", state.proxy_url)).strip()
            mode = str(body.get("mode", "single"))  # single | script
            script_synth_mode = str(body.get("script_synth_mode", "native"))
            pause_ms = max(0, min(2000, int(body.get("pause_ms", 250))))
            model = str(body.get("model", DEFAULT_PARAMS["model"]))
            audio_format = str(body.get("format", DEFAULT_PARAMS["format"]))
            params = body.get("params") or {}

            base_payload: dict[str, Any] = {
                "format": audio_format,
                "latency": str(params.get("latency", DEFAULT_PARAMS["latency"])),
                "temperature": round(float(params.get("temperature", 0.7)), 2),
                "top_p": round(float(params.get("top_p", 0.7)), 2),
                "normalize": bool(params.get("normalize", True)),
                "chunk_length": int(round(float(params.get("chunk_length", 200)))),
                "prosody": {
                    "speed": round(float(params.get("speed", 1.0)), 2),
                    "volume": round(float(params.get("volume", 0.0)), 1),
                },
            }
            if audio_format == "mp3":
                base_payload["mp3_bitrate"] = int(params.get("mp3_bitrate", 128))
            sr = str(params.get("sample_rate", "默认"))
            if sr and sr != "默认":
                base_payload["sample_rate"] = int(sr)
            seed_str = str(params.get("seed", "")).strip()
            if seed_str:
                try:
                    base_payload["seed"] = int(seed_str)
                except ValueError:
                    self._send_json({"error": "Seed 必须为整数。"}, status=400)
                    return

            payload = copy.deepcopy(base_payload)
            segments: list[tuple[str, str]] = []
            role_map: dict[str, str] = {}
            role_voices_snapshot: dict[str, list[str]] = {}
            raw_text = ""
            voice_label = ""
            text_preview = ""

            if mode == "script":
                raw_text = str(body.get("script", "")).rstrip("\n")
                rv_in = body.get("role_voices") or {}
                for r, info in rv_in.items():
                    if isinstance(info, list) and len(info) >= 2:
                        role_map[str(r)] = str(info[0])
                        role_voices_snapshot[str(r)] = [str(info[0]), str(info[1])]
                    else:
                        role_map[str(r)] = str(info)
                        role_voices_snapshot[str(r)] = [str(info), ""]

                if script_synth_mode == "segmented":
                    if audio_format not in ("mp3", "wav"):
                        self._send_json(
                            {"error": "分段逐句合并目前仅支持 mp3 和 wav 格式。"},
                            status=400,
                        )
                        return
                    try:
                        segments = parse_script_segments(
                            raw_text, known_roles=set(role_map)
                        )
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, status=400)
                        return
                    ordered_roles = list(dict.fromkeys(r for r, _ in segments))
                    missing = [
                        r for r in ordered_roles if not role_map.get(r, "").strip()
                    ]
                    if missing:
                        self._send_json(
                            {"error": "以下角色未配置音色 ID：" + "、".join(missing)},
                            status=400,
                        )
                        return
                    voice_label = f"分段剧本({len(segments)}句)"
                    text_preview = f"[分段] {'/'.join(ordered_roles[:3])}"
                else:
                    if model in MULTI_SPEAKER_UNSUPPORTED_MODELS:
                        self._send_json(
                            {
                                "error": f"模型 {model} 不支持原生多角色，请切换模型或改用分段逐句合成。"
                            },
                            status=400,
                        )
                        return
                    try:
                        formatted_text, ref_ids, ordered_roles = parse_dialogue_script(
                            raw_text, role_map
                        )
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, status=400)
                        return
                    payload["text"] = formatted_text
                    payload["reference_id"] = ref_ids
                    voice_label = f"多角色({len(ordered_roles)}人)"
                    text_preview = f"[剧本] {'/'.join(ordered_roles[:3])}"
            else:
                raw_text = str(body.get("text", "")).strip()
                if not raw_text:
                    self._send_json({"error": "请输入要合成的文本内容。"}, status=400)
                    return
                payload["text"] = raw_text

                ref_b64 = str(body.get("ref_audio_base64", "")).strip()
                ref_name = str(body.get("ref_audio_name", "参考音频")).strip()
                ref_text = str(body.get("ref_audio_text", "")).strip()
                if ref_b64:
                    try:
                        ref_bytes = base64.b64decode(ref_b64)
                    except Exception:
                        self._send_json({"error": "参考音频解码失败。"}, status=400)
                        return
                    payload["references"] = [{"audio": ref_bytes, "text": ref_text}]
                    voice_label = f"零样本({ref_name[:12]})"
                else:
                    ref_id = str(body.get("reference_id", "")).strip()
                    if ref_id:
                        payload["reference_id"] = ref_id
                    custom_lbl = str(body.get("voice_label", "")).strip()
                    voice_label = custom_lbl or (ref_id[:8] if ref_id else "默认音色")
                text_preview = raw_text.replace("\n", " ")[:28]

            with state.lock:
                state.active_req_id += 1
                req_id = state.active_req_id
                state._gen_start_ts = time.perf_counter()
                state.gen_status = {
                    "running": True,
                    "stage": "正在调用 Fish Audio API...",
                    "elapsed": 0.0,
                    "bytes": 0,
                    "req_id": req_id,
                }

            def _is_cancelled() -> bool:
                with state.lock:
                    return req_id != state.active_req_id

            def _on_bytes(n: int) -> None:
                with state.lock:
                    if req_id == state.active_req_id:
                        state.gen_status["bytes"] = n

            state.add_log(
                f"POST {TTS_ENDPOINT} | model={model} | format={audio_format} | {voice_label}"
            )
            try:
                seg_meta: list[dict[str, str]] = []
                if mode == "script" and script_synth_mode == "segmented":
                    seg_chunks: list[bytes] = []
                    total_elapsed = 0.0
                    total_n = len(segments)
                    for idx, (role, utterance) in enumerate(segments, start=1):
                        if _is_cancelled():
                            self._send_json(
                                {"error": "请求已取消", "cancelled": True}, status=499
                            )
                            return
                        with state.lock:
                            state.gen_status["stage"] = (
                                f"正在合成第 {idx}/{total_n} 句 ({role})"
                            )
                        seg_payload = copy.deepcopy(base_payload)
                        seg_payload["text"] = utterance
                        seg_payload["reference_id"] = role_map[role].strip()
                        seg_bytes, _hdr, seg_elapsed = state.client.synthesize_tts(
                            api_key=api_key,
                            model=model,
                            payload=seg_payload,
                            on_bytes_received=_on_bytes,
                            is_cancelled=_is_cancelled,
                            proxy_url=proxy,
                        )
                        total_elapsed += seg_elapsed
                        seg_chunks.append(seg_bytes)
                        seg_path = state.next_audio_file(
                            f"seg_{idx:02d}_{role}", audio_format, temporary=False
                        )
                        seg_path.write_bytes(seg_bytes)
                        seg_meta.append(
                            {"label": f"{idx:02d}_{role}", "path": str(seg_path)}
                        )
                    with state.lock:
                        state.gen_status["stage"] = "正在合并音频..."
                    audio_bytes = merge_audio_bytes(
                        seg_chunks, audio_format, pause_ms=pause_ms
                    )
                    elapsed = total_elapsed
                else:
                    audio_bytes, _hdr, elapsed = state.client.synthesize_tts(
                        api_key=api_key,
                        model=model,
                        payload=payload,
                        on_bytes_received=_on_bytes,
                        is_cancelled=_is_cancelled,
                        proxy_url=proxy,
                    )

                if _is_cancelled():
                    self._send_json(
                        {"error": "请求已取消", "cancelled": True}, status=499
                    )
                    return

                out_path = state.next_audio_file(
                    "script" if mode == "script" else "tts", audio_format
                )
                out_path.write_bytes(audio_bytes)
                dur_sec = get_audio_duration(str(out_path))
                clip_id = f"clip_{secrets.token_hex(6)}"

                snapshot = {k: v for k, v in payload.items() if k != "references"}
                clip = StudioClip(
                    clip_id=clip_id,
                    timestamp=datetime.now().strftime("%H:%M:%S"),
                    model=model,
                    voice_label=voice_label,
                    audio_format=audio_format,
                    text_preview=text_preview,
                    file_path=str(out_path),
                    size_bytes=len(audio_bytes),
                    elapsed_sec=elapsed,
                    duration_sec=dur_sec,
                    is_script=(mode == "script"),
                    raw_text=raw_text,
                    payload_snapshot=snapshot,
                    role_voices_snapshot=role_voices_snapshot,
                    segment_files=seg_meta,
                )
                with state.lock:
                    state.clips[clip_id] = clip
                    state.history_order.insert(0, clip_id)
                    state.gen_status["running"] = False
                    state.gen_status["stage"] = f"合成完成 ({elapsed:.2f}s)"
                state.save_persisted_history()

                state.add_log(
                    f"合成成功! 耗时 {elapsed:.2f}s | {len(audio_bytes)/1024:.1f} KB"
                )
                self._send_json({"clip": clip.to_public_dict()})
            except Exception as exc:
                with state.lock:
                    state.gen_status["running"] = False
                    state.gen_status["stage"] = "请求失败"
                state.add_log(f"合成失败: {exc}")
                self._send_json({"error": str(exc)}, status=502)

    return StudioRequestHandler


def start_studio_server(
    host: str = "127.0.0.1", port: int = 0
) -> tuple[ThreadingHTTPServer, StudioState, str, str]:
    """启动本地工作站后台服务，返回 (server, state, url, session_token)。"""
    state = StudioState()
    token = secrets.token_urlsafe(24)
    handler_cls = _make_handler(state, token)
    server = ThreadingHTTPServer((host, port), handler_cls)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, state, url, token
