# Fish Audio API 测试工具 (v2.0)

一款轻量、开箱即用的 Fish Audio 语音合成桌面工具，支持**单人 TTS 合成**、**本地参考音频零样本克隆**、**多角色剧本配音（原生多角色 / 分段逐句合并与分轨导出）**、**在线音色库检索与试听**以及**本地配置持久化**。

基于 Python 3 标准库构建，**无需强制安装任何第三方依赖**即可直接运行。

---

## 核心特性

- **零依赖开箱即用**：仅使用 Python 标准库（`tkinter`、`urllib`、`wave` 与内置极简 MessagePack 编码器），直接运行即可使用。
- **单人合成 & 零样本克隆**：
  - 支持直接填写音色 `reference_id`、从在线音色库/收藏夹快速切换，或使用默认音色。
  - 支持直接选择本地参考音频文件（`.wav` / `.mp3` / `.flac` 等）并填写参考文本，自动通过 `application/msgpack` 调用 Fish Audio 零样本克隆能力。
- **多角色剧本模式**：
  - 按 `角色名：台词` 格式编写对话，支持中英文冒号、`#` 注释行、多行台词自动拼接（自动过滤 URL 与时间戳，行首 `\` 可强制转义续行）。
  - 支持**原生多角色合成**（自动转换为 `<|speaker:N|>` 与 `reference_id` 数组，一次请求生成）与**分段逐句合成并合并**（适合长剧本，支持逐句进度展示及独立分轨导出）。
  - 支持剧本工程 `.json`（含角色音色映射）与纯文本 `.txt` 的导入导出。
- **在线音色库增强**：支持关键词搜索、语言筛选（`zh`/`en`/`ja`/`ko` 等）、排序切换（评分/热度/创建时间）、`仅我的音色`、分页浏览、**一键试听音色官方样例**与**本地收藏夹**。
- **完整的参数与调试支持**：
  - 支持模型选择：`s3-pro-free`、`s3-pro`、`s2.1-pro-free`、`s2.1-pro`、`s2-pro`、`drama-3`、`s1`。
  - 支持调节格式（`mp3`/`wav`/`opus`）、MP3 码率、采样率、延迟模式、文本规范化、`Seed` 固定随机种子、语速、音量、Temperature、Top-P、分段长度（`chunk_length`），并支持一键重置默认。
  - 内置常用情绪/副语言标签快捷插入栏（`(happy)`、`(whispering)`、`(laughing)`、`(sigh)` 等）与实时字数统计。
  - 支持中途**取消请求**、实时耗时与已接收字节进度显示。
- **跨平台音频播放与进度控制**：
  - 自动选择播放后端：优先 `pygame`（若已安装）；Windows 回退到单线程安全的原生 WinMM MCI；macOS 回退到 `afplay`；Linux 回退到 `ffplay` / `mpv` / `mpg123` / `paplay` / `aplay`。
  - 支持播放、暂停/继续、停止、音频时长显示与进度条拖动（WinMM / pygame 后端）。
- **会话历史与配置持久化**：
  - 自动保存上次使用的配置、角色映射、剧本文本、收藏音色与（可选）API Key 至 `~/.fish_audio_tester.json`。
  - 历史记录支持双击播放，以及右键**回填参数与文本到界面**（方便 A/B 调参对比）、另存为、打开文件位置与删除。

---

## 快速开始

### 环境要求

- Python 3.10 及以上（内置 `tkinter`）
- 可选依赖：`pip install pygame`（仅在需要 Windows 下原生播放 `opus` 或更丰富的音频解码时推荐安装）

### 启动程序

**1. 酷炫桌面工作站版（推荐，支持交互式波形、音色卡片、深浅色主题与对话卡片）**

```bash
python fish_studio.py
```

- 若已安装 `pip install pywebview`，将启动原生 Windows WebView2 桌面窗口；
- 未安装时自动调用系统内置 Edge / Chrome 独立桌面 App 窗口（无地址栏、零依赖）。
- 如需打包为独立 Windows `.exe`，运行 `pip install -r requirements.txt` 后执行 `.\build_exe.ps1`。

**2. 经典轻量化 Tkinter 版**

```bash
python fish_audio_tester.py
```

### 配置 API Key

1. 前往 [Fish Audio 控制台](https://fish.audio/zh-CN/app/) 获取 API Key。
2. 启动程序后直接在顶部输入框填入 API Key（默认勾选「记住 Key」，关闭程序时自动保存到本地配置），或在启动前配置环境变量：

```powershell
# PowerShell
$env:FISH_API_KEY="你的_API_Key"
python fish_audio_tester.py
```

---

## 使用指南

### 1. 在线音色检索与收藏

1. 在顶部搜索框输入关键词（按回车直接查询），可组合「语言」「排序」「仅我的」筛选条件。
2. 点击「获取音色列表」，通过 `◀` / `▶` 翻页浏览。
3. 选中音色后点击「试听」可播放该音色的公开样例；点击「★ 收藏」可加入本地收藏夹，后续无需重复搜索。

### 2. 多角色剧本格式规范

```text
# 以 # 开头的行为注释，会被自动忽略
小明：早安！(happy) 你昨天说的那个新点子，我觉得特别有意思。
12:30 我们在会议室细聊一下吧。
小红：真的吗？(excited) 那我们今天下午就一起把原型做出来！
\注意：这行虽然有冒号，但行首加了反斜杠，会作为小红的续行台词。
```

- **原生多角色**：需选择支持多角色的模型（`s3-pro-free` / `s3-pro` / `s2.1-pro` / `s2-pro` / `drama-3`，`s1` 不支持）。
- **分段逐句合成并合并**：逐句调用单人接口并在本地无损/帧级拼接（目前支持 `mp3` 和 `wav` 格式），完成后可点击「导出分轨...」将每句独立音频保存到指定目录。

### 3. 快捷键一览

| 快捷键 | 作用 |
| --- | --- |
| `Ctrl + Enter` | 在单人文本框或剧本编辑框中快速触发「生成语音」 |
| `Space`（空格） | 非输入焦点下暂停/继续播放（或播放当前选中音频） |
| `Enter`（回车） | 在音色搜索框中直接发起音色查询 |
| 历史列表双击 | 立即播放该条历史音频 |
| 历史列表右键 | 播放 / 回填参数与文本 / 另存为 / 打开目录 / 删除 |

---

## 目录结构

```text
fish-audio/
├── fish_audio_tester.py          # 主入口脚本（含向后兼容导出）
├── README.md                     # 项目说明文档
├── fish_audio_app/
│   ├── __init__.py               # 包导出
│   ├── constants.py              # API 地址、模型列表、情绪标签与默认参数
│   ├── api_client.py             # Fish Audio REST API 客户端（JSON + MessagePack）
│   ├── msgpack_lite.py           # 零依赖纯 Python MessagePack 编码器
│   ├── audio_player.py           # 跨平台音频播放器（含单线程 WinMM MCI 工作器）
│   ├── audio_utils.py            # WAV/MP3 时长解析与分段合并工具
│   ├── script_parser.py          # 多角色剧本解析与校验
│   ├── config_store.py           # 本地配置持久化与剧本工程导入导出
│   └── app.py                    # 主 GUI 应用实现
└── tests/
    └── test_fish_audio.py        # 核心模块单元测试
```

---

## 运行测试

```bash
python -m unittest discover -s tests -v
```

---

## 常见问题

- **Windows 下选择 `opus` 格式无法播放？**  
  Windows 原生 WinMM MCI 仅直接支持 `mp3` 和 `wav`。建议将合成格式切换为 `mp3`/`wav`，或执行 `pip install pygame` 启用 pygame 播放后端。
- **返回 HTTP 402 错误？**  
  表示账户余额不足，可充值或将顶部模型切换为免费模型（如 `s3-pro-free`、`s2.1-pro-free`）。
- **本地配置文件保存在哪里？**  
  默认保存在当前用户主目录下的 `~/.fish_audio_tester.json`（Windows 下为 `C:\Users\<用户名>\.fish_audio_tester.json`）。如不希望在本地保存 API Key，取消勾选界面顶部的「记住 Key」即可。
