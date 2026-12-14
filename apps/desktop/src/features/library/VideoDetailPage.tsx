/** 视频详情页：信息 + 字幕轨列表 + 操作按钮。 */

import { ArrowLeft, Loader2, PenLine, Play } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { API_BASE } from "@/lib/api/client";
import { alignVideo } from "@/lib/api/subtitles";
import { fetchVideo, reocrVideo, transcribeVideo, translateVideo } from "@/lib/api/videos";
import { sourceBadge } from "@/features/player/SubtitleList";
import { useTasksStore } from "@/stores/tasks";
import { toast } from "@/stores/toast";
import type { VideoDetail } from "@/types/video";
import { formatDuration } from "./AddVideoDialog";
import { SubtitleExtractionPanel } from "./SubtitleExtractionPanel";

/** 字幕轨 kind → 中文名 */
const KIND_LABELS: Record<string, string> = {
  zh_original: "中文字幕（原始）",
  en_original: "英文字幕（原始）",
  en_asr: "AI 听写英文",
  en_ai_translate: "AI 翻译版",
  zh_ocr: "中文字幕（OCR）",
  en_ocr: "英文字幕（OCR）",
};

/** 断句方式 + 校对分支 → 展示名。 */
function alignLabel(mode: string, correctionMode?: string): string {
  if (mode !== "llm") return "启发式";
  return correctionMode === "ocr" ? "AI 语义（精校准）" : "AI 语义（微校准）";
}

