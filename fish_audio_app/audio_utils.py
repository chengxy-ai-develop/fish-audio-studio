"""纯标准库音频时长解析与分段拼接工具（支持 WAV / MP3）。"""

from __future__ import annotations

import io
import os
import wave
from pathlib import Path
from typing import Sequence

# MPEG Audio 帧头比特率表 (kbps)
_MPEG1_L3_BITRATES = [
    0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0
]
_MPEG2_L3_BITRATES = [
    0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0
]
_SAMPLE_RATES = {
    3: [44100, 48000, 32000],  # MPEG 1
    2: [22050, 24000, 16000],  # MPEG 2
    0: [11025, 12000, 8000],   # MPEG 2.5
}


def get_audio_duration(file_path: str) -> float:
    """估算本地 WAV 或 MP3 音频时长（秒），无法解析时返回 0.0。"""
    if not file_path or not os.path.exists(file_path):
        return 0.0
    ext = Path(file_path).suffix.lower()
    if ext == ".wav":
        return _get_wav_duration(file_path)
    if ext == ".mp3":
        return _get_mp3_duration(file_path)
    return 0.0


def _get_wav_duration(file_path: str) -> float:
    try:
        with wave.open(file_path, "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            return frames / float(rate) if rate > 0 else 0.0
    except Exception:
        return 0.0


def _skip_id3v2(data: bytes) -> int:
    if len(data) >= 10 and data[:3] == b"ID3":
        # Synchsafe integer (4 x 7 bits)
        size = (
            ((data[6] & 0x7F) << 21)
            | ((data[7] & 0x7F) << 14)
            | ((data[8] & 0x7F) << 7)
            | (data[9] & 0x7F)
        )
        return min(len(data), 10 + size)
    return 0


def _strip_mp3_tags(data: bytes) -> bytes:
    """移除 MP3 首部 ID3v2 与尾部 ID3v1 标签，便于干净拼接多个 MP3 分段。"""
    start = _skip_id3v2(data)
    end = len(data)
    if end - start >= 128 and data[end - 128 : end - 125] == b"TAG":
        end -= 128
    return data[start:end]


def _get_mp3_duration(file_path: str) -> float:
    try:
        data = Path(file_path).read_bytes()
    except Exception:
        return 0.0

    pos = _skip_id3v2(data)
    n = len(data)
    total_duration = 0.0
    frames_parsed = 0

    while pos + 4 <= n:
        b0 = data[pos]
        b1 = data[pos + 1]
        if b0 != 0xFF or (b1 & 0xE0) != 0xE0:
            pos += 1
            continue

        version_id = (b1 >> 3) & 0x03
        layer_id = (b1 >> 1) & 0x03
        if version_id == 1 or layer_id != 1:  # 仅处理 Layer III
            pos += 1
            continue

        b2 = data[pos + 2]
        bitrate_idx = (b2 >> 4) & 0x0F
        sr_idx = (b2 >> 2) & 0x03
        padding = (b2 >> 1) & 0x01

        if bitrate_idx in (0, 15) or sr_idx == 3:
            pos += 1
            continue

        sr_table = _SAMPLE_RATES.get(version_id)
        if not sr_table:
            pos += 1
            continue
        sample_rate = sr_table[sr_idx]

        if version_id == 3:  # MPEG 1
            bitrate = _MPEG1_L3_BITRATES[bitrate_idx] * 1000
            samples_per_frame = 1152
            frame_len = int(144 * bitrate / sample_rate) + padding
        else:  # MPEG 2 / 2.5
            bitrate = _MPEG2_L3_BITRATES[bitrate_idx] * 1000
            samples_per_frame = 576
            frame_len = int(72 * bitrate / sample_rate) + padding

        if frame_len < 4 or pos + frame_len > n:
            break

        total_duration += samples_per_frame / float(sample_rate)
        frames_parsed += 1
        pos += frame_len

    return total_duration if frames_parsed > 0 else 0.0


def merge_audio_bytes(
    chunks: Sequence[bytes],
    audio_format: str,
    pause_ms: int = 250,
) -> bytes:
    """
    将多个同格式音频片段合并为单个音频字节流。
    - wav: 使用标准库 wave 拼接 PCM 帧，并在句间插入静音停顿
    - mp3: 去除中间片段的 ID3 标签后直接按帧拼接
    - 其他格式 (如 opus): 不支持纯标准库无损容器拼接，抛出明确提示
    """
    if not chunks:
        raise ValueError("没有可合并的音频片段。")
    if len(chunks) == 1:
        return chunks[0]

    fmt = audio_format.lower()
    if fmt == "wav":
        return _merge_wav_chunks(chunks, pause_ms=pause_ms)
    if fmt == "mp3":
        parts = [chunks[0]]
        for chunk in chunks[1:]:
            parts.append(_strip_mp3_tags(chunk))
        return b"".join(parts)

    raise ValueError(
        f"分段合并目前仅支持 mp3 和 wav 格式（当前为 {audio_format}），请切换格式后重试。"
    )


def _merge_wav_chunks(chunks: Sequence[bytes], pause_ms: int = 250) -> bytes:
    out_buf = io.BytesIO()
    params = None
    silence = b""

    with wave.open(out_buf, "wb") as out_wf:
        for idx, raw in enumerate(chunks):
            with wave.open(io.BytesIO(raw), "rb") as in_wf:
                cur_params = (
                    in_wf.getnchannels(),
                    in_wf.getsampwidth(),
                    in_wf.getframerate(),
                )
                if params is None:
                    params = cur_params
                    out_wf.setnchannels(cur_params[0])
                    out_wf.setsampwidth(cur_params[1])
                    out_wf.setframerate(cur_params[2])
                    if pause_ms > 0:
                        silence_frames = int(cur_params[2] * pause_ms / 1000.0)
                        silence = b"\x00" * (
                            silence_frames * cur_params[0] * cur_params[1]
                        )
                elif cur_params != params:
                    raise ValueError(
                        "分段 WAV 参数（声道/位深/采样率）不一致，无法直接合并。"
                    )

                if idx > 0 and silence:
                    out_wf.writeframes(silence)
                out_wf.writeframes(in_wf.readframes(in_wf.getnframes()))

    return out_buf.getvalue()


def format_mmss(seconds: float) -> str:
    """将秒数格式化为 MM:SS。"""
    sec = max(0, int(round(seconds)))
    m, s = divmod(sec, 60)
    return f"{m:02d}:{s:02d}"
