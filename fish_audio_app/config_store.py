"""本地配置持久化与剧本/角色配置导入导出。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path.home() / ".fish_audio_tester.json"


def load_config(config_path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """加载用户本地配置文件，不存在或损坏时返回空字典。"""
    if not config_path.exists():
        return {}
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_config(data: dict[str, Any], config_path: Path = DEFAULT_CONFIG_PATH) -> None:
    """将用户配置持久化到本地 JSON 文件。"""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = config_path.with_suffix(".tmp")
    tmp_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp_path, config_path)
    # POSIX 环境下收紧权限保护 API Key
    if os.name != "nt":
        try:
            os.chmod(config_path, 0o600)
        except Exception:
            pass


def export_script_project(
    file_path: str | Path,
    script_text: str,
    role_voices: dict[str, tuple[str, str]],
) -> None:
    """导出剧本与角色音色映射（.json 保存完整工程，.txt 仅保存纯剧本文本）。"""
    path = Path(file_path)
    if path.suffix.lower() == ".txt":
        path.write_text(script_text, encoding="utf-8")
        return

    payload = {
        "version": 1,
        "roles": {
            role: {"voice_id": vid, "note": note}
            for role, (vid, note) in role_voices.items()
        },
        "script": script_text,
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def import_script_project(
    file_path: str | Path,
) -> tuple[str, dict[str, tuple[str, str]]]:
    """导入剧本工程（支持 .json 或纯 .txt 剧本）。"""
    path = Path(file_path)
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("JSON 文件格式不正确，顶层应为对象。")
        script_text = str(data.get("script", ""))
        roles_raw = data.get("roles") or {}
        roles: dict[str, tuple[str, str]] = {}
        if isinstance(roles_raw, dict):
            for role, info in roles_raw.items():
                if isinstance(info, dict):
                    roles[str(role)] = (
                        str(info.get("voice_id", "")),
                        str(info.get("note", "")),
                    )
                elif isinstance(info, (list, tuple)) and len(info) >= 2:
                    roles[str(role)] = (str(info[0]), str(info[1]))
                elif isinstance(info, str):
                    roles[str(role)] = (info, "已导入")
        return script_text, roles

    return raw, {}
