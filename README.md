# EchoLearn 英语听写学习器

**用视频练英语精听与听写的桌面工具**：把 B 站视频或本地视频变成一句句的练习——逐句循环、可慢速复读地**精听**，听懂再**默写**，自动生成字幕、AI 查词、按遗忘曲线复习生词。

数据全部存在你自己的电脑上，本地运行，不上传云端；**调用大模型时，相关字幕/词句文本会发送给你选择的 AI 服务商**（DeepSeek 等），其余数据不上传。

## 核心功能

- **精听**：逐句循环播放、可调慢速、长句可再拆分反复听，练到听懂每个词
- **默写比对**：听懂后输入听到的内容，系统自动比对打分，写错的自动进生词本
- **字幕自动生成**：B 站字幕 / 内嵌字幕 / OCR 烧录字幕 / Whisper AI 听写，多轨随意切换
- **AI 生词本**：双击任意单词查词（词性 + 含义 + 例句），按 SM-2 遗忘曲线安排复习
- **截图导入单词表**：把单词表截图（课本 / PDF / 笔记 / 词典页）丢进去，OCR 自动识别成词条，可 AI 校验，确认后导入生词本
- **划句翻译**：播放器里划选句子即时翻译，附句型 / 结构 / 难点解析
- **背景播放**：桌面置顶小窗自动连播素材库视频，营造英语浸泡环境，统计浸泡时长
- **批量下载**：B 站单个 / 分 P / 整页 UP 主投稿批量下载，自动按 UP 主归类专辑

## 快速开始（第一次使用）

> 前两步只需做一次；以后每次直接「第 3 步」启动即可。

### 第 1 步：下载项目 + 依赖包（两个文件）

1. **项目源码**：GitHub 页面点绿色 **「Code」→「Download ZIP」**，解压到任意目录（或 `git clone https://github.com/Captain-Huamu/Echolearn.git`）。
2. **依赖包**：点 **「Releases」**（右侧发布页），下载 **`EchoLearn-deps-win64.zip`**，把它**放进刚解压出来的项目文件夹里**（和 `一键安装.bat` 同一层）。

> 依赖包里已经装好了：便携 Python 3.11、Node.js、ffmpeg、全部前后端依赖包，以及 Whisper 听写模型和 PaddleOCR 识别模型——**电脑上什么都不用装**。

### 第 2 步：一键安装（本地解压，不联网）

双击项目根目录的 **`一键安装.bat`**，会先问下载来源，**二选一**：

- **1. 官方源**（python.org / nodejs.org / gyan.dev / PyPI / npm）——适合国际网络快的环境
- **2. 镜像源**（华为云 / npmmirror / 阿里云，公开 CDN）——国内快线，默认推荐

> 关掉窗口 = 取消安装，什么都没装；下次再打开会重新问，可换选。中途退出留下的半截下载也会自动清零。
>
> - ✅ 文件夹里有依赖包 → **先校验 SHA-256（校验文件与依赖包一同下载），再本地解压安装**（不联网、不碰镜像、全装进项目的 `tools\` 目录，不写系统、不影响其它软件）。**依赖包损坏时安装器会提示重新下载，绝不偷偷联网**
> - ⬇️ 没有依赖包 → 按你选的来源自动下载便携环境（下载失败会提示手动安装命令）

> **macOS / Linux**：`bash scripts/setup.sh`（自动用 brew/apt 装缺失工具，这是那里的惯例）。

### 第 3 步：启动

双击项目根目录的 **`启动 EchoLearn.bat`**（首次会自动构建一次界面，之后直接开窗口）。

### 第 4 步：填大模型 API Key

打开 App 内的 **「设置」** 页，填一个 **DeepSeek API Key**（到 [platform.deepseek.com](https://platform.deepseek.com) 注册获取）。

填完即可用 AI 翻译、双击查词、AI 语义断句；**不填也能用**本地 Whisper 听写和基础功能。

> 想用别的模型？设置里切换「OpenAI / 任意 OpenAI 兼容接口」，只填 API Key 即可。

### 第 5 步：开始练听写

1. 左侧 **「添加素材」** → 粘贴 B 站链接（或导入本地视频文件）
2. 等字幕自动生成（详情页可手动点 OCR / Whisper 听写 / AI 翻译）
3. 打开视频 → 点 **「开始听写」** → 逐句精听 + 默写（可循环、慢速、分段反复听）

> 💡 **第一次用，想先走一遍流程？** 推荐拿 B 站 UP 主 **「TED精选演讲」**（TED 双语演讲，很适合练听写）练手：
> 打开「添加素材 → 批量下载」，粘贴下面的空间链接，就能看到 TA 的投稿列表——走到这一步即可，先不用真点下载。
>
> `https://space.bilibili.com/405054588`

## 常用操作

