"""Fish Audio API 图形化测试程序主窗口（单人 TTS、零样本克隆 & 多角色剧本）。"""

from __future__ import annotations

import copy
import ctypes
import os
import platform
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Any, Callable, Optional

from .api_client import FishAudioClient
from .audio_player import AudioPlayer
from .audio_utils import format_mmss, get_audio_duration, merge_audio_bytes
from .config_store import (
    export_script_project,
    import_script_project,
    load_config,
    save_config,
)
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


def _enable_windows_dpi_awareness() -> None:
    """开启 Windows 高分屏 DPI 感知，避免 Tkinter 界面在高分屏上模糊。"""
    if platform.system() != "Windows":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]
        except Exception:
            pass


def _get_platform_fonts() -> tuple[tuple[str, int], tuple[str, int]]:
    """根据操作系统返回合适的正文字体与等宽日志字体。"""
    sys_name = platform.system()
    if sys_name == "Windows":
        return ("Microsoft YaHei UI", 10), ("Consolas", 9)
    if sys_name == "Darwin":
        return ("PingFang SC", 12), ("Menlo", 11)
    return ("Sans", 10), ("Monospace", 9)


@dataclass
class GeneratedClip:
    """单次生成记录（含完整参数快照，支持历史回填对比）。"""

    timestamp: str
    model: str
    voice_label: str
    audio_format: str
    text_preview: str
    file_path: str
    size_bytes: int
    elapsed_sec: float
    duration_sec: float = 0.0
    is_script: bool = False
    raw_text: str = ""
    payload_snapshot: dict[str, Any] = field(default_factory=dict)
    role_voices_snapshot: dict[str, tuple[str, str]] = field(default_factory=dict)
    segment_files: list[tuple[str, str]] = field(default_factory=list)
    saved: bool = False


