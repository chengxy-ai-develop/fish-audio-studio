"""Fish Audio API 测试工具核心模块单元测试。"""

from __future__ import annotations

import io
import tempfile
import unittest
import wave
from pathlib import Path

from fish_audio_app.api_client import FishAudioClient
from fish_audio_app.audio_utils import (
    format_mmss,
    get_audio_duration,
    merge_audio_bytes,
)
from fish_audio_app.config_store import (
    export_script_project,
    import_script_project,
    load_config,
    save_config,
)
from fish_audio_app.msgpack_lite import packb
from fish_audio_app.script_parser import (
    extract_roles_from_script,
    parse_dialogue_script,
    parse_script_segments,
)


def _make_wav_bytes(duration_sec: float = 0.2, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    nframes = int(duration_sec * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * nframes)
    return buf.getvalue()


class TestScriptParser(unittest.TestCase):
    def test_extract_roles_and_ignore_comments_urls_timestamps(self) -> None:
        script = """
        # 注释行
        小明：你好！
        12:30 记得准时开会
        https://fish.audio/zh-CN/app/
        小红: 收到！
        \\注意：这是转义后的续行
        小明：太好了。
        """
        roles = extract_roles_from_script(script)
        self.assertEqual(roles, ["小明", "小红"])

    def test_parse_dialogue_script_continuation_and_tags(self) -> None:
        script = (
            "小明：第一句\n"
            "12:30 接着说\n"
            "https://example.com\n"
            "小红：第二句\n"
            "\\注意：不要迟到\n"
        )
        role_map = {"小明": "vid_a", "小红": "vid_b"}
        formatted, ref_ids, ordered = parse_dialogue_script(script, role_map)
        self.assertEqual(ordered, ["小明", "小红"])
        self.assertEqual(ref_ids, ["vid_a", "vid_b"])
        self.assertEqual(
            formatted,
            "<|speaker:0|>第一句 12:30 接着说 https://example.com"
            "<|speaker:1|>第二句 注意：不要迟到",
        )

    def test_parse_missing_role_prefix_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_script_segments("没有角色前缀的第一行")

    def test_parse_missing_voice_id_raises(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            parse_dialogue_script("小明：你好", {"小明": ""})
        self.assertIn("小明", str(ctx.exception))


class TestMsgpackLite(unittest.TestCase):
    def test_pack_basic_types_and_binary_references(self) -> None:
        payload = {
            "text": "hello",
            "normalize": True,
            "temperature": 0.7,
            "seed": 42,
            "references": [{"audio": b"\x01\x02\x03\x04", "text": "ref"}],
        }
        packed = packb(payload)
        self.assertIsInstance(packed, bytes)
        self.assertGreater(len(packed), 20)
        self.assertIn(b"\x01\x02\x03\x04", packed)
        self.assertIn(b"hello", packed)


class TestAudioUtils(unittest.TestCase):
    def test_wav_duration_and_merge(self) -> None:
        w1 = _make_wav_bytes(0.25, 16000)
        w2 = _make_wav_bytes(0.25, 16000)
        merged = merge_audio_bytes([w1, w2], "wav", pause_ms=100)

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "merged.wav"
            p.write_bytes(merged)
            dur = get_audio_duration(str(p))
            self.assertAlmostEqual(dur, 0.60, places=2)

    def test_mp3_merge_strips_id3_header(self) -> None:
        fake_frame = b"\xff\xfb\x90\x00" + b"\x00" * 40
        id3_chunk = b"ID3\x03\x00\x00\x00\x00\x00\x04ABCD" + fake_frame
        merged = merge_audio_bytes([id3_chunk, id3_chunk], "mp3")
        self.assertTrue(merged.startswith(b"ID3"))
        self.assertEqual(merged.count(b"ID3"), 1)
        self.assertEqual(merged.count(fake_frame), 2)

    def test_format_mmss(self) -> None:
        self.assertEqual(format_mmss(0), "00:00")
        self.assertEqual(format_mmss(65.4), "01:05")


class TestConfigStore(unittest.TestCase):
    def test_config_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "cfg.json"
            data = {"model": "s3-pro", "speed": 1.25, "favorite_voices": {"A": "id1"}}
            save_config(data, cfg_path)
            loaded = load_config(cfg_path)
            self.assertEqual(loaded, data)

    def test_script_project_json_and_txt_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            jpath = Path(td) / "proj.json"
            roles = {"小明": ("v1", "男声"), "小红": ("v2", "女声")}
            script = "小明：你好\n小红：再见"
            export_script_project(jpath, script, roles)
            out_script, out_roles = import_script_project(jpath)
            self.assertEqual(out_script, script)
            self.assertEqual(out_roles, roles)

            tpath = Path(td) / "proj.txt"
            export_script_project(tpath, script, roles)
            t_script, t_roles = import_script_project(tpath)
            self.assertEqual(t_script, script)
            self.assertEqual(t_roles, {})


class TestApiClientFormatting(unittest.TestCase):
    def test_format_http_error(self) -> None:
        msg = FishAudioClient._format_http_error(402, '{"message": "insufficient balance"}')
        self.assertIn("HTTP 402", msg)
        self.assertIn("余额不足", msg)
        self.assertIn("insufficient balance", msg)


if __name__ == "__main__":
    unittest.main()
