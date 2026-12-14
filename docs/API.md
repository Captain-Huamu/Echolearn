# EchoLearn API 文档

后端默认监听 `http://127.0.0.1:8765`。交互式文档（Swagger UI）：`http://127.0.0.1:8765/docs`。

## 健康检查

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 返回 `{"status":"ok","version":"0.1.0"}`，Electron 主进程轮询此接口 |

## 后台任务

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/tasks` | 全部任务列表（按创建时间倒序） |
| GET | `/tasks/{task_id}` | 单个任务状态（404 表示不存在） |
| POST | `/tasks/demo` | 创建演示任务（5 秒模拟进度），返回 `{"task_id":"..."}` |
| WS | `/ws/tasks` | 连接后先收 `{type:"snapshot",tasks:[...]}`，之后实时收 `{type:"task_update",task:{...}}` |

任务对象字段：`id / title / status(pending|running|succeeded|failed) / percent / stage / logs[] / error / created_at / finished_at`。

## 素材库（阶段 2 新增）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/videos/fetch-info` | B 站元信息预览。Body: `{url, cookies_path?}` → 标题/时长/封面/分P列表/清晰度/可用字幕/notice |
| POST | `/videos/download` | 创建 B 站下载任务（含后处理流水线）。Body: `{url, part_index=1, quality="", cookies_path?}` → `{task_id, video_id}` |
| POST | `/videos/import-local` | 本地导入。Body: `{file_path, copy=true}`（copy=false 为引用原路径）→ `{video_id, task_id}`（后处理任务） |
| GET | `/videos` | 视频列表：含 `track_flags{original,cc,ocr,asr,ai_translate}`、`cover_url`（/media 路径） |
| GET | `/videos/{id}` | 视频详情：`tracks[]`（kind/language/source）、file_path、audio_path |
| GET | `/videos/{id}/file` | 视频文件流（引用模式文件在 data/ 之外，走接口） |
| DELETE | `/videos/{id}` | 删除记录并清理 data/videos/{id}/（引用模式原文件不删） |
| POST | `/videos/{id}/reocr` | 重新执行 OCR（后台任务）→ `{task_id}` |

## 字幕对齐与导出（阶段 3 新增）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/videos/{id}/align` | 字幕对齐（后台任务）：基准轨（en_original > en_asr > 其他）生成 Segment，各轨按时间重叠对齐 → `{task_id}` |
| GET | `/videos/{id}/segments` | 对齐片段列表：`[{index, start, end, texts: {kind: text}}]` |
| POST | `/videos/{id}/export` | 导出字幕。Body: `{kinds:["en_original","zh_original"], format:"srt"|"vtt", mode:"merged"|"separate"}` → `{files, downloads}`（downloads 为 /media/exports/ 路径） |

## 设置与 AI 听写（阶段 4 新增）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/settings` | 全部设置项有效值 + schema + 可选 ASR 引擎列表 |
| PUT | `/settings` | 更新设置。Body: `{values: {"asr.provider":"faster-whisper", ...}}`（写入 AppSetting 表） |
| POST | `/videos/{id}/transcribe` | AI 听写转写（后台任务）。Body: `{provider="", model="", language="en"}` → `{task_id}`。产出 en_asr 轨（词级时间戳写 SegmentText.words_json）；无 en_original 时自动以 ASR 为基准重新对齐 |

设置项 key：`asr.provider`（faster-whisper/openai-whisper）、`asr.model`（tiny/base/small/medium/large-v3）、`asr.device`、`asr.compute_type`、`asr.base_url`/`asr.api_key`/`asr.cloud_model`（云端）、`asr.hf_endpoint`、`llm.base_url`/`llm.api_key`/`llm.model`。

## AI 翻译（阶段 5 新增）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/videos/{id}/translate` | AI 翻译字幕（后台任务）。Body: `{direction:"auto"\|"zh2en"\|"en2zh"}` → `{task_id}`。产出 en_ai_translate（有中文轨时校对英文）或 zh_ai_translate（无中文轨时英译中），notes 写入 SegmentText.notes |