class FishAudioTesterApp(tk.Tk):
    """Fish Audio API 图形化测试程序主窗口。"""

    VOICE_PAGE_SIZE = 20

    def __init__(self) -> None:
        super().__init__()
        self.title("Fish Audio API 测试工具 v2.0 (单人 TTS & 多角色剧本)")
        self.geometry("1160x880")
        self.minsize(980, 760)

        self._text_font, self._mono_font = _get_platform_fonts()
        self._closing = False

        self.client = FishAudioClient()
        self.temp_dir = Path(tempfile.mkdtemp(prefix="fish_audio_tester_"))
        self._clip_seq = 0
        self.history: list[GeneratedClip] = []
        self.current_clip: Optional[GeneratedClip] = None

        self.voice_map: dict[str, str] = {}  # display_label -> model_id
        self.voice_items_by_label: dict[str, dict[str, Any]] = {}
        self.favorite_voices: dict[str, str] = {}  # label -> model_id
        self.voice_page = 1
        self.voice_total = 0

        self.role_voices: dict[str, tuple[str, str]] = {}  # role -> (voice_id, note)
        self._is_generating = False
        self._active_request_id = 0
        self._gen_start_ts = 0.0
        self._gen_bytes_received = 0
        self._gen_stage_text = "正在调用 Fish Audio API..."

        self._seeking = False
        self._slider_max_sec = 0.0
        self._slider_labels: dict[str, tuple[ttk.Label, str]] = {}

        self.player = AudioPlayer(
            on_state_change=self._on_player_state_change,
            on_progress=self._on_player_progress,
        )

        self._config_data = load_config()
        self._init_vars()
        self._build_ui()
        self._apply_loaded_config()
        self._bind_shortcuts()
        self._on_format_changed()

        self._log(
            f"就绪。音频播放后端: {self.player.backend_name} | "
            f"API 地址: {TTS_ENDPOINT}"
        )
        if not self.api_key_var.get():
            self._log(
                "提示: 请在上方填入 Fish Audio API Key（可在 https://fish.audio/zh-CN/app/ 获取），"
                "或预先设置环境变量 FISH_API_KEY。"
            )

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------
    # 安全 UI 调度
    # ------------------------------------------------------------------
    def _safe_after(self, delay_ms: int, callback: Callable[[], Any]) -> None:
        if self._closing:
            return
        try:
            self.after(delay_ms, callback)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # 变量初始化
    # ------------------------------------------------------------------
    def _init_vars(self) -> None:
        self.api_key_var = tk.StringVar(value=os.environ.get("FISH_API_KEY", ""))
        self.show_key_var = tk.BooleanVar(value=False)
        self.remember_key_var = tk.BooleanVar(value=True)
        self.model_var = tk.StringVar(value=DEFAULT_PARAMS["model"])
        self.reference_id_var = tk.StringVar(value="")

        self.voice_search_var = tk.StringVar(value="")
        self.voice_lang_var = tk.StringVar(value="全部")
        self.voice_sort_var = tk.StringVar(value=VOICE_SORT_OPTIONS[0][0])
        self.only_self_voice_var = tk.BooleanVar(value=False)
        self.voice_combo_var = tk.StringVar(value="")
        self.voice_page_var = tk.StringVar(value="1/1")
        self.fav_combo_var = tk.StringVar(value="")

        # 单人零样本参考音频
        self.ref_audio_path_var = tk.StringVar(value="")
        self.ref_audio_text_var = tk.StringVar(value="")

        # 多角色编辑栏变量
        self.role_name_var = tk.StringVar(value="")
        self.role_voice_id_var = tk.StringVar(value="")
        self.role_note_var = tk.StringVar(value="")
        self.script_synth_mode_var = tk.StringVar(value="native")  # native | segmented

        # 合成参数
        self.format_var = tk.StringVar(value=DEFAULT_PARAMS["format"])
        self.bitrate_var = tk.StringVar(value=DEFAULT_PARAMS["mp3_bitrate"])
        self.sample_rate_var = tk.StringVar(value=DEFAULT_PARAMS["sample_rate"])
        self.latency_var = tk.StringVar(value=DEFAULT_PARAMS["latency"])
        self.normalize_var = tk.BooleanVar(value=DEFAULT_PARAMS["normalize"])
        self.autoplay_var = tk.BooleanVar(value=DEFAULT_PARAMS["autoplay"])
        self.seed_var = tk.StringVar(value=DEFAULT_PARAMS["seed"])

        self.speed_var = tk.DoubleVar(value=DEFAULT_PARAMS["speed"])
        self.volume_var = tk.DoubleVar(value=DEFAULT_PARAMS["volume"])
        self.temp_var = tk.DoubleVar(value=DEFAULT_PARAMS["temperature"])
        self.top_p_var = tk.DoubleVar(value=DEFAULT_PARAMS["top_p"])
        self.chunk_len_var = tk.DoubleVar(value=DEFAULT_PARAMS["chunk_length"])

        # 状态与播放进度
        self.single_char_count_var = tk.StringVar(value="字数: 0")
        self.script_char_count_var = tk.StringVar(value="字数: 0")
        self.status_var = tk.StringVar(value="状态: 就绪")
        self.playback_info_var = tk.StringVar(value="尚未生成音频")
        self.pos_time_var = tk.StringVar(value="00:00")
        self.dur_time_var = tk.StringVar(value="00:00")
        self.seek_var = tk.DoubleVar(value=0.0)

    # ------------------------------------------------------------------
    # 界面构建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        main = ttk.Frame(self, padding=10)
        main.pack(fill=tk.BOTH, expand=True)

        # 1. API 与音色配置区
        self._build_api_and_voice_section(main)

        # 2. 中部左右分栏: 左侧模式标签页+参数，右侧会话历史
        middle = ttk.PanedWindow(main, orient=tk.HORIZONTAL)
        middle.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        left_pane = ttk.Frame(middle)
        right_pane = ttk.LabelFrame(
            middle, text="会话生成历史 (双击播放 / 右键操作)", padding=8
        )
        middle.add(left_pane, weight=3)
        middle.add(right_pane, weight=1)

        self.mode_notebook = ttk.Notebook(left_pane)
        self.mode_notebook.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        single_tab = ttk.Frame(self.mode_notebook, padding=8)
        self.mode_notebook.add(single_tab, text=" 单人合成模式 ")
        self._build_single_tab(single_tab)

        script_tab = ttk.Frame(self.mode_notebook, padding=8)
        self.mode_notebook.add(script_tab, text=" 多角色剧本模式 ")
        self._build_script_tab(script_tab)

        self._build_params_section(left_pane)
        self._build_history_section(right_pane)

        # 3. 操作与播放控制栏
        self._build_controls_section(main)

        # 4. 调试日志区
        self._build_log_section(main)

    def _build_api_and_voice_section(self, parent: ttk.Frame) -> None:
        cfg_frame = ttk.LabelFrame(parent, text="1. API 认证与音色库检索", padding=8)
        cfg_frame.pack(fill=tk.X, pady=(0, 8))

        # 第 1 行: API Key + TTS 模型
        row1 = ttk.Frame(cfg_frame)
        row1.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(row1, text="API Key:").pack(side=tk.LEFT)
        self.key_entry = ttk.Entry(
            row1, textvariable=self.api_key_var, show="*", width=40
        )
        self.key_entry.pack(side=tk.LEFT, padx=(6, 6), fill=tk.X, expand=True)

        ttk.Checkbutton(
            row1,
            text="显示",
            variable=self.show_key_var,
            command=self._toggle_key_visibility,
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Checkbutton(
            row1,
            text="记住 Key",
            variable=self.remember_key_var,
        ).pack(side=tk.LEFT, padx=(0, 14))

        ttk.Label(row1, text="TTS 模型:").pack(side=tk.LEFT)
        ttk.Combobox(
            row1,
            textvariable=self.model_var,
            values=AVAILABLE_TTS_MODELS,
            state="readonly",
            width=15,
        ).pack(side=tk.LEFT, padx=(6, 0))

        # 第 2 行: 单人 Reference ID + 音色搜索/筛选
        row2 = ttk.Frame(cfg_frame)
        row2.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(row2, text="单人音色 ID:").pack(side=tk.LEFT)
        ttk.Entry(row2, textvariable=self.reference_id_var, width=28).pack(
            side=tk.LEFT, padx=(4, 10)
        )

        ttk.Label(row2, text="搜索:").pack(side=tk.LEFT)
        self.voice_search_entry = ttk.Entry(
            row2, textvariable=self.voice_search_var, width=15
        )
        self.voice_search_entry.pack(side=tk.LEFT, padx=(4, 6))
        self.voice_search_entry.bind(
            "<Return>", lambda _e: self._fetch_voices_async(page=1)
        )

        ttk.Label(row2, text="语言:").pack(side=tk.LEFT)
        ttk.Combobox(
            row2,
            textvariable=self.voice_lang_var,
            values=VOICE_LANGUAGES,
            state="readonly",
            width=6,
        ).pack(side=tk.LEFT, padx=(4, 6))

        ttk.Label(row2, text="排序:").pack(side=tk.LEFT)
        ttk.Combobox(
            row2,
            textvariable=self.voice_sort_var,
            values=[item[0] for item in VOICE_SORT_OPTIONS],
            state="readonly",
            width=16,
        ).pack(side=tk.LEFT, padx=(4, 6))

        ttk.Checkbutton(
            row2, text="仅我的", variable=self.only_self_voice_var
        ).pack(side=tk.LEFT, padx=(0, 6))

        self.fetch_voice_btn = ttk.Button(
            row2,
            text="获取音色列表",
            command=lambda: self._fetch_voices_async(page=1),
        )
        self.fetch_voice_btn.pack(side=tk.LEFT)

        # 第 3 行: 在线音色下拉 + 分页 + 试听 + 收藏
        row3 = ttk.Frame(cfg_frame)
        row3.pack(fill=tk.X)

        ttk.Label(row3, text="在线音色:").pack(side=tk.LEFT)
        self.voice_combo = ttk.Combobox(
            row3, textvariable=self.voice_combo_var, state="readonly"
        )
        self.voice_combo.pack(side=tk.LEFT, padx=(6, 4), fill=tk.X, expand=True)
        self.voice_combo.bind("<<ComboboxSelected>>", self._on_voice_selected)

        self.prev_page_btn = ttk.Button(
            row3,
            text="◀",
            width=3,
            command=lambda: self._fetch_voices_async(page=self.voice_page - 1),
            state=tk.DISABLED,
        )
        self.prev_page_btn.pack(side=tk.LEFT)
        ttk.Label(row3, textvariable=self.voice_page_var, width=6, anchor=tk.CENTER).pack(
            side=tk.LEFT
        )
        self.next_page_btn = ttk.Button(
            row3,
            text="▶",
            width=3,
            command=lambda: self._fetch_voices_async(page=self.voice_page + 1),
            state=tk.DISABLED,
        )
        self.next_page_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.preview_voice_btn = ttk.Button(
            row3, text="试听", width=6, command=self._preview_selected_voice_async
        )
        self.preview_voice_btn.pack(side=tk.LEFT, padx=(0, 4))

        ttk.Button(
            row3, text="★ 收藏", width=7, command=self._add_current_voice_to_favorites
        ).pack(side=tk.LEFT, padx=(0, 6))

        ttk.Label(row3, text="收藏夹:").pack(side=tk.LEFT)
        self.fav_combo = ttk.Combobox(
            row3, textvariable=self.fav_combo_var, state="readonly", width=18
        )
        self.fav_combo.pack(side=tk.LEFT, padx=(4, 4))
        self.fav_combo.bind("<<ComboboxSelected>>", self._on_favorite_selected)

        ttk.Button(
            row3, text="删收藏", width=6, command=self._remove_selected_favorite
        ).pack(side=tk.LEFT, padx=(0, 6))

        ttk.Button(
            row3,
            text="清空音色",
            command=lambda: (
                self.reference_id_var.set(""),
                self.voice_combo_var.set(""),
            ),
        ).pack(side=tk.LEFT)

    def _build_emotion_toolbar(
        self,
        parent: ttk.Frame,
        target_widget_getter: Callable[[], scrolledtext.ScrolledText],
        char_count_var: tk.StringVar,
    ) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(bar, text="情绪标签:").pack(side=tk.LEFT, padx=(0, 4))
        for zh_name, tag in EMOTION_TAGS:
            ttk.Button(
                bar,
                text=zh_name,
                width=5,
                command=lambda t=tag, g=target_widget_getter: self._insert_tag(g(), t),
            ).pack(side=tk.LEFT, padx=(0, 2))
        ttk.Label(bar, textvariable=char_count_var).pack(side=tk.RIGHT)

    def _build_single_tab(self, parent: ttk.Frame) -> None:
        self._build_emotion_toolbar(
            parent, lambda: self.text_box, self.single_char_count_var
        )

        self.text_box = scrolledtext.ScrolledText(
            parent, height=9, wrap=tk.WORD, font=self._text_font
        )
        self.text_box.pack(fill=tk.BOTH, expand=True)
        self.text_box.insert(
            "1.0",
            "你好！欢迎使用 Fish Audio API 语音合成测试程序。"
            "Hello! Welcome to the Fish Audio Text-to-Speech tester.",
        )
        self.text_box.bind("<KeyRelease>", lambda _e: self._update_char_counts())
        self.text_box.bind("<Control-Return>", self._on_ctrl_enter)

        # 零样本本地参考音频配置行（可选）
        ref_frame = ttk.LabelFrame(
            parent, text="本地参考音频 / 零样本克隆（可选，留空则使用上方音色 ID）", padding=6
        )
        ref_frame.pack(fill=tk.X, pady=(6, 0))

        r1 = ttk.Frame(ref_frame)
        r1.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(r1, text="参考音频:").pack(side=tk.LEFT)
        ttk.Entry(r1, textvariable=self.ref_audio_path_var).pack(
            side=tk.LEFT, padx=(4, 6), fill=tk.X, expand=True
        )
        ttk.Button(r1, text="浏览...", width=8, command=self._browse_ref_audio).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(
            r1,
            text="清空",
            width=6,
            command=lambda: (
                self.ref_audio_path_var.set(""),
                self.ref_audio_text_var.set(""),
            ),
        ).pack(side=tk.LEFT)

        r2 = ttk.Frame(ref_frame)
        r2.pack(fill=tk.X)
        ttk.Label(r2, text="参考文本:").pack(side=tk.LEFT)
        ttk.Entry(r2, textvariable=self.ref_audio_text_var).pack(
            side=tk.LEFT, padx=(4, 0), fill=tk.X, expand=True
        )

    def _build_script_tab(self, parent: ttk.Frame) -> None:
        # 上半部分: 角色音色映射配置
        role_frame = ttk.LabelFrame(
            parent,
            text="角色与音色 ID 映射 (原生多角色需 s3-pro / s3-pro-free / s2 / drama-3)",
            padding=6,
        )
        role_frame.pack(fill=tk.X, pady=(0, 6))

        edit_row = ttk.Frame(role_frame)
        edit_row.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(edit_row, text="角色:").pack(side=tk.LEFT)
        ttk.Entry(edit_row, textvariable=self.role_name_var, width=10).pack(
            side=tk.LEFT, padx=(4, 6)
        )

        ttk.Label(edit_row, text="音色 ID:").pack(side=tk.LEFT)
        ttk.Entry(edit_row, textvariable=self.role_voice_id_var, width=22).pack(
            side=tk.LEFT, padx=(4, 6), fill=tk.X, expand=True
        )

        ttk.Label(edit_row, text="备注:").pack(side=tk.LEFT)
        ttk.Entry(edit_row, textvariable=self.role_note_var, width=14).pack(
            side=tk.LEFT, padx=(4, 6)
        )

        ttk.Button(
            edit_row, text="填入上方音色", command=self._fill_role_voice_from_top
        ).pack(side=tk.LEFT, padx=(0, 4))

        ttk.Button(edit_row, text="添加 / 更新", command=self._upsert_role).pack(
            side=tk.LEFT, padx=(0, 4)
        )

        ttk.Button(edit_row, text="删除选中", command=self._delete_selected_role).pack(
            side=tk.LEFT
        )

        tree_container = ttk.Frame(role_frame)
        tree_container.pack(fill=tk.X)

        self.role_tree = ttk.Treeview(
            tree_container,
            columns=("role", "voice_id", "note"),
            show="headings",
            height=4,
        )
        self.role_tree.heading("role", text="角色名")
        self.role_tree.heading("voice_id", text="音色 ID (reference_id)")
        self.role_tree.heading("note", text="音色备注")
        self.role_tree.column("role", width=100, stretch=False)
        self.role_tree.column("voice_id", width=240, stretch=True)
        self.role_tree.column("note", width=160, stretch=True)
        self.role_tree.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.role_tree.bind("<<TreeviewSelect>>", self._on_role_tree_select)

        tree_scroll = ttk.Scrollbar(
            tree_container, orient=tk.VERTICAL, command=self.role_tree.yview
        )
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.role_tree.configure(yscrollcommand=tree_scroll.set)

        # 下半部分: 剧本文本编辑区
        script_hdr = ttk.Frame(parent)
        script_hdr.pack(fill=tk.X, pady=(2, 4))
        ttk.Label(
            script_hdr,
            text="剧本（「角色名：台词」，# 注释，\\ 开头强制续行）:",
        ).pack(side=tk.LEFT)

        ttk.Button(
            script_hdr, text="预览 API 标签", command=self._preview_script_payload
        ).pack(side=tk.RIGHT)
        ttk.Button(
            script_hdr, text="提取角色", command=self._extract_roles_into_table
        ).pack(side=tk.RIGHT, padx=(0, 4))
        ttk.Button(
            script_hdr, text="导出剧本", command=self._export_script_file
        ).pack(side=tk.RIGHT, padx=(0, 4))
        ttk.Button(
            script_hdr, text="导入剧本", command=self._import_script_file
        ).pack(side=tk.RIGHT, padx=(0, 4))

        self._build_emotion_toolbar(
            parent, lambda: self.script_box, self.script_char_count_var
        )

        self.script_box = scrolledtext.ScrolledText(
            parent, height=7, wrap=tk.WORD, font=self._text_font
        )
        self.script_box.pack(fill=tk.BOTH, expand=True)
        self.script_box.insert(
            "1.0",
            "# 示例剧本（请先在上方为每个角色填入音色 ID）\n"
            "小明：早安！你昨天说的那个新点子，我觉得特别有意思。\n"
            "小红：真的吗？那我们今天下午就一起把原型做出来吧！\n"
            "小明：没问题，我来负责接口和播放，你来写测试剧本。",
        )
        self.script_box.bind("<KeyRelease>", lambda _e: self._update_char_counts())
        self.script_box.bind("<Control-Return>", self._on_ctrl_enter)

        # 剧本合成模式选择（原生 vs 逐句分段）
        mode_row = ttk.Frame(parent)
        mode_row.pack(fill=tk.X, pady=(4, 0))
        ttk.Label(mode_row, text="剧本合成方式:").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Radiobutton(
            mode_row,
            text="原生多角色 (单次请求)",
            variable=self.script_synth_mode_var,
            value="native",
        ).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Radiobutton(
            mode_row,
            text="分段逐句合成并合并 (适合长剧本/支持导出分轨)",
            variable=self.script_synth_mode_var,
            value="segmented",
        ).pack(side=tk.LEFT)

        self.export_segments_btn = ttk.Button(
            mode_row,
            text="导出分轨...",
            command=self._export_current_segments,
            state=tk.DISABLED,
        )
        self.export_segments_btn.pack(side=tk.RIGHT)

    def _build_params_section(self, parent: ttk.Frame) -> None:
        param_frame = ttk.LabelFrame(parent, text="3. 合成参数", padding=8)
        param_frame.pack(fill=tk.X)

        p_row1 = ttk.Frame(param_frame)
        p_row1.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(p_row1, text="格式:").pack(side=tk.LEFT)
        self.format_combo = ttk.Combobox(
            p_row1,
            textvariable=self.format_var,
            values=AUDIO_FORMATS,
            state="readonly",
            width=6,
        )
        self.format_combo.pack(side=tk.LEFT, padx=(4, 10))
        self.format_combo.bind("<<ComboboxSelected>>", self._on_format_changed)

        ttk.Label(p_row1, text="MP3 码率:").pack(side=tk.LEFT)
        self.bitrate_combo = ttk.Combobox(
            p_row1,
            textvariable=self.bitrate_var,
            values=MP3_BITRATES,
            state="readonly",
            width=5,
        )
        self.bitrate_combo.pack(side=tk.LEFT, padx=(4, 10))

        ttk.Label(p_row1, text="采样率:").pack(side=tk.LEFT)
        ttk.Combobox(
            p_row1,
            textvariable=self.sample_rate_var,
            values=SAMPLE_RATES,
            state="readonly",
            width=7,
        ).pack(side=tk.LEFT, padx=(4, 10))

        ttk.Label(p_row1, text="延迟:").pack(side=tk.LEFT)
        ttk.Combobox(
            p_row1,
            textvariable=self.latency_var,
            values=LATENCY_MODES,
            state="readonly",
            width=9,
        ).pack(side=tk.LEFT, padx=(4, 10))

        ttk.Label(p_row1, text="Seed:").pack(side=tk.LEFT)
        ttk.Entry(p_row1, textvariable=self.seed_var, width=8).pack(
            side=tk.LEFT, padx=(4, 10)
        )

        ttk.Checkbutton(
            p_row1, text="规范化", variable=self.normalize_var
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Button(
            p_row1, text="重置默认", width=8, command=self._reset_params
        ).pack(side=tk.RIGHT)

        p_row2 = ttk.Frame(param_frame)
        p_row2.pack(fill=tk.X)

        self._add_slider(p_row2, "speed", "语速", self.speed_var, 0.5, 2.0, "{:.2f}x")
        self._add_slider(
            p_row2, "volume", "音量", self.volume_var, -20.0, 20.0, "{:+.0f}dB"
        )
        self._add_slider(p_row2, "temp", "Temp", self.temp_var, 0.0, 1.0, "{:.2f}")
        self._add_slider(p_row2, "top_p", "Top-P", self.top_p_var, 0.0, 1.0, "{:.2f}")
        self._add_slider(
            p_row2, "chunk", "分段", self.chunk_len_var, 100.0, 300.0, "{:.0f}"
        )

    def _build_history_section(self, parent: ttk.LabelFrame) -> None:
        list_wrap = ttk.Frame(parent)
        list_wrap.pack(fill=tk.BOTH, expand=True)

        self.history_listbox = tk.Listbox(list_wrap, activestyle="dotbox")
        self.history_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        hist_scroll = ttk.Scrollbar(
            list_wrap, orient=tk.VERTICAL, command=self.history_listbox.yview
        )
        hist_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.history_listbox.configure(yscrollcommand=hist_scroll.set)

        self.history_listbox.bind("<<ListboxSelect>>", self._on_history_select)
        self.history_listbox.bind("<Double-Button-1>", lambda _e: self._play_current())
        self.history_listbox.bind("<Button-3>", self._show_history_context_menu)

        # 右键菜单
        self.history_menu = tk.Menu(self, tearoff=0)
        self.history_menu.add_command(label="播放选中", command=self._play_current)
        self.history_menu.add_command(
            label="回填参数与文本到界面", command=self._restore_from_selected_history
        )
        self.history_menu.add_command(label="另存为...", command=self._save_current)
        self.history_menu.add_command(
            label="打开所在文件夹", command=self._open_current_folder
        )
        self.history_menu.add_separator()
        self.history_menu.add_command(
            label="删除该条记录", command=self._delete_selected_history
        )

        h_btns = ttk.Frame(parent)
        h_btns.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(
            h_btns, text="回填参数", command=self._restore_from_selected_history
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(
            h_btns, text="删除", width=6, command=self._delete_selected_history
        ).pack(side=tk.LEFT)

    def _build_controls_section(self, parent: ttk.Frame) -> None:
        ctrl_frame = ttk.LabelFrame(parent, text="4. 生成与播放控制", padding=8)
        ctrl_frame.pack(fill=tk.X, pady=(0, 8))

        btn_row = ttk.Frame(ctrl_frame)
        btn_row.pack(fill=tk.X)

        self.generate_btn = ttk.Button(
            btn_row, text="▶ 生成语音 (Ctrl+Enter)", command=self._generate_async
        )
        self.generate_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.cancel_btn = ttk.Button(
            btn_row, text="取消", command=self._cancel_generation, state=tk.DISABLED
        )
        self.cancel_btn.pack(side=tk.LEFT, padx=(0, 10))

        self.play_btn = ttk.Button(
            btn_row, text="播放", command=self._play_current, state=tk.DISABLED
        )
        self.play_btn.pack(side=tk.LEFT, padx=(0, 4))

        self.pause_btn = ttk.Button(
            btn_row,
            text="暂停 / 继续",
            command=self._pause_resume,
            state=tk.DISABLED,
        )
        self.pause_btn.pack(side=tk.LEFT, padx=(0, 4))

        self.stop_btn = ttk.Button(
            btn_row, text="停止", command=self._stop_playback, state=tk.DISABLED
        )
        self.stop_btn.pack(side=tk.LEFT, padx=(0, 10))

        self.save_btn = ttk.Button(
            btn_row, text="另存为...", command=self._save_current, state=tk.DISABLED
        )
        self.save_btn.pack(side=tk.LEFT, padx=(0, 12))

        ttk.Checkbutton(
            btn_row, text="生成后自动播放", variable=self.autoplay_var
        ).pack(side=tk.LEFT)

        self.progress = ttk.Progressbar(btn_row, mode="indeterminate", length=120)
        self.progress.pack(side=tk.RIGHT)

        # 播放进度条行
        seek_row = ttk.Frame(ctrl_frame)
        seek_row.pack(fill=tk.X, pady=(6, 0))

        ttk.Label(seek_row, textvariable=self.pos_time_var, width=6).pack(side=tk.LEFT)
        self.seek_scale = ttk.Scale(
            seek_row,
            from_=0.0,
            to=1.0,
            variable=self.seek_var,
            orient=tk.HORIZONTAL,
        )
        self.seek_scale.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 4))
        self.seek_scale.bind("<ButtonPress-1>", self._on_seek_press)
        self.seek_scale.bind("<ButtonRelease-1>", self._on_seek_release)
        ttk.Label(seek_row, textvariable=self.dur_time_var, width=6).pack(side=tk.LEFT)

        info_row = ttk.Frame(ctrl_frame)
        info_row.pack(fill=tk.X, pady=(4, 0))
        ttk.Label(info_row, textvariable=self.playback_info_var).pack(side=tk.LEFT)
        ttk.Label(info_row, textvariable=self.status_var).pack(side=tk.RIGHT)

    def _build_log_section(self, parent: ttk.Frame) -> None:
        log_frame = ttk.LabelFrame(parent, text="请求与响应日志", padding=6)
        log_frame.pack(fill=tk.BOTH, expand=False)

        hdr = ttk.Frame(log_frame)
        hdr.pack(fill=tk.X, pady=(0, 2))
        ttk.Label(
            hdr,
            text="快捷键: Ctrl+Enter 合成 | 空格 暂停/继续 | 搜索框回车查询",
        ).pack(side=tk.LEFT)
        ttk.Button(hdr, text="清空日志", width=8, command=self._clear_log).pack(
            side=tk.RIGHT
        )

        self.log_box = scrolledtext.ScrolledText(
            log_frame, height=5, state=tk.DISABLED, font=self._mono_font
        )
        self.log_box.pack(fill=tk.BOTH, expand=True)

    def _add_slider(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        var: tk.DoubleVar,
        from_: float,
        to: float,
        fmt: str,
    ) -> None:
        box = ttk.Frame(parent)
        box.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))

        top = ttk.Frame(box)
        top.pack(fill=tk.X)
        ttk.Label(top, text=label).pack(side=tk.LEFT)
        val_lbl = ttk.Label(top, text=fmt.format(var.get()))
        val_lbl.pack(side=tk.RIGHT)
        self._slider_labels[key] = (val_lbl, fmt)

        def _update(v: str) -> None:
            val_lbl.config(text=fmt.format(float(v)))

        ttk.Scale(
            box, from_=from_, to=to, variable=var, orient=tk.HORIZONTAL, command=_update
        ).pack(fill=tk.X)

    def _refresh_slider_labels(self) -> None:
        mapping = {
            "speed": self.speed_var.get(),
            "volume": self.volume_var.get(),
            "temp": self.temp_var.get(),
            "top_p": self.top_p_var.get(),
            "chunk": self.chunk_len_var.get(),
        }
        for key, val in mapping.items():
            if key in self._slider_labels:
                lbl, fmt = self._slider_labels[key]
                lbl.config(text=fmt.format(val))

    # ------------------------------------------------------------------
    # 配置加载与保存
    # ------------------------------------------------------------------
    def _apply_loaded_config(self) -> None:
        cfg = self._config_data
        if cfg:
            self.remember_key_var.set(bool(cfg.get("remember_key", True)))
            saved_key = str(cfg.get("api_key", "")).strip()
            if saved_key and not self.api_key_var.get():
                self.api_key_var.set(saved_key)

            if cfg.get("model") in AVAILABLE_TTS_MODELS:
                self.model_var.set(cfg["model"])
            if cfg.get("format") in AUDIO_FORMATS:
                self.format_var.set(cfg["format"])
            if str(cfg.get("mp3_bitrate", "")) in MP3_BITRATES:
                self.bitrate_var.set(str(cfg["mp3_bitrate"]))
            if str(cfg.get("sample_rate", "")) in SAMPLE_RATES:
                self.sample_rate_var.set(str(cfg["sample_rate"]))
            if cfg.get("latency") in LATENCY_MODES:
                self.latency_var.set(cfg["latency"])

            self.normalize_var.set(bool(cfg.get("normalize", True)))
            self.autoplay_var.set(bool(cfg.get("autoplay", True)))
            self.seed_var.set(str(cfg.get("seed", "")))
            self.reference_id_var.set(str(cfg.get("reference_id", "")))
            self.ref_audio_path_var.set(str(cfg.get("ref_audio_path", "")))
            self.ref_audio_text_var.set(str(cfg.get("ref_audio_text", "")))
            if cfg.get("script_synth_mode") in ("native", "segmented"):
                self.script_synth_mode_var.set(cfg["script_synth_mode"])

            for attr, key in (
                ("speed_var", "speed"),
                ("volume_var", "volume"),
                ("temp_var", "temperature"),
                ("top_p_var", "top_p"),
                ("chunk_len_var", "chunk_length"),
            ):
                if key in cfg:
                    try:
                        getattr(self, attr).set(float(cfg[key]))
                    except (TypeError, ValueError):
                        pass

            if isinstance(cfg.get("single_text"), str) and cfg["single_text"].strip():
                self.text_box.delete("1.0", tk.END)
                self.text_box.insert("1.0", cfg["single_text"])

            if isinstance(cfg.get("script_text"), str) and cfg["script_text"].strip():
                self.script_box.delete("1.0", tk.END)
                self.script_box.insert("1.0", cfg["script_text"])

            favs = cfg.get("favorite_voices")
            if isinstance(favs, dict):
                self.favorite_voices = {str(k): str(v) for k, v in favs.items()}

            roles_raw = cfg.get("role_voices")
            if isinstance(roles_raw, dict) and roles_raw:
                for role, info in roles_raw.items():
                    if isinstance(info, list) and len(info) >= 2:
                        self.role_voices[str(role)] = (str(info[0]), str(info[1]))

        if not self.role_voices:
            self._seed_default_roles()
        else:
            self._refresh_role_tree()

        self._refresh_favorite_combo()
        self._refresh_slider_labels()
        self._update_char_counts()

    def _collect_config(self) -> dict[str, Any]:
        return {
            "remember_key": self.remember_key_var.get(),
            "api_key": self.api_key_var.get().strip()
            if self.remember_key_var.get()
            else "",
            "model": self.model_var.get(),
            "format": self.format_var.get(),
            "mp3_bitrate": self.bitrate_var.get(),
            "sample_rate": self.sample_rate_var.get(),
            "latency": self.latency_var.get(),
            "normalize": self.normalize_var.get(),
            "autoplay": self.autoplay_var.get(),
            "seed": self.seed_var.get().strip(),
            "speed": round(self.speed_var.get(), 2),
            "volume": round(self.volume_var.get(), 1),
            "temperature": round(self.temp_var.get(), 2),
            "top_p": round(self.top_p_var.get(), 2),
            "chunk_length": int(round(self.chunk_len_var.get())),
            "reference_id": self.reference_id_var.get().strip(),
            "ref_audio_path": self.ref_audio_path_var.get().strip(),
            "ref_audio_text": self.ref_audio_text_var.get().strip(),
            "script_synth_mode": self.script_synth_mode_var.get(),
            "single_text": self.text_box.get("1.0", tk.END).rstrip("\n"),
            "script_text": self.script_box.get("1.0", tk.END).rstrip("\n"),
            "role_voices": {r: [v, n] for r, (v, n) in self.role_voices.items()},
            "favorite_voices": self.favorite_voices,
        }

    def _save_config_safely(self) -> None:
        try:
            save_config(self._collect_config())
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 快捷键与交互辅助
    # ------------------------------------------------------------------
    def _bind_shortcuts(self) -> None:
        self.bind_all("<space>", self._on_space_shortcut)

    def _on_ctrl_enter(self, _event: Any) -> str:
        self._generate_async()
        return "break"

    def _on_space_shortcut(self, event: Any) -> Optional[str]:
        widget = event.widget
        if isinstance(widget, (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox)):
            return None
        if self.player.state in ("playing", "paused"):
            self._pause_resume()
            return "break"
        if self.current_clip is not None:
            self._play_current()
            return "break"
        return None

    def _insert_tag(self, text_widget: scrolledtext.ScrolledText, tag: str) -> None:
        text_widget.insert(tk.INSERT, tag)
        text_widget.focus_set()
        self._update_char_counts()

    def _update_char_counts(self) -> None:
        s_len = len(self.text_box.get("1.0", tk.END).strip())
        sc_len = len(self.script_box.get("1.0", tk.END).strip())
        self.single_char_count_var.set(f"字数: {s_len}")
        self.script_char_count_var.set(f"字数: {sc_len}")

    def _on_format_changed(self, _event: Any = None) -> None:
        fmt = self.format_var.get()
        self.bitrate_combo.config(state="readonly" if fmt == "mp3" else tk.DISABLED)
        if fmt == "opus" and self.player.backend_name == "winmm":
            self._log(
                "提示: 当前 Windows MCI 播放后端原生不支持 opus，播放时建议改用 mp3/wav 或安装 pygame。"
            )

    def _reset_params(self) -> None:
        self.format_var.set(DEFAULT_PARAMS["format"])
        self.bitrate_var.set(DEFAULT_PARAMS["mp3_bitrate"])
        self.sample_rate_var.set(DEFAULT_PARAMS["sample_rate"])
        self.latency_var.set(DEFAULT_PARAMS["latency"])
        self.normalize_var.set(DEFAULT_PARAMS["normalize"])
        self.seed_var.set(DEFAULT_PARAMS["seed"])
        self.speed_var.set(DEFAULT_PARAMS["speed"])
        self.volume_var.set(DEFAULT_PARAMS["volume"])
        self.temp_var.set(DEFAULT_PARAMS["temperature"])
        self.top_p_var.set(DEFAULT_PARAMS["top_p"])
        self.chunk_len_var.set(DEFAULT_PARAMS["chunk_length"])
        self._on_format_changed()
        self._refresh_slider_labels()
        self._log("合成参数已重置为默认值。")

    def _browse_ref_audio(self) -> None:
        path = filedialog.askopenfilename(
            title="选择本地参考音频文件",
            filetypes=[
                ("音频文件", "*.wav *.mp3 *.flac *.ogg *.m4a"),
                ("所有文件", "*.*"),
            ],
        )
        if path:
            self.ref_audio_path_var.set(path)

    # ------------------------------------------------------------------
    # 多角色管理 & 剧本导入导出
    # ------------------------------------------------------------------
    def _seed_default_roles(self) -> None:
        self.role_voices["小明"] = ("", "待配置音色")
        self.role_voices["小红"] = ("", "待配置音色")
        self._refresh_role_tree()

    def _refresh_role_tree(self) -> None:
        for item_id in self.role_tree.get_children():
            self.role_tree.delete(item_id)
        for role, (voice_id, note) in self.role_voices.items():
            self.role_tree.insert(
                "", tk.END, iid=role, values=(role, voice_id or "(未填写)", note)
            )

    def _on_role_tree_select(self, _event: Any) -> None:
        sel = self.role_tree.selection()
        if not sel:
            return
        role = sel[0]
        if role in self.role_voices:
            voice_id, note = self.role_voices[role]
            self.role_name_var.set(role)
            self.role_voice_id_var.set(voice_id)
            self.role_note_var.set(note)

    def _fill_role_voice_from_top(self) -> None:
        selected_label = self.voice_combo_var.get().strip()
        if selected_label and selected_label in self.voice_map:
            self.role_voice_id_var.set(self.voice_map[selected_label])
            self.role_note_var.set(selected_label)
            return
        fav_label = self.fav_combo_var.get().strip()
        if fav_label and fav_label in self.favorite_voices:
            self.role_voice_id_var.set(self.favorite_voices[fav_label])
            self.role_note_var.set(fav_label)
            return
        top_ref = self.reference_id_var.get().strip()
        if top_ref:
            self.role_voice_id_var.set(top_ref)
            self.role_note_var.set("来自顶部音色 ID")
            return
        messagebox.showinfo(
            "未选择音色",
            "请先在上方获取音色列表、从收藏夹选择，或在顶部填入音色 ID。",
        )

    def _upsert_role(self) -> None:
        role = self.role_name_var.get().strip()
        voice_id = self.role_voice_id_var.get().strip()
        if not role:
            messagebox.showwarning("缺少角色名", "请输入角色名称，例如「旁白」或「小明」。")
            return
        note = self.role_note_var.get().strip()
        if not note and voice_id:
            for label, mid in (*self.voice_map.items(), *self.favorite_voices.items()):
                if mid == voice_id:
                    note = label
                    break
        final_note = note or ("已配置" if voice_id else "待配置音色")
        self.role_voices[role] = (voice_id, final_note)
        self._refresh_role_tree()
        self.role_tree.selection_set(role)
        self.role_note_var.set(final_note)
        self._save_config_safely()
        self._log(f"已更新角色「{role}」 -> 音色 ID: {voice_id or '(未填写)'}")

    def _delete_selected_role(self) -> None:
        sel = self.role_tree.selection()
        if not sel:
            return
        for role in sel:
            self.role_voices.pop(role, None)
        self._refresh_role_tree()
        self._save_config_safely()

    def _extract_roles_into_table(self) -> None:
        script_text = self.script_box.get("1.0", tk.END)
        roles = extract_roles_from_script(script_text)
        if not roles:
            messagebox.showinfo("未识别到角色", "未在剧本中找到「角色名：台词」格式的行。")
            return
        added = 0
        for role in roles:
            if role not in self.role_voices:
                self.role_voices[role] = ("", "待配置音色")
                added += 1
        self._refresh_role_tree()
        self._log(
            f"从剧本识别到 {len(roles)} 个角色（新增 {added} 个）: {', '.join(roles)}"
        )

    def _preview_script_payload(self) -> None:
        script_text = self.script_box.get("1.0", tk.END)
        role_map = {role: vid for role, (vid, _note) in self.role_voices.items()}
        try:
            formatted_text, ref_ids, ordered_roles = parse_dialogue_script(
                script_text, role_map
            )
        except ValueError as exc:
            messagebox.showwarning("剧本校验未通过", str(exc))
            return

        mapping_lines = [
            f"  speaker:{idx} -> {role} ({ref_ids[idx]})"
            for idx, role in enumerate(ordered_roles)
        ]
        preview = (
            "角色映射:\n"
            + "\n".join(mapping_lines)
            + "\n\n发送给 API 的 text:\n"
            + formatted_text
        )
        messagebox.showinfo("多角色转换预览", preview)

    def _import_script_file(self) -> None:
        path = filedialog.askopenfilename(
            title="导入剧本或剧本工程",
            filetypes=[
                ("剧本工程 / 文本", "*.json *.txt"),
                ("JSON 剧本工程", "*.json"),
                ("纯文本剧本", "*.txt"),
                ("所有文件", "*.*"),
            ],
        )
        if not path:
            return
        try:
            script_text, roles = import_script_project(path)
            self.script_box.delete("1.0", tk.END)
            self.script_box.insert("1.0", script_text)
            if roles:
                self.role_voices.update(roles)
                self._refresh_role_tree()
            else:
                self._extract_roles_into_table()
            self._update_char_counts()
            self._save_config_safely()
            self._log(f"已导入剧本: {path}")
        except Exception as exc:
            messagebox.showerror("导入失败", str(exc))

    def _export_script_file(self) -> None:
        path = filedialog.asksaveasfilename(
            title="导出剧本与角色配置",
            defaultextension=".json",
            initialfile=f"fish_script_{datetime.now().strftime('%Y%m%d_%H%M')}.json",
            filetypes=[
                ("JSON 剧本工程 (含角色映射)", "*.json"),
                ("纯文本剧本", "*.txt"),
            ],
        )
        if not path:
            return
        try:
            script_text = self.script_box.get("1.0", tk.END).rstrip("\n")
            export_script_project(path, script_text, self.role_voices)
            self._log(f"已导出剧本至: {path}")
            messagebox.showinfo("导出成功", f"已导出至:\n{path}")
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc))

    def _is_script_mode(self) -> bool:
        return self.mode_notebook.index(self.mode_notebook.select()) == 1

    # ------------------------------------------------------------------
    # 日志与密钥可见性
    # ------------------------------------------------------------------
    def _toggle_key_visibility(self) -> None:
        self.key_entry.config(show="" if self.show_key_var.get() else "*")

    def _clear_log(self) -> None:
        self.log_box.config(state=tk.NORMAL)
        self.log_box.delete("1.0", tk.END)
        self.log_box.config(state=tk.DISABLED)

    def _log(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {message}\n"

        def _append() -> None:
            self.log_box.config(state=tk.NORMAL)
            self.log_box.insert(tk.END, line)
            self.log_box.see(tk.END)
            self.log_box.config(state=tk.DISABLED)

        self._safe_after(0, _append)

    # ------------------------------------------------------------------
    # 音色库查询、分页、收藏与试听
    # ------------------------------------------------------------------
    def _selected_sort_key(self) -> str:
        cur = self.voice_sort_var.get()
        for label, key in VOICE_SORT_OPTIONS:
            if label == cur:
                return key
        return "score"

    def _fetch_voices_async(self, page: int = 1) -> None:
        api_key = self.api_key_var.get().strip()
        if not api_key:
            messagebox.showwarning("缺少 API Key", "请先输入 Fish Audio API Key。")
            return

        page = max(1, page)
        self.fetch_voice_btn.config(state=tk.DISABLED)
        self.prev_page_btn.config(state=tk.DISABLED)
        self.next_page_btn.config(state=tk.DISABLED)

        keyword = self.voice_search_var.get().strip()
        only_self = self.only_self_voice_var.get()
        lang = self.voice_lang_var.get()
        sort_by = self._selected_sort_key()
        self._log(
            f"正在查询音色列表 (keyword='{keyword}', lang={lang}, sort={sort_by}, "
            f"self={only_self}, page={page})..."
        )

        def _worker() -> None:
            try:
                items, total = self.client.list_models(
                    api_key=api_key,
                    title=keyword,
                    only_self=only_self,
                    page_number=page,
                    page_size=self.VOICE_PAGE_SIZE,
                    sort_by=sort_by,
                    language=lang,
                )
                self._safe_after(
                    0, lambda: self._populate_voices(items, total, page)
                )
            except Exception as exc:
                self._log(f"获取音色失败: {exc}")
                self._safe_after(
                    0, lambda e=exc: messagebox.showerror("获取音色失败", str(e))
                )
            finally:
                self._safe_after(0, self._restore_voice_nav_buttons)

        threading.Thread(target=_worker, daemon=True).start()

    def _restore_voice_nav_buttons(self) -> None:
        self.fetch_voice_btn.config(state=tk.NORMAL)
        total_pages = max(
            1, (self.voice_total + self.VOICE_PAGE_SIZE - 1) // self.VOICE_PAGE_SIZE
        )
        self.prev_page_btn.config(
            state=tk.NORMAL if self.voice_page > 1 else tk.DISABLED
        )
        self.next_page_btn.config(
            state=tk.NORMAL if self.voice_page < total_pages else tk.DISABLED
        )

    def _populate_voices(
        self, items: list[dict[str, Any]], total: int, page: int
    ) -> None:
        self.voice_page = page
        self.voice_total = max(total, len(items))
        total_pages = max(
            1, (self.voice_total + self.VOICE_PAGE_SIZE - 1) // self.VOICE_PAGE_SIZE
        )
        self.voice_page_var.set(f"{self.voice_page}/{total_pages}")

        self.voice_map.clear()
        self.voice_items_by_label.clear()
        labels: list[str] = []
        for item in items:
            model_id = item.get("_id") or item.get("id") or ""
            title = item.get("title") or "未命名音色"
            langs = ",".join(item.get("languages") or [])
            suffix = f" [{langs}]" if langs else ""
            label = f"{title}{suffix} ({model_id[:8]}...)"
            self.voice_map[label] = model_id
            self.voice_items_by_label[label] = item
            labels.append(label)

        self.voice_combo["values"] = labels
        if labels:
            self.voice_combo.current(0)
            self._on_voice_selected(None)
            self._log(
                f"已加载第 {page}/{total_pages} 页，共 {len(labels)} 个音色（总计约 {self.voice_total} 个）。"
            )
        else:
            self.voice_combo_var.set("")
            self._log("未找到匹配的音色。")

    def _on_voice_selected(self, _event: Any) -> None:
        selected = self.voice_combo_var.get()
        if selected in self.voice_map:
            self.reference_id_var.set(self.voice_map[selected])

    def _preview_selected_voice_async(self) -> None:
        selected = self.voice_combo_var.get()
        item = self.voice_items_by_label.get(selected)
        if not item:
            messagebox.showinfo("无法试听", "请先获取音色列表并选择一个在线音色。")
            return

        samples = item.get("samples") or []
        audio_url = ""
        for s in samples:
            if isinstance(s, dict) and s.get("audio"):
                audio_url = str(s["audio"])
                break
        if not audio_url:
            messagebox.showinfo("无试听样例", "该音色未提供公开的试听音频样例。")
            return

        self.preview_voice_btn.config(state=tk.DISABLED)
        api_key = self.api_key_var.get().strip()
        self._log(f"正在下载音色试听样例: {selected} ...")

        def _worker() -> None:
            try:
                data, ext = self.client.download_audio_url(audio_url, api_key=api_key)
                self._clip_seq += 1
                sample_path = (
                    self.temp_dir / f"voice_preview_{self._clip_seq:03d}.{ext}"
                )
                sample_path.write_bytes(data)

                def _play_sample() -> None:
                    try:
                        self.player.play(str(sample_path))
                        self._log(f"开始试听音色: {selected}")
                    except Exception as exc:
                        messagebox.showerror("试听失败", str(exc))

                self._safe_after(0, _play_sample)
            except Exception as exc:
                self._log(f"试听下载失败: {exc}")
                self._safe_after(
                    0, lambda e=exc: messagebox.showerror("试听失败", str(e))
                )
            finally:
                self._safe_after(
                    0, lambda: self.preview_voice_btn.config(state=tk.NORMAL)
                )

        threading.Thread(target=_worker, daemon=True).start()

    def _refresh_favorite_combo(self) -> None:
        labels = list(self.favorite_voices.keys())
        self.fav_combo["values"] = labels
        if self.fav_combo_var.get() not in self.favorite_voices:
            self.fav_combo_var.set(labels[0] if labels else "")

    def _add_current_voice_to_favorites(self) -> None:
        selected = self.voice_combo_var.get().strip()
        if selected and selected in self.voice_map:
            self.favorite_voices[selected] = self.voice_map[selected]
            self._refresh_favorite_combo()
            self.fav_combo_var.set(selected)
            self._save_config_safely()
            self._log(f"已收藏音色: {selected}")
            return
        ref_id = self.reference_id_var.get().strip()
        if ref_id:
            label = f"自定义 ({ref_id[:8]}...)"
            self.favorite_voices[label] = ref_id
            self._refresh_favorite_combo()
            self.fav_combo_var.set(label)
            self._save_config_safely()
            self._log(f"已收藏音色 ID: {ref_id}")
            return
        messagebox.showinfo("未选择音色", "请先选择在线音色或填写音色 ID。")

    def _on_favorite_selected(self, _event: Any) -> None:
        label = self.fav_combo_var.get()
        if label in self.favorite_voices:
            self.reference_id_var.set(self.favorite_voices[label])
            self._log(f"已切换至收藏音色: {label}")

    def _remove_selected_favorite(self) -> None:
        label = self.fav_combo_var.get()
        if label in self.favorite_voices:
            self.favorite_voices.pop(label, None)
            self._refresh_favorite_combo()
            self._save_config_safely()
            self._log(f"已移除收藏音色: {label}")

    # ------------------------------------------------------------------
    # 语音合成（支持单人、零样本参考音频、原生多角色、分段逐句合并 & 取消）
    # ------------------------------------------------------------------
    def _build_base_payload(self, audio_format: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "format": audio_format,
            "latency": self.latency_var.get(),
            "temperature": round(self.temp_var.get(), 2),
            "top_p": round(self.top_p_var.get(), 2),
            "normalize": self.normalize_var.get(),
            "chunk_length": int(round(self.chunk_len_var.get())),
            "prosody": {
                "speed": round(self.speed_var.get(), 2),
                "volume": round(self.volume_var.get(), 1),
            },
        }
        if audio_format == "mp3":
            payload["mp3_bitrate"] = int(self.bitrate_var.get())

        sr = self.sample_rate_var.get()
        if sr and sr != "默认":
            payload["sample_rate"] = int(sr)

        seed_str = self.seed_var.get().strip()
        if seed_str:
            try:
                payload["seed"] = int(seed_str)
            except ValueError as exc:
                raise ValueError("Seed 必须为整数（留空表示随机）。") from exc

        return payload

    def _next_temp_path(self, prefix: str, ext: str) -> Path:
        self._clip_seq += 1
        ts_file = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
        return self.temp_dir / f"{prefix}_{ts_file}_{self._clip_seq:03d}.{ext}"

    def _start_generation_timer(self, req_id: int) -> None:
        def _tick() -> None:
            if not self._is_generating or req_id != self._active_request_id:
                return
            elapsed = time.perf_counter() - self._gen_start_ts
            kb = self._gen_bytes_received / 1024.0
            kb_part = f" | 已接收 {kb:.1f} KB" if kb > 0 else ""
            self.status_var.set(
                f"状态: {self._gen_stage_text} ({elapsed:.1f}s{kb_part})"
            )
            self._safe_after(150, _tick)

        self._safe_after(150, _tick)

    def _cancel_generation(self) -> None:
        if not self._is_generating:
            return
        self._active_request_id += 1
        self._is_generating = False
        self.progress.stop()
        self.generate_btn.config(state=tk.NORMAL)
        self.cancel_btn.config(state=tk.DISABLED)
        self.status_var.set("状态: 已取消请求")
        self._log("用户主动取消了当前语音合成请求。")

    def _generate_async(self) -> None:
        if self._is_generating:
            return

        api_key = self.api_key_var.get().strip()
        if not api_key:
            messagebox.showwarning("缺少 API Key", "请先输入 Fish Audio API Key。")
            return

        model = self.model_var.get()
        audio_format = self.format_var.get()
        is_script = self._is_script_mode()
        script_mode = self.script_synth_mode_var.get()

        try:
            base_payload = self._build_base_payload(audio_format)
        except ValueError as exc:
            messagebox.showwarning("参数错误", str(exc))
            return

        # 根据模式校验并组装任务
        segments: list[tuple[str, str]] = []
        role_map: dict[str, str] = {}
        raw_text = ""
        voice_label = ""
        text_preview = ""
        log_detail = ""
        payload = copy.deepcopy(base_payload)

        if is_script:
            raw_text = self.script_box.get("1.0", tk.END).rstrip("\n")
            role_map = {role: vid for role, (vid, _note) in self.role_voices.items()}

            if script_mode == "segmented":
                if audio_format not in ("mp3", "wav"):
                    messagebox.showwarning(
                        "格式不支持合并",
                        "分段逐句合成并合并目前仅支持 mp3 和 wav 格式，请切换格式后重试。",
                    )
                    return
                try:
                    segments = parse_script_segments(raw_text, known_roles=set(role_map))
                except ValueError as exc:
                    messagebox.showwarning("剧本校验未通过", str(exc))
                    return
                ordered_roles = list(dict.fromkeys(r for r, _ in segments))
                missing = [r for r in ordered_roles if not role_map.get(r, "").strip()]
                if missing:
                    messagebox.showwarning(
                        "角色音色未配置",
                        "以下角色尚未配置音色 ID：\n" + "、".join(missing),
                    )
                    return
                voice_label = f"分段剧本({len(segments)}句)"
                text_preview = f"[分段] {'/'.join(ordered_roles[:3])}"
                log_detail = (
                    f"分段剧本 | {len(segments)} 句 | 角色={ordered_roles}"
                )
            else:
                if model in MULTI_SPEAKER_UNSUPPORTED_MODELS:
                    messagebox.showwarning(
                        "模型不支持多角色",
                        f"模型 {model} 不支持原生多角色对话合成，请切换模型或改用「分段逐句合成并合并」。",
                    )
                    return
                try:
                    formatted_text, ref_ids, ordered_roles = parse_dialogue_script(
                        raw_text, role_map
                    )
                except ValueError as exc:
                    messagebox.showwarning("剧本校验未通过", str(exc))
                    return
                payload["text"] = formatted_text
                payload["reference_id"] = ref_ids
                voice_label = f"多角色({len(ordered_roles)}人)"
                text_preview = f"[剧本] {'/'.join(ordered_roles[:3])}"
                log_detail = (
                    f"原生多角色 | 角色={ordered_roles} | 文本长度={len(formatted_text)}"
                )
        else:
            raw_text = self.text_box.get("1.0", tk.END).strip()
            if not raw_text:
                messagebox.showwarning("缺少文本", "请输入要合成的文本内容。")
                return
            payload["text"] = raw_text

            ref_audio_path = self.ref_audio_path_var.get().strip()
            if ref_audio_path:
                if not os.path.exists(ref_audio_path):
                    messagebox.showwarning(
                        "参考音频不存在", f"找不到参考音频文件:\n{ref_audio_path}"
                    )
                    return
                try:
                    ref_bytes = Path(ref_audio_path).read_bytes()
                except Exception as exc:
                    messagebox.showerror("读取参考音频失败", str(exc))
                    return
                payload["references"] = [
                    {
                        "audio": ref_bytes,
                        "text": self.ref_audio_text_var.get().strip(),
                    }
                ]
                voice_label = f"参考音频({Path(ref_audio_path).name[:12]})"
                log_detail = (
                    f"零样本克隆 | ref_audio={Path(ref_audio_path).name} | "
                    f"文本长度={len(raw_text)}"
                )
            else:
                ref_id = self.reference_id_var.get().strip()
                if ref_id:
                    payload["reference_id"] = ref_id
                voice_label = ref_id[:8] if ref_id else "默认音色"
                log_detail = (
                    f"单人 | ref_id={ref_id or '(默认)'} | 文本长度={len(raw_text)}"
                )
            text_preview = raw_text.replace("\n", " ")[:24]

        # 保存快照（不把二进制参考音频存进内存快照）
        snapshot_payload = {
            k: v for k, v in payload.items() if k != "references"
        }
        roles_snapshot = copy.deepcopy(self.role_voices)

        self._active_request_id += 1
        req_id = self._active_request_id
        self._is_generating = True
        self._gen_start_ts = time.perf_counter()
        self._gen_bytes_received = 0
        self._gen_stage_text = "正在调用 Fish Audio API..."
        self.generate_btn.config(state=tk.DISABLED)
        self.cancel_btn.config(state=tk.NORMAL)
        self.status_var.set(f"状态: {self._gen_stage_text}")
        self.progress.start(12)
        self._start_generation_timer(req_id)

        self._log(
            f"POST {TTS_ENDPOINT} | model={model} | format={audio_format} | {log_detail}"
        )

        def _is_cancelled() -> bool:
            return req_id != self._active_request_id or self._closing

        def _on_bytes(n: int) -> None:
            if not _is_cancelled():
                self._gen_bytes_received = n

        def _worker() -> None:
            try:
                segment_files: list[tuple[str, str]] = []
                if is_script and script_mode == "segmented":
                    seg_chunks: list[bytes] = []
                    total_elapsed = 0.0
                    total_segs = len(segments)
                    for idx, (role, utterance) in enumerate(segments, start=1):
                        if _is_cancelled():
                            return
                        self._gen_stage_text = f"正在合成第 {idx}/{total_segs} 句 ({role})"
                        seg_payload = copy.deepcopy(base_payload)
                        seg_payload["text"] = utterance
                        seg_payload["reference_id"] = role_map[role].strip()
                        seg_bytes, _hdr, seg_elapsed = self.client.synthesize_tts(
                            api_key=api_key,
                            model=model,
                            payload=seg_payload,
                            on_bytes_received=_on_bytes,
                            is_cancelled=_is_cancelled,
                        )
                        total_elapsed += seg_elapsed
                        seg_chunks.append(seg_bytes)
                        seg_path = self._next_temp_path(
                            f"seg_{idx:02d}_{role}", audio_format
                        )
                        seg_path.write_bytes(seg_bytes)
                        segment_files.append((f"{idx:02d}_{role}", str(seg_path)))

                    if _is_cancelled():
                        return
                    self._gen_stage_text = "正在合并分段音频..."
                    audio_bytes = merge_audio_bytes(seg_chunks, audio_format)
                    elapsed = total_elapsed
                else:
                    audio_bytes, _headers, elapsed = self.client.synthesize_tts(
                        api_key=api_key,
                        model=model,
                        payload=payload,
                        on_bytes_received=_on_bytes,
                        is_cancelled=_is_cancelled,
                    )

                if _is_cancelled():
                    return

                prefix = "fish_script" if is_script else "fish_tts"
                out_path = self._next_temp_path(prefix, audio_format)
                out_path.write_bytes(audio_bytes)
                dur_sec = get_audio_duration(str(out_path))

                clip = GeneratedClip(
                    timestamp=datetime.now().strftime("%H:%M:%S"),
                    model=model,
                    voice_label=voice_label,
                    audio_format=audio_format,
                    text_preview=text_preview,
                    file_path=str(out_path),
                    size_bytes=len(audio_bytes),
                    elapsed_sec=elapsed,
                    duration_sec=dur_sec,
                    is_script=is_script,
                    raw_text=raw_text,
                    payload_snapshot=snapshot_payload,
                    role_voices_snapshot=roles_snapshot,
                    segment_files=segment_files,
                )
                self._safe_after(0, lambda: self._on_generate_success(req_id, clip))
            except Exception as exc:
                if _is_cancelled():
                    return
                self._log(f"合成失败: {exc}")
                self._safe_after(0, lambda e=exc: self._on_generate_error(req_id, e))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_generate_success(self, req_id: int, clip: GeneratedClip) -> None:
        if req_id != self._active_request_id:
            return
        self._is_generating = False
        self.progress.stop()
        self.generate_btn.config(state=tk.NORMAL)
        self.cancel_btn.config(state=tk.DISABLED)
        self.status_var.set(f"状态: 合成完成 ({clip.elapsed_sec:.2f}s)")

        self.history.insert(0, clip)
        dur_str = f" {format_mmss(clip.duration_sec)}" if clip.duration_sec > 0 else ""
        display = (
            f"[{clip.timestamp}] {clip.model} ({clip.audio_format}{dur_str}) "
            f"- {clip.text_preview}"
        )
        self.history_listbox.insert(0, display)
        self.history_listbox.selection_clear(0, tk.END)
        self.history_listbox.selection_set(0)

        self._select_clip(clip)
        self._log(
            f"合成成功! 耗时 {clip.elapsed_sec:.2f}s, 大小 {clip.size_bytes / 1024:.1f} KB, "
            f"时长 {format_mmss(clip.duration_sec)}"
        )

        if self.autoplay_var.get():
            self._play_current()

    def _on_generate_error(self, req_id: int, exc: Exception) -> None:
        if req_id != self._active_request_id:
            return
        self._is_generating = False
        self.progress.stop()
        self.generate_btn.config(state=tk.NORMAL)
        self.cancel_btn.config(state=tk.DISABLED)
        self.status_var.set("状态: 请求失败")
        messagebox.showerror("语音合成失败", str(exc))

    # ------------------------------------------------------------------
    # 历史记录管理与参数回填
    # ------------------------------------------------------------------
    def _select_clip(self, clip: GeneratedClip) -> None:
        self.current_clip = clip
        dur_text = format_mmss(clip.duration_sec) if clip.duration_sec > 0 else "--:--"
        self.playback_info_var.set(
            f"当前音频: {clip.model} | {clip.voice_label} | {clip.audio_format.upper()} | "
            f"时长 {dur_text} | {clip.size_bytes / 1024:.1f} KB | 耗时 {clip.elapsed_sec:.2f}s"
        )
        self.play_btn.config(state=tk.NORMAL)
        self.save_btn.config(state=tk.NORMAL)
        self.export_segments_btn.config(
            state=tk.NORMAL if clip.segment_files else tk.DISABLED
        )
        if self.player.state == "stopped":
            self._update_seek_ui(0.0, clip.duration_sec)

    def _on_history_select(self, _event: Any) -> None:
        sel = self.history_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        if 0 <= idx < len(self.history):
            self._select_clip(self.history[idx])

    def _show_history_context_menu(self, event: Any) -> None:
        idx = self.history_listbox.nearest(event.y)
        if 0 <= idx < len(self.history):
            self.history_listbox.selection_clear(0, tk.END)
            self.history_listbox.selection_set(idx)
            self._select_clip(self.history[idx])
            self.history_menu.tk_popup(event.x_root, event.y_root)

    def _restore_from_selected_history(self) -> None:
        if not self.current_clip:
            return
        clip = self.current_clip
        snap = clip.payload_snapshot

        if clip.model in AVAILABLE_TTS_MODELS:
            self.model_var.set(clip.model)
        if clip.audio_format in AUDIO_FORMATS:
            self.format_var.set(clip.audio_format)
        if "mp3_bitrate" in snap:
            self.bitrate_var.set(str(snap["mp3_bitrate"]))
        self.sample_rate_var.set(str(snap.get("sample_rate", "默认")))
        if snap.get("latency") in LATENCY_MODES:
            self.latency_var.set(snap["latency"])
        if "normalize" in snap:
            self.normalize_var.set(bool(snap["normalize"]))
        if "temperature" in snap:
            self.temp_var.set(float(snap["temperature"]))
        if "top_p" in snap:
            self.top_p_var.set(float(snap["top_p"]))
        if "chunk_length" in snap:
            self.chunk_len_var.set(float(snap["chunk_length"]))
        self.seed_var.set(str(snap["seed"]) if "seed" in snap else "")

        prosody = snap.get("prosody") or {}
        if "speed" in prosody:
            self.speed_var.set(float(prosody["speed"]))
        if "volume" in prosody:
            self.volume_var.set(float(prosody["volume"]))

        if clip.is_script:
            self.mode_notebook.select(1)
            self.script_box.delete("1.0", tk.END)
            self.script_box.insert("1.0", clip.raw_text)
            if clip.role_voices_snapshot:
                self.role_voices = copy.deepcopy(clip.role_voices_snapshot)
                self._refresh_role_tree()
        else:
            self.mode_notebook.select(0)
            self.text_box.delete("1.0", tk.END)
            self.text_box.insert("1.0", clip.raw_text)
            ref_id = snap.get("reference_id")
            if isinstance(ref_id, str):
                self.reference_id_var.set(ref_id)
            else:
                self.reference_id_var.set("")

        self._on_format_changed()
        self._refresh_slider_labels()
        self._update_char_counts()
        self._log(f"已回填历史记录 [{clip.timestamp}] 的参数与文本。")

    def _delete_selected_history(self) -> None:
        sel = self.history_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        if not (0 <= idx < len(self.history)):
            return
        clip = self.history.pop(idx)
        self.history_listbox.delete(idx)

        if self.current_clip is clip:
            self.player.stop()
            self.current_clip = None
            self.play_btn.config(state=tk.DISABLED)
            self.save_btn.config(state=tk.DISABLED)
            self.export_segments_btn.config(state=tk.DISABLED)
            self.playback_info_var.set("尚未选择音频")

        try:
            if os.path.exists(clip.file_path):
                os.remove(clip.file_path)
        except Exception:
            pass
        self._log(f"已删除历史记录 [{clip.timestamp}]。")

    def _open_current_folder(self) -> None:
        if not self.current_clip:
            return
        folder = os.path.dirname(self.current_clip.file_path)
        if not os.path.exists(folder):
            return
        sys_name = platform.system()
        try:
            if sys_name == "Windows":
                os.startfile(folder)  # type: ignore[attr-defined]
            elif sys_name == "Darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception as exc:
            messagebox.showerror("打开目录失败", str(exc))

    # ------------------------------------------------------------------
    # 播放控制与进度条拖动
    # ------------------------------------------------------------------
    def _play_current(self) -> None:
        if not self.current_clip:
            return
        try:
            self.player.play(self.current_clip.file_path)
            self._log(f"开始播放: {os.path.basename(self.current_clip.file_path)}")
        except Exception as exc:
            self._log(f"播放失败: {exc}")
            messagebox.showerror("播放失败", str(exc))

    def _pause_resume(self) -> None:
        self.player.pause_or_resume()

    def _stop_playback(self) -> None:
        self.player.stop()

    def _on_seek_press(self, _event: Any) -> None:
        self._seeking = True

    def _on_seek_release(self, _event: Any) -> None:
        self._seeking = False
        if self.player.supports_seek and self._slider_max_sec > 0:
            target = self.seek_var.get()
            self.player.seek(target)
            self.pos_time_var.set(format_mmss(target))

    def _update_seek_ui(self, pos: float, dur: float) -> None:
        if dur > 0:
            self._slider_max_sec = dur
            self.seek_scale.config(to=dur)
            self.dur_time_var.set(format_mmss(dur))
        else:
            self._slider_max_sec = 0.0
            self.seek_scale.config(to=1.0)
            self.dur_time_var.set("00:00")

        if not self._seeking:
            clamped = min(pos, dur) if dur > 0 else 0.0
            self.seek_var.set(clamped)
            self.pos_time_var.set(format_mmss(clamped))

    def _on_player_progress(self, pos: float, dur: float) -> None:
        self._safe_after(0, lambda: self._update_seek_ui(pos, dur))

    def _on_player_state_change(self, state: str) -> None:
        def _update() -> None:
            if state == "playing":
                if not self._is_generating:
                    self.status_var.set("状态: 正在播放...")
                self.pause_btn.config(state=tk.NORMAL, text="暂停")
                self.stop_btn.config(state=tk.NORMAL)
            elif state == "paused":
                if not self._is_generating:
                    self.status_var.set("状态: 已暂停")
                self.pause_btn.config(state=tk.NORMAL, text="继续")
                self.stop_btn.config(state=tk.NORMAL)
            else:
                if not self._is_generating:
                    self.status_var.set("状态: 就绪")
                self.pause_btn.config(state=tk.DISABLED, text="暂停 / 继续")
                self.stop_btn.config(state=tk.DISABLED)

        self._safe_after(0, _update)

    # ------------------------------------------------------------------
    # 保存与分轨导出
    # ------------------------------------------------------------------
    def _save_current(self) -> None:
        if not self.current_clip:
            return
        ext = self.current_clip.audio_format
        target = filedialog.asksaveasfilename(
            title="保存生成的音频",
            defaultextension=f".{ext}",
            initialfile=f"fish_audio_{datetime.now().strftime('%H%M%S')}.{ext}",
            filetypes=[(f"{ext.upper()} 音频文件", f"*.{ext}"), ("所有文件", "*.*")],
        )
        if not target:
            return
        try:
            shutil.copyfile(self.current_clip.file_path, target)
            self.current_clip.saved = True
            self._log(f"已保存音频至: {target}")
            messagebox.showinfo("保存成功", f"音频已保存至:\n{target}")
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc))

    def _export_current_segments(self) -> None:
        if not self.current_clip or not self.current_clip.segment_files:
            messagebox.showinfo("无分轨文件", "当前音频不是分段合成结果，没有独立分轨。")
            return
        out_dir = filedialog.askdirectory(title="选择分轨音频导出目录")
        if not out_dir:
            return
        try:
            ext = self.current_clip.audio_format
            count = 0
            for label, src in self.current_clip.segment_files:
                if os.path.exists(src):
                    safe_label = "".join(
                        ch if ch not in r'\/:*?"<>|' else "_" for ch in label
                    )
                    dst = Path(out_dir) / f"{safe_label}.{ext}"
                    shutil.copyfile(src, dst)
                    count += 1
            self._log(f"已导出 {count} 个分轨音频至: {out_dir}")
            messagebox.showinfo("导出成功", f"已导出 {count} 个分轨文件至:\n{out_dir}")
        except Exception as exc:
            messagebox.showerror("导出分轨失败", str(exc))

    # ------------------------------------------------------------------
    # 退出清理
    # ------------------------------------------------------------------
    def _on_close(self) -> None:
        unsaved = sum(1 for c in self.history if not c.saved)
        if unsaved > 0:
            proceed = messagebox.askyesno(
                "确认退出",
                f"本次会话共有 {unsaved} 条生成的音频尚未另存为，退出后将清理临时文件。\n确定要退出吗？",
            )
            if not proceed:
                return

        self._closing = True
        self._active_request_id += 1
        self._save_config_safely()
        self.player.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)
        self.destroy()


def main() -> None:
    _enable_windows_dpi_awareness()
    app = FishAudioTesterApp()
    app.mainloop()
