# EchoLearn 架构说明

## 总体架构

```
┌─────────────────────────────────────────────┐
│ Electron 主进程 (apps/desktop/electron/)     │
│  ├─ 开发：拉起 apps/server/.venv 的 uvicorn  │
│  ├─ 生产：拉起 resources/backend/ 下的       │
│  │        echolearn-server.exe（PyInstaller）│
│  ├─ 轮询 /health 就绪后创建窗口              │
│  └─ 退出时杀掉后端进程树                     │
│                                             │
│  渲染进程 (React SPA, TS strict)             │
│  ├─ src/app/       路由(HashRouter) + 主布局 │
│  ├─ src/features/  功能模块（一功能一目录）  │
│  ├─ src/lib/api/   统一 API 客户端（fetch）  │
│  ├─ src/stores/    Zustand（persist→localStorage）
│  └─ src/components/ 通用组件（ui/ 为 shadcn 风格）
└──────────────┬──────────────────────────────┘
               │ HTTP + WebSocket（127.0.0.1:8765）
┌──────────────▼──────────────────────────────┐
│ FastAPI 后端 (apps/server/)                  │
│  ├─ app/api/       路由层（校验 + 调用下层） │
│  ├─ app/services/  业务逻辑（插件化注册表）  │
│  ├─ app/tasks/     内存任务管理器 + WS 推送  │
│  ├─ app/models/    SQLAlchemy 2.0 模型       │
│  ├─ app/schemas/   Pydantic 模型             │
│  └─ app/core/      配置 / 日志 / 路径 / ffmpeg│
│                                             │
│  SQLite: data/echolearn.db（Alembic 迁移）   │
└─────────────────────────────────────────────┘
```

## 关键约定

1. **插件化注册表**：Downloader / ASRProvider / LLMProvider / SubtitleParser 均为「抽象基类 + 注册表 + 配置选择」。
2. **耗时操作皆任务**：返回 task_id，前端经 WebSocket `/ws/tasks` 或轮询 `/tasks/{id}` 获取进度（percent + stage + logs）。
3. **前后端分离**：前端只走 `src/lib/api/`，不直接操作文件或数据库。
4. **数据模型**：8+ 张表（`app/models/`），Segment 是所有字幕轨对齐的基准时间轴。
5. **合规**：下载仅供个人学习，界面提示「请仅下载你有权使用的内容」。

---

## 扩展指南

### 新增一个下载平台（如 YouTube）

1. 在 `app/services/downloader/` 新建 `youtube.py`，继承 `BaseDownloader`（`base.py`）：
   - 实现 `can_handle(url)`（判断域名/ID 格式）、`fetch_info(url, cookies_path)`（返回 `VideoInfo`）、`download(url, options, progress_cb)`（返回 `dict` 含 file_path/subtitle_files/title/duration/cover_url）；
   - 文件末尾调用 `register_downloader(YoutubeDownloader())`。
2. 在 `app/main.py` 的注册区 `import` 该模块（`from app.services.downloader import youtube as _yt  # noqa: F401`）。
3. 无需改前端：`/videos/fetch-info` 与 `/videos/download` 自动经 `find_downloader` 路由到新平台。
4. 在 `apps/server/tests/` 加解析/can_handle 的单测。

### 新增一个 ASR 引擎

1. 在 `app/services/asr/` 新建文件，继承 `BaseASRProvider`，实现 `transcribe(audio_path, language, model, progress_cb)` 返回 `list[ASRSegment]`（带词级时间戳 `ASRWord`）。
2. 文件末尾 `register_asr_provider(...)`，并在 `main.py` 注册区 import。
3. 若需配置项，在 `services/settings_service.py` 的 `SETTING_SCHEMA` 加 `asr.xxx` 键，设置页自动可读写。
4. 在 `transcribe_service._create_provider` 的工厂分支中加入新引擎名。

### 新增一个 LLM 服务

1. 在 `app/services/llm/` 新建文件，继承 `BaseLLMProvider`，实现 `chat(messages, temperature, json_mode)` 返回 `LLMResponse`（含 token 用量）。
2. `register_llm_provider(...)` + `main.py` import；在 `openai_compatible.create_default_provider` 类似位置加工厂分支。
3. 提示词模板放 `app/services/llm/prompts/*.md`，用 `prompt_loader.render_prompt(name, **vars)` 渲染（模板中字面花括号写 `{{ }}`）。

### 新增一个字幕解析器

1. 在 `app/services/subtitle/parser.py` 新增类继承 `BaseSubtitleParser`：设置 `extensions`、实现 `sniff(content)`（内容嗅探）与 `parse(content)`（返回 `[{start,end,text},...]`，可选 words/notes/confidence 透传字段）。
2. 加入 `_PARSERS` 列表（或 `register_parser(...)`）。
3. 在 `tests/test_parser.py` 加小样例字符串测试。

### 新增一个前端功能模块

1. `src/features/<模块名>/` 目录：页面组件 + 模块内组件。
2. API 调用封装到 `src/lib/api/<模块名>.ts`（统一走 `request()`，错误会带友好提示）。
3. 需要全局状态时建 `src/stores/<模块名>.ts`（Zustand；需持久化用 `persist` 中间件）。
4. 路由注册到 `src/app/router.tsx`；左侧导航项加到 `src/app/layout/AppLayout.tsx` 的 `NAV_ITEMS`。
5. 共享 UI 组件放 `src/components/ui/`（shadcn 风格，已有 button/input/dialog/badge/progress）。
6. 耗时操作对接任务中心：后端返回 task_id 后，前端 `useTasksStore` 的 WebSocket 会自动收到进度推送。