翻译策略：25 句/批 + 前后 3 句上下文；强制 JSON `[{index,text,notes}]`；校验失败带纠错提示重试一次；token 用量累计到 AppSetting `llm.total_tokens`。提示词模板在 `apps/server/app/services/llm/prompts/` 可自行修改。

`GET /videos/{id}/segments` 响应新增 `notes: {kind: notes}` 字段。

## 听写练习（阶段 6 新增）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/dictation/submit` | 提交听写。Body: `{segment_id, user_input, reference_track, replay_count, hint_count, duration_ms, uk_us=true}` → `{attempt_id, score, diff[], reference}`；diff 标记 correct/spelling/wrong/missing/extra |
| GET | `/dictation/wrong-segments?video_id=&threshold=80` | 每句最近一次得分 < 阈值的片段 id（只练错题） |
| GET | `/dictation/reference-kinds?video_id=` | 可用参考答案轨（en_original > en_asr > en_ai_translate） |
| POST | `/vocabulary` | 错词加入生词本。Body: `{word, context_segment_id?}` |
| POST | `/review/cards` | 句子加入复习卡（SM-2 默认值）。Body: `{segment_id}` |

评分公式：`(correct + spelling×0.5 − extra×0.5) / 参考词数 × 100 − 超额重播×2 − 提示×5`，参数在 `services/dictation/score.py` 的 SCORING_CONFIG。

`GET /videos/{id}/segments` 响应自阶段 6 起含片段 `id`（听写提交需要）。

## 复习与生词本（阶段 7 新增）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/review/due` | 今日待复习卡（due_at<=now）：句子卡（含片段文本/视频信息）+ 单词卡（含释义） |
| POST | `/review/{card_id}/answer` | 复习答题。Body: `{score}`（映射 quality）或 `{quality:0~5}` → SM-2 更新后的卡片 |
| GET | `/vocabulary?q=&tag=` | 生词列表：搜索/标签过滤，含音标/释义/出处例句/掌握程度（新词/学习中/熟练） |
| PUT | `/vocabulary/{id}` | 更新标签。Body: `{tags: [...]}` |
| DELETE | `/vocabulary/{id}` | 删除生词（关联复习卡一并删除） |
| POST | `/vocabulary/lookup` | 双击查词。Body: `{word, context_segment_id?}` → 音标/释义（生词本缓存优先，未命中调 LLM 并缓存；未配置 api_key 报 400） |
| GET | `/vocabulary/export?format=csv\|anki` | 导出生词本文件下载 |

联动：听写提交得分 <80 自动建/重置句子复习卡（新建当天到期）；加生词自动建单词卡。SM-2 实现在 `services/srs/sm2.py`。

## 统计与备份（阶段 8 新增）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/stats/overview?days=90` | 统计总览：`trend[]`（每日句数/分钟/平均分，补零）、`streak_days`（连续打卡）、`today`（进度 vs 目标）、`top_wrong_words`（top10）、合计 |
| POST | `/backup/export?include_media=false` | data/ 打 zip（数据库/字幕/配置/exports；不含 models/logs；可选含视频音频）→ `{file, download}`（/media/backups/ 路径） |
| POST | `/backup/import` | 上传 zip 恢复（multipart 字段 `file`）；恢复前自动备份当前数据库到 data/backups/pre_restore_*.db；拒绝路径穿越 |

每日目标设置项：`goal.daily_sentences`（默认 20）、`goal.daily_minutes`（默认 15），经 `PUT /settings` 修改。

## 静态资源

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/media/...` | data/ 目录静态映射，如 `/media/videos/1/cover.jpg` |

## 字幕轨 kind 约定

`zh_original`（中文原字幕）、`en_original`（英文原字幕）、`en_asr`（AI 听写，阶段 4）、
`en_ai_translate`（AI 翻译，阶段 5）、`zh_ocr` / `en_ocr`（OCR 烧录字幕）。
`source` 标注来源：`cc`（平台 CC）、`embedded`（内嵌字幕轨）、`ocr`、`whisper`、`llm`。
