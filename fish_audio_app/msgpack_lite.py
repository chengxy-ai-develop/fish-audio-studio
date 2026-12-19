"""极简纯 Python MessagePack 编码器（零第三方依赖）。

用于 Fish Audio /v1/tts 需要携带二进制 references 参考音频时的
`application/msgpack` 请求体编码。
"""

from __future__ import annotations

import struct
from typing import Any


def packb(obj: Any) -> bytes:
    """将 Python 基础数据结构编码为 MessagePack 字节流。"""
    buf = bytearray()
    _pack(obj, buf)
    return bytes(buf)


def _pack(obj: Any, buf: bytearray) -> None:
    if obj is None:
        buf.append(0xC0)
    elif isinstance(obj, bool):
        buf.append(0xC3 if obj else 0xC2)
    elif isinstance(obj, int):
        _pack_int(obj, buf)
    elif isinstance(obj, float):
        buf.append(0xCB)
        buf.extend(struct.pack(">d", obj))
    elif isinstance(obj, str):
        raw = obj.encode("utf-8")
        n = len(raw)
        if n <= 31:
            buf.append(0xA0 | n)
        elif n <= 0xFF:
            buf.extend(struct.pack(">BB", 0xD9, n))
        elif n <= 0xFFFF:
            buf.extend(struct.pack(">BH", 0xDA, n))
        elif n <= 0xFFFFFFFF:
            buf.extend(struct.pack(">BI", 0xDB, n))
        else:
            raise ValueError("字符串过长，无法编码为 MessagePack。")
        buf.extend(raw)
    elif isinstance(obj, (bytes, bytearray, memoryview)):
        raw = bytes(obj)
        n = len(raw)
        if n <= 0xFF:
            buf.extend(struct.pack(">BB", 0xC4, n))
        elif n <= 0xFFFF:
            buf.extend(struct.pack(">BH", 0xC5, n))
        elif n <= 0xFFFFFFFF:
            buf.extend(struct.pack(">BI", 0xC6, n))
        else:
            raise ValueError("二进制数据过长，无法编码为 MessagePack。")
        buf.extend(raw)
    elif isinstance(obj, (list, tuple)):
        n = len(obj)
        if n <= 15:
            buf.append(0x90 | n)
        elif n <= 0xFFFF:
            buf.extend(struct.pack(">BH", 0xDC, n))
        elif n <= 0xFFFFFFFF:
            buf.extend(struct.pack(">BI", 0xDD, n))
        else:
            raise ValueError("数组过长，无法编码为 MessagePack。")
        for item in obj:
            _pack(item, buf)
    elif isinstance(obj, dict):
        n = len(obj)
        if n <= 15:
            buf.append(0x80 | n)
        elif n <= 0xFFFF:
            buf.extend(struct.pack(">BH", 0xDE, n))
        elif n <= 0xFFFFFFFF:
            buf.extend(struct.pack(">BI", 0xDF, n))
        else:
            raise ValueError("字典键数量过多，无法编码为 MessagePack。")
        for k, v in obj.items():
            _pack(k, buf)
            _pack(v, buf)
    else:
        raise TypeError(f"不支持的 MessagePack 编码类型: {type(obj).__name__}")


def _pack_int(val: int, buf: bytearray) -> None:
    if 0 <= val <= 0x7F:
        buf.append(val)
    elif -32 <= val < 0:
        buf.append(val & 0xFF)
    elif 0 <= val <= 0xFF:
        buf.extend(struct.pack(">BB", 0xCC, val))
    elif 0 <= val <= 0xFFFF:
        buf.extend(struct.pack(">BH", 0xCD, val))
    elif 0 <= val <= 0xFFFFFFFF:
        buf.extend(struct.pack(">BI", 0xCE, val))
    elif 0 <= val <= 0xFFFFFFFFFFFFFFFF:
        buf.extend(struct.pack(">BQ", 0xCF, val))
    elif -128 <= val < 0:
        buf.extend(struct.pack(">Bb", 0xD0, val))
    elif -32768 <= val < 0:
        buf.extend(struct.pack(">Bh", 0xD1, val))
    elif -2147483648 <= val < 0:
        buf.extend(struct.pack(">Bi", 0xD2, val))
    elif -9223372036854775808 <= val < 0:
        buf.extend(struct.pack(">Bq", 0xD3, val))
    else:
        raise ValueError(f"整数超出 64 位范围: {val}")
