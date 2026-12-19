"""多角色剧本解析与校验工具。"""

from __future__ import annotations

import re
from typing import Optional

SPEAKER_LINE_RE = re.compile(r"^\s*([^:：\n]{1,30})\s*([：:])\s*(.+?)\s*$")
URL_SCHEME_RE = re.compile(r"^(?:https?|ftp|mailto|file)$", re.IGNORECASE)
PURE_DIGIT_RE = re.compile(r"^\d+$")
INVALID_ROLE_CHARS_RE = re.compile(r"[<>\"'\\/|{}\[\]]")


def _match_speaker_line(
    line: str,
    known_roles: Optional[set[str]] = None,
    has_active_role: bool = False,
) -> Optional[tuple[str, str]]:
    """
    尝试将单行文本解析为 (角色名, 台词)。

    边界防护：
    - 忽略 URL 前缀（如 http://...、https://...）
    - 忽略时间/纯数字前缀（如 12:30 开会）
    - 忽略包含非法符号或明显是正文的续行（若已有当前角色且前缀不在已知角色表中，
      且包含句末标点或超过 12 个字符的带空格短语，则按续行处理）
    - 以反斜杠 `\\` 开头的行强制视为台词续行（可用来转义包含冒号的正文）
    """
    if line.startswith("\\"):
        return None

    match = SPEAKER_LINE_RE.match(line)
    if not match:
        return None

    role = match.group(1).strip()
    colon = match.group(2)
    utterance = match.group(3).strip()

    if not role or not utterance:
        return None

    # 排除 URL（例如 https://example.com）
    if colon == ":" and utterance.startswith("//") and URL_SCHEME_RE.match(role):
        return None

    # 排除时间或纯数字（例如 12:30 开会）
    if PURE_DIGIT_RE.match(role):
        return None

    # 排除带非法路径/标签字符的前缀
    if INVALID_ROLE_CHARS_RE.search(role):
        return None

    # 如果处于已有角色的续行上下文，且该前缀不在已配置角色中，过滤明显像普通句子的前缀
    if has_active_role and known_roles and role not in known_roles:
        if any(ch in role for ch in "，。！？,.!?;；") or len(role.split()) > 3:
            return None

    return role, utterance


def extract_roles_from_script(script_text: str) -> list[str]:
    """从「角色名：台词」格式剧本中按出现顺序提取所有不重复角色名。"""
    roles: list[str] = []
    seen: set[str] = set()
    has_active = False
    for raw_line in script_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parsed = _match_speaker_line(line, has_active_role=has_active)
        if parsed:
            role, _ = parsed
            has_active = True
            if role not in seen:
                seen.add(role)
                roles.append(role)
    return roles


def parse_script_segments(
    script_text: str,
    known_roles: Optional[set[str]] = None,
) -> list[tuple[str, str]]:
    """
    将多角色剧本解析为有序的 (角色名, 台词) 列表，自动合并多行台词。
    """
    segments: list[tuple[str, str]] = []
    current_role: Optional[str] = None

    for line_no, raw_line in enumerate(script_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parsed = _match_speaker_line(
            line,
            known_roles=known_roles,
            has_active_role=current_role is not None,
        )
        if parsed:
            role, utterance = parsed
            current_role = role
            segments.append((role, utterance))
        else:
            if current_role is None:
                raise ValueError(
                    f"第 {line_no} 行缺少「角色名：」前缀，请按「角色名：台词」格式编写。"
                )
            continuation = line[1:].lstrip() if line.startswith("\\") else line
            prev_role, prev_text = segments[-1]
            segments[-1] = (prev_role, f"{prev_text} {continuation}")

    if not segments:
        raise ValueError("剧本文本为空，请输入至少一行「角色名：台词」。")

    return segments


def parse_dialogue_script(
    script_text: str, role_voice_map: dict[str, str]
) -> tuple[str, list[str], list[str]]:
    """
    将多角色剧本转换为 Fish Audio 原生多角色合成所需的 text 与 reference_id 数组。

    返回:
        (formatted_text, reference_ids, ordered_roles)
    """
    known_roles = set(role_voice_map.keys())
    segments = parse_script_segments(script_text, known_roles=known_roles)

    ordered_roles: list[str] = []
    role_to_index: dict[str, int] = {}
    for role, _ in segments:
        if role not in role_to_index:
            role_to_index[role] = len(ordered_roles)
            ordered_roles.append(role)

    missing_roles = [
        role for role in ordered_roles if not role_voice_map.get(role, "").strip()
    ]
    if missing_roles:
        raise ValueError(
            "以下角色尚未配置有效的音色 ID (reference_id)：\n"
            + "、".join(missing_roles)
            + "\n请在角色配置表中为这些角色填入音色 ID。"
        )

    reference_ids = [role_voice_map[role].strip() for role in ordered_roles]
    formatted_parts = [
        f"<|speaker:{role_to_index[role]}|>{utterance}" for role, utterance in segments
    ]
    formatted_text = "".join(formatted_parts)
    return formatted_text, reference_ids, ordered_roles
