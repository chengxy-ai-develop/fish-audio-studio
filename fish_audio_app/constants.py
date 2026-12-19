"""Fish Audio API 测试工具常量定义。"""

from __future__ import annotations

API_BASE_URL = "https://api.fish.audio"
TTS_ENDPOINT = f"{API_BASE_URL}/v1/tts"
MODEL_LIST_ENDPOINT = f"{API_BASE_URL}/model"

APP_VERSION = "2.0"
USER_AGENT = f"FishAudioTesterGUI/{APP_VERSION}"

AVAILABLE_TTS_MODELS = [
    "s3-pro-free",
    "s3-pro",
    "s2.1-pro-free",
    "s2.1-pro",
    "s2-pro",
    "drama-3",
    "s1",
]

# 官方文档说明 s1 不支持多角色对话合成
MULTI_SPEAKER_UNSUPPORTED_MODELS = {"s1"}

AUDIO_FORMATS = ["mp3", "wav", "opus"]
MP3_BITRATES = ["64", "128", "192"]
SAMPLE_RATES = ["默认", "8000", "16000", "24000", "32000", "44100"]
LATENCY_MODES = ["balanced", "normal", "low"]

VOICE_LANGUAGES = ["全部", "zh", "en", "ja", "ko", "fr", "de", "es"]
VOICE_SORT_OPTIONS = [
    ("综合评分 (score)", "score"),
    ("使用热度 (task_count)", "task_count"),
    ("创建时间 (created_at)", "created_at"),
]

# 常用情绪与副语言标签（Fish Audio 语音控制标签）
EMOTION_TAGS = [
    ("开心", "(happy)"),
    ("悲伤", "(sad)"),
    ("生气", "(angry)"),
    ("激动", "(excited)"),
    ("惊讶", "(surprised)"),
    ("平静", "(calm)"),
    ("耳语", "(whispering)"),
    ("轻笑", "(laughing)"),
    ("叹气", "(sigh)"),
]

DEFAULT_PARAMS = {
    "model": "s3-pro-free",
    "format": "mp3",
    "mp3_bitrate": "128",
    "sample_rate": "默认",
    "latency": "balanced",
    "normalize": True,
    "autoplay": True,
    "speed": 1.0,
    "volume": 0.0,
    "temperature": 0.7,
    "top_p": 0.7,
    "chunk_length": 200,
    "seed": "",
}
