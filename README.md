# EchoLearn

> **本地优先 + AI 增强的英语精听与默写桌面应用**：下载 B 站视频 → 自动生成双语字幕 → 逐句精听默写 → 生词收录复习，数据全程本地，AI 智能翻译校对。

[![license](https://img.shields.io/badge/license-MIT-blue?style=flat-square)](LICENSE)
[![platform](https://img.shields.io/badge/platform-Windows%20%2F%20macOS-blue?style=flat-square)]()
[![release](https://img.shields.io/badge/release-deps--v1.0.0-brightgreen?style=flat-square)](https://github.com/Captain-Huamu/Echolearn/releases)
[![backend](https://img.shields.io/badge/backend-FastAPI%20%2B%20SQLite-blue?style=flat-square)]()

把「看 B 站视频」变成「练英语听力」：**下载 → 出字幕 → 精听 → 默写 → 收词 → 复习**，每一步都在本地完成。数据、密钥、学习记录全部留在你自己的电脑里，不上传任何服务器。

---

## 📸 界面预览

| 素材库 · 按专辑归类 | 按 UP 主批量下载 |
|---|---|
| 视频自动按专辑归档 | 粘贴 UP 主空间链接，一键拉取整页投稿 |
| ![素材库](docs/screenshots/library.png) | ![批量下载](docs/screenshots/download-batch.png) |

| 字幕生成 · 三种引擎 | 精听 · 拆分细听 |
|---|---|
| OCR / Whisper / AI 翻译，自动对齐 | 长句拆成段落，逐段反复听 |
| ![字幕生成](docs/screenshots/processed-video.png) | ![拆分细听](docs/screenshots/dictation-split.png) |

| 生词本 · 截图导入 + 百词斩 | 词汇分析 · 易混淆 / 词义相近 |
|---|---|
| 拍单词表即导入，720 词一屏浏览 | 自动拎出拼写相近、词义相近 |
| ![生词本](docs/screenshots/vocabulary.png) | ![词汇分析](docs/screenshots/vocab-analysis.png) |

| 间隔复习 · 一键跳回原句 |
|---|
| 每张卡片带出处，点一下回到原视频那句话 |
| ![复习](docs/screenshots/review.png) |

---

## ✨ 核心功能

### 🎬 素材下载
- 粘贴 **B 站链接 / BV 号 / b23.tv 短链**，解析后选**分 P 与清晰度（360P/480P/720P/最佳）**
- **按 UP 主批量下载**：粘贴空间链接，一次拉取整页投稿（最多 100 个，串行下载、断点续传）
- 下载后**自动按 UP 主归类成专辑**

### 📝 字幕生成（三种引擎，自动对齐）
| 引擎 | 说明 |
|---|---|
| 🖼️ **OCR 识别烧录字幕** | PaddleOCR 本地识别画面硬字幕，免费离线 |
| 🎙️ **Whisper AI 听写** | faster-whisper 本地转写英文音频，无需联网 |
| 🌐 **AI 翻译 / 校对** | 大模型翻译并校对，修正听写错误 |

### 🎧 精听 & ✍️ 默写
- **拆分细听**：长句拆成段落，逐段反复听，仍按整句提交
- **变速精听**：0.5x~2x、句间停顿、自动循环、字幕同步高亮
- **默写**：整句 / 填空 / 首字母提示 / 只练错题，自动逐词打分

### 📚 生词本
- **截图导入**：拍下单词表，PaddleOCR 自动识别批量建卡
- **双击查词**：字幕里双击任意词，AI 生成音标、释义、例句
- **百词斩 720 词**：一屏浏览，词义、例句、出处一键展开
- **词汇分析**：自动拎出拼写相近、词义相近、易混淆词，举一反三
- 导出 **CSV / Anki**

### 🔁 间隔复习
- 基于 **SRS 遗忘曲线**，按时推送该复习的词
- 错词 / 错句分类，拼写错误 vs 没听出来分别追踪
- **一键跳回原句**：每张卡片带出处，点一下回到原视频重听语境

### 🔤 大模型能力（可选）
- 默认 **DeepSeek**，也支持任意 OpenAI 兼容接口
- **不填 Key 也能用**：下载、OCR、Whisper 听写、默写、复习均离线

---

## 🔌 不用 AI 也能用：离线功能全清单

**不填任何大模型 API Key，EchoLearn 依然是一个完整可用的听力训练工具**——核心链路全部本地运行，零联网、零费用、零隐私顾虑。

| 功能 | 说明 | 引擎 |
|------|------|------|
| 素材下载 | B 站视频 / 分 P / 清晰度 / UP 主批量下载 | yt-dlp |
| 字幕 · OCR | 识别画面里的烧录字幕 | PaddleOCR（本地） |
| 字幕 · 听写 | 英文音频转文字 | faster-whisper（本地） |
| 精听 | 逐句循环、变速、分段反复、字幕高亮 | — |
| 默写 | 整句 / 填空 / 首字母提示 / 逐词打分 | — |
| 生词本 | 收录、浏览、**截图批量导入** | PaddleOCR（本地） |
| 间隔复习 | SRS 遗忘曲线按时推送 | — |
| 学习统计 | 练习句数 / 时长 / 打卡 | — |

**只有这些功能才需要大模型 API Key**（DeepSeek / 任意 OpenAI 兼容接口，可选）：

| 功能 | 说明 |
|------|------|
| AI 翻译 / 校对字幕 | 英文听写 → 中文翻译 + 修正 |
| AI 语义断句 | 按语义切分长句（有本地启发式兜底） |
| 查词 AI 释义 | 音标 + 释义 + 例句 + 场景归类 |
| 词汇分析 | 词组聚类、场景造句、词义辨析 |

> 一句话：**下载 → 出字幕 → 精听 → 默写 → 收词 → 复习**，这条核心链路不依赖任何 AI 服务，离线即可闭环。

> ⚠️ **关于准确度（如实说明）**：本地 Whisper 听写与 PaddleOCR 识别会存在**一定错误率**——口音重、语速快、画面字幕模糊时更容易出错。**大模型 AI 的作用正是提升准确度**：AI 翻译 / 校对、语义断句、纠错，能把本地结果修正得更准。填了 Key，字幕和释义更精准；不填也能用，只是需要自己留意个别识别错误。

---

## 🚀 快速开始

### 方式一：依赖包安装（推荐，断网可用）
1. 下载**源码**（Code → Download ZIP）并解压
2. 从 **Releases** 下载 `EchoLearn-deps-win64.zip`（约 1.3GB）和 `.sha256` 文件，放进解压出的文件夹
3. 双击 **`一键安装.bat`**：校验 SHA-256 → 本地解压（不联网、不写系统、装进项目 `tools\`）
4. 双击 **`EchoLearn.bat`** 启动——**安装完即完整可用，首次听写/OCR 无需再下载模型**

### 方式二：在线安装
1. 下载源码并解压
2. 双击 **`一键安装.bat`**，菜单选 **官方源** 或 **镜像源**（国内推荐镜像）
3. 双击 **`EchoLearn.bat`** 启动

### 方式三：macOS / Linux
1. 下载源码并解压
2. 终端运行安装（自动用 brew 装 python@3.11 / node / ffmpeg）：
   ```bash
   bash scripts/setup.sh
   ```
3. 双击 **`EchoLearn.command`**（或终端运行 `./EchoLearn.command`）启动

> macOS 目前为**源码运行方式**（不提供离线依赖包），首次使用 Whisper/OCR 会从快线镜像下载模型。

---

## ❓ 常见问题

<details><summary><b>会不会影响我电脑上已有的 Python / Node？</b></summary>
不会。全部便携环境装在项目 `tools\` 目录下，不写系统 PATH、不写注册表，卸载 = 删文件夹。</details>

<details><summary><b>我的学习数据、API Key 会传到网上吗？</b></summary>
不会。数据与密钥仅存本地 `data\`；后端只监听 `127.0.0.1`，随机 token 鉴权。</details>

<details><summary><b>不填大模型 Key 能用吗？</b></summary>
能。下载、OCR、Whisper 听写、默写、复习全部离线；仅「AI 翻译/校对/查词」需要 Key。</details>

<details><summary><b>下载的视频能二创/再发布吗？</b></summary>
仅供个人学习，请只下载你有权使用的内容。</details>

---

## 🛡️ 安全与隐私
- **本地优先**：数据与密钥仅存本地，仓库不含任何密钥或用户数据
- **接口安全**：后端仅监听本机回环地址，随机 token 鉴权 + WebSocket 同源校验
- **打包安全**：白名单复制 + 路径/内容双重扫描，剔除本机路径与敏感文件

## 🧱 技术栈
| 层 | 技术 |
|---|---|
| 桌面端 | Electron + Vite + React 18 + TypeScript |
| 后端 | Python 3.11 + FastAPI + SQLite + Alembic |
| 语音识别 | faster-whisper（本地 CPU） |
| 文字识别 | PaddleOCR 3.x |
| 视频下载 | yt-dlp |
| 大模型 | DeepSeek / OpenAI 兼容接口 |

## ⚖️ 合规说明
下载功能仅供个人学习，请遵守平台条款与版权规定。第三方组件许可证见 `licenses\` 目录。
