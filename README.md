# Fish Audio Studio

一款面向 Fish Audio 的桌面级语音合成与多角色配音工作站。采用现代四区音频工作站布局，支持**单人配音**、**拖拽式零样本声音克隆**、**多角色剧本创作（文本 / 可视化对话卡片双模式）**、**卡片式音色库试听收藏**与**交互式波形播放**。

基于 Python 3 标准库 + 现代 WebView 桌面架构，**零强制依赖即可直接启动**，也支持一键打包为独立 Windows `.exe` 应用。

---

## 核心特性

- **现代音频工作站界面**：
  - 左侧导航栏 + 中央创作区 + 右侧可折叠调参抽屉 + 底部常驻播放控台，支持**深色工作室 / 浅色工作台**一键切换与非阻塞 Toast 提示。
  - **交互式波形播放器**：基于 Web Audio API 实时绘制音频波形，原生支持 MP3 / WAV / Opus 播放，点击波形任意位置即可精准跳转进度。
- **单人配音 & 拖拽零样本克隆**：
  - 支持直接填写音色 `reference_id`、从收藏夹一键切换或前往音色库挑选。
  - 支持将本地参考音频（`.wav` / `.mp3` / `.flac` 等）直接拖入窗口并填写参考原话，自动通过 `application/msgpack` 进行即时零样本克隆。
- **多角色剧本工作室**：
  - 支持**文本模式**与**可视化对话卡片模式**实时切换，按角色配色展示胶囊头像，支持从剧本一键提取角色与 `.json` / `.txt` 剧本工程导入导出。
  - 支持**原生多角色合成**（一次请求自动生成多角色对话）与**分段逐句合成并合并**（适合长剧本配音，支持逐句进度显示）。
- **卡片式在线音色库**：
  - 支持关键词搜索、语种筛选（`zh` / `en` / `ja` / `ko` 等）、排序切换（评分 / 热度 / 创建时间）、`仅我的音色` 与分页浏览。
  - 每张音色卡片支持**一键试听官方样例波形**、**★ 收藏到本地收藏夹**，以及直接设为单人音色或分配给剧本角色。
- **专业调参与历史回填**：
  - 支持 `s3-pro-free`、`s3-pro`、`s2.1-pro-free`、`s2.1-pro`、`s2-pro`、`drama-3`、`s1` 等模型。
  - 内置「均衡默认 / 旁白稳重 / 情绪生动 / 极速低延迟」参数预设，支持调节格式、码率、采样率、延迟、Seed、语速、音量、Temperature、Top-P 与分段长度。
  - 内置常用情绪与副语言标签快捷插入栏（`(happy)`、`(whispering)`、`(laughing)`、`(sigh)` 等）、中途取消合成与实时耗时/字节进度显示。
  - 会话历史支持回放、下载与**一键回填参数和文本**，方便快速微调与 A/B 对比；所有配置、角色表与收藏音色自动持久化到本地。

---

## 快速开始

### 环境要求

- Python 3.10 及以上

### 启动工作站

```bash
python fish_studio.py
```

- **零依赖即开即用**：未安装额外依赖时，自动调用系统内置 Edge / Chrome 以**独立桌面应用窗口**启动（无浏览器标签栏与地址栏）。
- **原生 WebView2 窗口（推荐）**：安装 `pip install pywebview` 后，将自动切换为原生内置 Windows 桌面窗口。
- 如需极简经典界面，也可运行 `python fish_audio_tester.py`。

### 打包为独立 Windows `.exe`

```powershell
pip install -r requirements.txt
.\build_exe.ps1
```

打包完成后，直接双击 `dist\FishAudioStudio\FishAudioStudio.exe` 即可运行。

### 配置 API Key

1. 前往 [Fish Audio 控制台](https://fish.audio/zh-CN/app/) 获取 API Key。
2. 启动后在左侧「⚙️ 设置与日志」中填入 API Key 并保存（默认勾选「记住 Key」，自动保存至本地配置），或提前配置环境变量：

```powershell
$env:FISH_API_KEY="你的_API_Key"
python fish_studio.py
```

---

## 使用指南

### 1. 多角色剧本编写规范

```text
# 以 # 开头的行为注释，会被自动忽略
小明：早安！(happy) 你昨天说的那个新点子，我觉得特别有意思。
12:30 我们在会议室细聊一下吧。
小红：真的吗？(excited) 那我们今天下午就一起把原型做出来！
\注意：这行虽然包含冒号，但行首加了反斜杠，会作为小红的续行台词。
```

- **原生多角色**：需选择支持多角色的模型（`s3-pro-free` / `s3-pro` / `s2.1-pro` / `s2-pro` / `drama-3`，`s1` 不支持）。
- **分段逐句合成并合并**：逐句调用单人合成并在本地无缝拼接（支持 `mp3` 和 `wav` 格式），适合长剧本配音。

### 2. 快捷键一览

| 快捷键 | 作用 |
| --- | --- |
| `Ctrl + Enter` | 立即触发「生成语音」 |
| `Space`（空格） | 非输入焦点下暂停 / 继续播放当前音频 |
| `Enter`（回车） | 在音色库搜索框中直接发起查询 |
| 点击底部波形 | 精准跳转到音频对应播放位置 |

---

## 项目结构

```text
fish-audio/
├── fish_studio.py                # 桌面工作站启动入口（WebView2 / 独立 App 窗口）
├── fish_audio_tester.py          # 经典轻量化 Tkinter 入口
├── build_exe.ps1                 # Windows 独立 .exe 打包脚本
├── requirements.txt              # 可选依赖（pywebview / pyinstaller）
├── README.md                     # 项目说明文档
└── fish_audio_app/
    ├── constants.py              # API 地址、模型列表、情绪标签与默认参数
    ├── api_client.py             # Fish Audio REST API 客户端（JSON + MessagePack）
    ├── msgpack_lite.py           # 零依赖纯 Python MessagePack 编码器
    ├── script_parser.py          # 多角色剧本解析与校验
    ├── audio_utils.py            # WAV/MP3 时长解析与分段拼接
    ├── config_store.py           # 本地配置持久化与剧本工程导入导出
    ├── web_server.py             # 桌面工作站本地 API 服务
    ├── web_ui/                   # 现代音频工作站前端（HTML / CSS / JS）
    ├── audio_player.py           # 跨平台本地播放后端（经典版使用）
    └── app.py                    # 经典 Tkinter 界面实现
```

---

## 常见问题

- **返回 HTTP 402 错误？**  
  表示账户余额不足，可充值或将顶部模型切换为免费模型（如 `s3-pro-free`、`s2.1-pro-free`）。
- **本地配置文件保存在哪里？**  
  默认保存在当前用户主目录下的 `~/.fish_audio_tester.json`（Windows 下为 `C:\Users\<用户名>\.fish_audio_tester.json`）。如不希望在本地保存 API Key，在设置页取消勾选「记住 API Key」后保存即可。