- **下载视频**：添加素材 → 粘贴 B 站链接 → 选清晰度/分 P → 下载（批量下载支持多行链接或整页 UP 主投稿）
- **生成字幕**：视频详情页「字幕摘取」面板，按需执行 OCR（烧录字幕）、Whisper 听写、AI 翻译
- **精听 + 默写**：播放器点「开始听写」，逐句循环、可慢速复读地精听，听懂再默写，错的进生词本
- **查词**：播放器里单击单词查词、双击句子重播该句；生词本点「出处」跳回原句
- **导入单词表**：生词本点「导入图片」，上传单词表截图，OCR 自动识别成词条（可勾「AI 识别」处理任意布局），确认后导入
- **背景播放**：素材库左侧「背景播放」，桌面置顶小窗连播视频，营造浸泡环境
- **B 站高清/会员字幕**：设置页上传 cookies.txt，或点「扫码登录」用 B 站 App 扫码自动保存
- **任务停止**：右下角任务中心可停止运行中的任务（停止会回滚到下载/处理前的状态，不留半截）

## 配置

- **大模型 API Key**：设置页填写，改完自动保存
- **B 站 cookies**：设置页上传 `cookies.txt` 或扫码登录（避免 412 风控、拿高清字幕）
- **端口 / 高级配置**：一般不用改。端口优先级 `data/config.json` 的 `port` → 环境变量 `ECHOLEARN_PORT` → 默认 `8765`
- 数据目录：`data/`（视频、字幕、数据库、日志都在这里，换电脑时整个拷贝即可迁移）

## 安全说明

- **数据本地存储**：视频、字幕、数据库、生词都存你电脑的 `data/` 目录，不上传云端（调用大模型时，相关字幕/词句文本会发送给你选择的 AI 服务商）。
- **本机回环监听**：桌面应用只监听本机 `127.0.0.1`，不对公网或局域网开放端口。
- **会话令牌鉴权**：每次启动随机生成一个会话令牌，后端校验所有接口，防止本机其它程序或网页越权读取你的数据。
- **密钥与日志保护**：API Key 存在本地配置（已加入 .gitignore，不会进 GitHub 仓库）；日志自动脱敏，不记录密钥。

## 合规说明

下载功能仅用于个人学习，请只下载你有权使用的内容；不做批量爬取，不绕过付费限制。

---

## 开发者文档（想改代码或二次开发再看）

### 技术栈

| 层 | 技术 |
|---|---|
| 桌面框架 | Electron + Vite + React 18 + TypeScript（strict） |
| UI | TailwindCSS + shadcn/ui 风格组件 + lucide-react |
| 后端 | Python 3.11 + FastAPI（Electron 子进程，默认 127.0.0.1:8765） |
| 数据库 | SQLite + SQLAlchemy 2.0 + Alembic |
| 视频下载 | yt-dlp（B 站 BV/链接/短链/分P/清晰度/cookies） |
| 字幕摘录 | ffmpeg 提取内嵌字幕 + PaddleOCR 3.x 识别烧录字幕 |
| 语音识别 | faster-whisper（无 GPU 默认 CPU + small 模型；依赖包安装时模型已内置，无需下载） |
| 大模型 | 默认 DeepSeek，OpenAI 兼容接口（官方 OpenAI / Moonshot / 中转均可） |

### 开发运行

```bash
cd apps/desktop
npm run dev           # Vite 前端 + Electron（自动拉起后端）
npm run dev:web       # 仅浏览器模式（另开终端 npm run dev:backend）
npm run build         # 前端构建 dist/
npx electron .        # 便携模式启动
```

后端也可独立启动：

```bash
cd apps/server
./.venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload --no-access-log
```

### 数据库迁移

```bash
cd apps/server
./.venv/Scripts/python -m alembic revision --autogenerate -m "描述"
./.venv/Scripts/python -m alembic upgrade head
```

数据库文件为 `data/echolearn.db`（`data/` 已加入 .gitignore）。当前 12 张表：videos、subtitle_tracks、segments、segment_texts、dictation_attempts、review_cards、vocabulary_words、app_settings、albums、immersion_logs、vocabulary_books、vocabulary_book_words。

### 后端测试

```bash
cd apps/server && ./.venv/Scripts/python -m pytest tests/ -q
```

### 配置项说明

- `apps/server/.env`（参考 `.env.example`）：`ECHOLEARN_PORT` / `ECHOLEARN_WHISPER_*` / `ECHOLEARN_LLM_*` 等环境变量
- `data/config.json`：用户级配置（如 `{"port": 8876}`），优先级高于环境变量
- 桌面应用固定监听本机回环 `127.0.0.1`，不对公网暴露

### 路径存储约定

DB 中的文件路径（videos.file_path / audio_path / cover、subtitle_tracks.file_path）一律存**相对 data 目录的路径**（如 `videos/1/subs/asr_en.json`），读写边界统一走 `app/core/paths.py` 的 `to_rel`/`to_abs`——项目目录整体迁移后数据零改动。