export function VideoDetailPage() {
  const { id } = useParams<{ id: string }>();
  const videoId = Number(id);
  const [video, setVideo] = useState<VideoDetail | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setVideo(await fetchVideo(videoId));
      setError("");
    } catch (err) {
      setError((err as Error).message);
    }
  }, [videoId]);

  useEffect(() => {
    load();
  }, [load]);

  const handleReocr = async () => {
    try {
      await reocrVideo(videoId);
      toast.info("OCR 任务已创建，进度见右下角任务中心");
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  /** 生成 AI 听写字幕：发起任务，监听任务中心 WebSocket 状态，完成后刷新字幕轨。 */
  const tasks = useTasksStore((s) => s.tasks);
  const [asrTaskId, setAsrTaskId] = useState<string | null>(null);
  const [translateTaskId, setTranslateTaskId] = useState<string | null>(null);

  const handleTranscribe = async () => {
    try {
      const { task_id } = await transcribeVideo(videoId);
      setAsrTaskId(task_id);
      toast.info("转写任务已创建（首次使用需下载模型），进度见任务中心");
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  /** 生成 AI 翻译字幕。 */
  const handleTranslate = async () => {
    try {
      const { task_id } = await translateVideo(videoId);
      setTranslateTaskId(task_id);
      toast.info("翻译任务已创建，进度见任务中心");
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  /** 重新断句（heuristic / llm），llm 时可选校对分支（微校准 / 精校准）。 */
  const [aligning, setAligning] = useState<string | null>(null);
  const [semanticMenuOpen, setSemanticMenuOpen] = useState(false);
  const handleAlign = async (
    mode: "heuristic" | "llm",
    correctionMode: "llm" | "ocr" | "none" = "llm"
  ) => {
    const before = video?.segment_count ?? 0;
    try {
      const { task_id } = await alignVideo(videoId, mode, correctionMode);
      setAligning(task_id);
      setSemanticMenuOpen(false);
      toast.info(`断句任务已创建（${alignLabel(mode, correctionMode)}），进度见任务中心`);
      // 复用任务监听：完成后显示前后对比
      setPendingAlign({ taskId: task_id, before, mode, correctionMode });
    } catch (err) {
      toast.error((err as Error).message);
    }
  };
  const [pendingAlign, setPendingAlign] = useState<{
    taskId: string; before: number; mode: string; correctionMode: string;
  } | null>(null);

  // 断句任务完成监听（显示前后句数对比；AI 降级启发式时明确告知原因）
  useEffect(() => {
    if (!pendingAlign) return;
    const t = tasks.find((x) => x.id === pendingAlign.taskId);
    if (t?.status === "succeeded") {
      const fallbackReason = t.metadata?.fallback_reason as string | undefined;
      if (pendingAlign.mode === "llm" && t.metadata?.fallback === "heuristic") {
        toast.warning(`AI 断句失败，已降级启发式（${fallbackReason ?? "原因未知"}）`);
        load();
      } else {
        load().then(() => {
          toast.info(`断句完成（${alignLabel(pendingAlign.mode, pendingAlign.correctionMode)}）：${pendingAlign.before} 句 → 完成`);
        });
      }
      setPendingAlign(null);
      setAligning(null);
    } else if (t?.status === "failed") {
      toast.error(`断句失败：${t.error ?? "未知错误"}`);
      setPendingAlign(null);
      setAligning(null);
    }
  }, [tasks, pendingAlign, load]);

  // 监听转写/翻译任务完成
  useEffect(() => {
    for (const [taskId, done, fail, clear] of [
      [asrTaskId, "AI 听写字幕已生成", "转写失败", () => setAsrTaskId(null)],
      [translateTaskId, "AI 翻译字幕已生成", "翻译失败", () => setTranslateTaskId(null)],
    ] as const) {
      if (!taskId) continue;
      const t = tasks.find((x) => x.id === taskId);
      if (t?.status === "succeeded") {
        toast.info(done);
        clear();
        load();
      } else if (t?.status === "failed") {
        toast.error(`${fail}：${t.error ?? "未知错误"}`);
        clear();
      }
    }
  }, [tasks, asrTaskId, translateTaskId, load]);

  // 下载/导入完成引导：本视频的下载类任务从「未完成」变为「成功」时提示下一步
  const notifiedRef = useRef<Set<string> | null>(null);
  useEffect(() => {
    const videoTasks = tasks.filter(
      (t) => t.metadata?.video_id === videoId &&
        (t.title.startsWith("下载视频") || t.title.startsWith("本地导入"))
    );
    if (notifiedRef.current === null) {
      // 首次渲染：把已结束的记为已通知，避免历史任务重复提示
      notifiedRef.current = new Set(
        videoTasks.filter((t) => t.status !== "running" && t.status !== "pending").map((t) => t.id)
      );
      return;
    }
    for (const t of videoTasks) {
      if (t.status === "succeeded" && !notifiedRef.current.has(t.id)) {
        notifiedRef.current.add(t.id);
        toast.info("下载完成！建议下一步：生成 AI 听写字幕（Whisper）");
        load();
      } else if (t.status === "failed" && !notifiedRef.current.has(t.id)) {
        notifiedRef.current.add(t.id);
        load();
      }
    }
  }, [tasks, videoId, load]);

  if (error) {
    return <p className="text-red-400">加载失败：{error}</p>;
  }
  if (!video) {
    return <p className="text-muted-foreground">加载中…</p>;
  }

  return (
    <div className="space-y-6">
      {/* 返回 + 标题 */}
      <div className="flex items-center gap-3">
        <Link to="/library">
          <Button variant="ghost" size="icon">
            <ArrowLeft className="h-4 w-4" />
          </Button>
        </Link>
        <h2 className="text-xl font-bold">{video.title}</h2>
        <Link to={`/player/${videoId}`}>
          <Button title={video.segment_count === 0 ? "尚未生成分段字幕，请先在下方「字幕摘取」执行任一步骤" : undefined}>
            <Play className="h-4 w-4" />
            播放
          </Button>
        </Link>
        <Link to={`/dictation/${videoId}`}>
          <Button variant="secondary">
            <PenLine className="h-4 w-4" />
            开始听写
          </Button>
        </Link>
      </div>

      {/* 对齐状态：Segment 数与基准轨来源 + 重新断句 */}
      <div className="flex flex-wrap items-center gap-3 text-sm">
            {video.segment_count > 0 ? (
          <span className="text-muted-foreground">
            字幕分段：<span className="text-foreground font-medium">{video.segment_count} 句</span>
            {" · 基于 "}
            {KIND_LABELS[video.base_track_kind ?? ""] ?? video.base_track_kind}
            {" 断句 · "}
            {video.align_mode === "llm" ? (
              <span className="rounded bg-violet-500/20 px-1 text-violet-400">
                AI 语义断句
                {video.align_provider
                  ? ` · ${video.align_provider.split(":").pop()}`
                  : " · 早期记录（来源未标注）"}
              </span>
            ) : (
              <span>启发式断句</span>
            )}
          </span>
        ) : (
          <span className="text-amber-500">
            尚未生成分段字幕（播放器暂无内容）——请在下方「字幕摘取」执行任一步骤，完成会自动对齐
          </span>
        )}
        <span className="flex items-center gap-1 text-xs text-muted-foreground">
          重新断句：
          <Button variant="outline" size="sm" className="h-7 text-xs"
            disabled={aligning !== null}
            onClick={() => handleAlign("heuristic")}>
            启发式
          </Button>
          <div className="relative">
            <Button size="sm" className="h-7 text-xs"
              disabled={aligning !== null}
              title="用大模型按语义完整性断句（默认推荐；有缓存零成本）"
              onClick={() => setSemanticMenuOpen((v) => !v)}>
              AI 语义
            </Button>
            {semanticMenuOpen && (
              <div className="absolute left-0 top-full z-20 mt-1 flex w-max flex-col gap-1 rounded-md border bg-card p-1 text-card-foreground shadow-md">
                <Button size="sm" variant="ghost" className="h-7 justify-start text-xs"
                  title="LLM 带置信度自纠错 ASR（短语级放宽）"
                  onClick={() => handleAlign("llm", "llm")}>
                  AI 语义解析（微校准）
                </Button>
                <Button size="sm" variant="ghost" className="h-7 justify-start text-xs"
                  title="Fable 检测 ASR 错误 + 实时 OCR 读英文硬字幕（以 OCR 为准）"
                  onClick={() => handleAlign("llm", "ocr")}>
                  AI 语义解析（精校准）
                </Button>
              </div>
            )}
          </div>
          {aligning && <Loader2 className="h-3 w-3 animate-spin" />}
        </span>
      </div>

      <div className="flex gap-6">
        {/* 左：封面 + 信息 */}
        <div className="w-72 shrink-0 space-y-3">
          {video.cover_url ? (
            <img
              src={`${API_BASE}${video.cover_url}`}
              alt={video.title}
              className="w-full rounded-lg border object-cover"
            />
          ) : (
            <div className="flex h-40 items-center justify-center rounded-lg border bg-muted text-muted-foreground">
              无封面
            </div>
          )}
          <dl className="space-y-1 text-sm">
            <div className="flex justify-between">
              <dt className="text-muted-foreground">来源</dt>
              <dd>{video.source_type === "bilibili" ? "B站" : "本地"}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">时长</dt>
              <dd>{formatDuration(video.duration)}</dd>
            </div>
            {video.source_url && (
              <div className="flex justify-between gap-2">
                <dt className="text-muted-foreground">链接</dt>
                <dd className="truncate">
                  <a
                    className="text-blue-400 hover:underline"
                    href={video.source_url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    {video.source_url}
                  </a>
                </dd>
              </div>
            )}
          </dl>

          {/* 字幕摘取面板（替代原三个按钮） */}
          <SubtitleExtractionPanel
            flags={video.track_flags}
            videoId={videoId}
            onOcr={handleReocr}
            onTranscribe={handleTranscribe}
            onTranslate={handleTranslate}
            busy={{ ocr: false, asr: asrTaskId !== null, translate: translateTaskId !== null }}
          />
        </div>

        {/* 右：字幕轨列表 */}
        <div className="flex-1 space-y-3">
          <h3 className="font-semibold">字幕轨（{video.tracks.length}）</h3>
          {video.tracks.length === 0 ? (
            <p className="rounded-md border border-dashed p-6 text-center text-sm text-muted-foreground">
              暂无字幕轨。下载/导入后的后处理流水线会自动提取 CC、内嵌与 OCR 字幕；
              也可手动点「重新执行 OCR」。
            </p>
          ) : (
            <ul className="space-y-2">
              {video.tracks.map((t) => (
                <li
                  key={t.id}
                  className="flex items-center justify-between rounded-md border p-3 text-sm"
                >
                  <span>{KIND_LABELS[t.kind] ?? t.kind}</span>
                  <span className="flex items-center gap-2">
                    <Badge variant="secondary">{t.language}</Badge>
                    <Badge variant="outline">来源：{t.source}</Badge>
                    {sourceBadge(t.source).llm && (
                      <span className="rounded bg-violet-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-violet-400">
                        AI
                      </span>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
