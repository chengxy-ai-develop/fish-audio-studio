"""Fish Audio API 测试工具核心包。"""

from .api_client import FishAudioClient
from .audio_player import AudioPlayer
from .constants import (
    API_BASE_URL,
    AVAILABLE_TTS_MODELS,
    EMOTION_TAGS,
    MODEL_LIST_ENDPOINT,
    MULTI_SPEAKER_UNSUPPORTED_MODELS,
    TTS_ENDPOINT,
)
from .script_parser import (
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
    "EMOTION_TAGS",
    "FishAudioClient",
    "AudioPlayer",
    "extract_roles_from_script",
    "parse_dialogue_script",
    "parse_script_segments",
]
