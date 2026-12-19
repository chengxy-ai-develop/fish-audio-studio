#!/usr/bin/env python3
"""
Fish Audio API 测试工具 v2.0 (GUI + 音频播放 + 零样本克隆 + 多角色剧本模式)
基于 Fish Audio REST API:
  - TTS 合成: POST https://api.fish.audio/v1/tts
  - 音色列表: GET  https://api.fish.audio/model

特点:
  - 纯 Python 3 标准库即可运行 (tkinter + urllib + 内置 MessagePack 编码器)，零强制依赖
  - 跨平台内置音频播放（支持时长解析、进度条拖动、暂停/继续、停止）:
      * 优先使用 pygame (若已安装，退出时显式 unload 释放文件句柄)
      * Windows 自动回退到单线程安全的 WinMM MCI 后端
      * macOS 自动回退到系统原生 afplay
      * Linux 自动回退到 ffplay / mpv / mpg123 / paplay / aplay
  - 支持单人模式、本地参考音频零样本克隆、原生多角色剧本与分段逐句合并导出分轨
  - 支持在线音色搜索（语言筛选、排序、分页、试听样例、本地收藏夹）
  - 支持本地配置持久化 (~/.fish_audio_tester.json) 与剧本工程导入导出
  - 支持情绪标签快捷插入、请求取消、实时耗时与字节进度、会话历史参数回填
"""

from __future__ import annotations

from fish_audio_app.api_client import FishAudioClient
from fish_audio_app.app import FishAudioTesterApp, GeneratedClip, main
from fish_audio_app.audio_player import AudioPlayer
from fish_audio_app.constants import (
    API_BASE_URL,
    AVAILABLE_TTS_MODELS,
    MODEL_LIST_ENDPOINT,
    MULTI_SPEAKER_UNSUPPORTED_MODELS,
    TTS_ENDPOINT,
)
from fish_audio_app.script_parser import (
    SPEAKER_LINE_RE,
    extract_roles_from_script,
    parse_dialogue_script,
    parse_script_segments,
)

__all__ = [
    "API_BASE_URL",
    "TTS_ENDPOINT",
    "MODEL_LIST_ENDPOINT",
    "AVAILABLE_TTS_MODELS",
    "MULTI_SPEAKER_UNSUPPORTED_MODELS",
    "SPEAKER_LINE_RE",
    "extract_roles_from_script",
    "parse_dialogue_script",
    "parse_script_segments",
    "GeneratedClip",
    "AudioPlayer",
    "FishAudioClient",
    "FishAudioTesterApp",
    "main",
]

if __name__ == "__main__":
    main()
