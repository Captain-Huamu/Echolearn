/** 听写练习页：设置面板 → 逐句听写 → 总结。路由 /dictation/:videoId。 */

import {
  ArrowLeft,
  BookPlus,
  ChevronLeft,
  ChevronRight,
  Eye,
  EyeOff,
  Languages,
  Lightbulb,
  Play,
  Redo2,
  RotateCw,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ClickableText } from "@/components/WordLookup";
import { API_BASE, withToken } from "@/lib/api/client";
import {
  addReviewCard,
  addVocabularyWord,
  fetchReferenceKinds,
  fetchSentenceChunks,
  fetchWrongSegments,
  submitDictation,
  translateDictationSentence,
  whichBooks,
  type SentenceChunk,
  type SubmitResponse,
} from "@/lib/api/dictation";
import { fetchSegments, type SegmentOut } from "@/lib/api/subtitles";
import { fetchVideo, translateVideo } from "@/lib/api/videos";
import { useTasksStore } from "@/stores/tasks";
import {
  clearProgress,
  loadProgress,
  saveProgress,
  useDictationSettings,
  type SavedAnswer,
} from "@/stores/dictation";
import { toast } from "@/stores/toast";
import { DiffView } from "./DiffView";
import { buildHint, type Difficulty } from "./hint";
import { SentenceChunks } from "./SentenceChunks";
import { SentenceGuide } from "./SentenceGuide";
import { SummaryView, type AttemptRecord } from "./SummaryView";
import { ZoomableVideo } from "./ZoomableVideo";

const KIND_LABELS: Record<string, string> = {
  zh_original: "中文原字幕",
  zh_ai_translate: "AI 中文翻译",
  en_original: "英文原字幕",
  en_asr: "AI 听写",
  en_ocr: "OCR 英文字幕",
  en_ai_translate: "AI 翻译版",
};

// 开关与提交后渲染共用同一集合，避免 zh_ai_translate 被漏掉
const SUBTITLE_KINDS = [
  "zh_original",
  "zh_ai_translate",
  "en_original",
  "en_asr",
  "en_ai_translate",
] as const;

type Phase = "setup" | "practice" | "summary";

export function DictationPage() {
  const { videoId: vid } = useParams<{ videoId: string }>();
  const videoId = Number(vid);

  const [phase, setPhase] = useState<Phase>("setup");
  const [title, setTitle] = useState("");
  const [trackKinds, setTrackKinds] = useState<string[]>([]);
  const [segments, setSegments] = useState<SegmentOut[]>([]);
  const [queue, setQueue] = useState<SegmentOut[]>([]);
  const [queueIndex, setQueueIndex] = useState(0);
  const [attempts, setAttempts] = useState<AttemptRecord[]>([]);
  // 跳过计数（跳过不提交、不计分、不生成错题/复习卡）
  const [skipCount, setSkipCount] = useState(0);
  const [resumeNotice, setResumeNotice] = useState<number | null>(null);

  // 练习设置（含上次配置记忆）
  const settings = useDictationSettings();

  // 设置面板状态（默认值取自上次配置）
  const [refKinds, setRefKinds] = useState<string[]>([]);
  const [refKind, setRefKind] = useState(settings.lastConfig.referenceTrack);
  const [refNotice, setRefNotice] = useState("");
  const [scope, setScope] = useState<"all" | "range" | "wrong">(
    (settings.lastConfig.scope as "all" | "range" | "wrong") || "all"
  );
  const [rangeStart, setRangeStart] = useState("0");
  const [rangeEnd, setRangeEnd] = useState("60");
  const [difficulty, setDifficulty] = useState<Difficulty>(
    (settings.lastConfig.difficulty as Difficulty) || "full"
  );

  // 练习状态
  const videoRef = useRef<HTMLVideoElement>(null);
  const [input, setInput] = useState("");
  const [replayCount, setReplayCount] = useState(0);
  const [hintCount, setHintCount] = useState(0);
  const [result, setResult] = useState<SubmitResponse | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [translationTaskId, setTranslationTaskId] = useState("");
  const [translationStarting, setTranslationStarting] = useState(false);
  const [sentenceTranslation, setSentenceTranslation] = useState("");
  const [sentenceTranslating, setSentenceTranslating] = useState(false);
  const [chunks, setChunks] = useState<SentenceChunk[]>([]);
  const [chunksOpen, setChunksOpen] = useState(false);
  const [chunksLoading, setChunksLoading] = useState(false);
  const [activeChunkIndex, setActiveChunkIndex] = useState(-1);
  const chunkPauseTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const chunkWaitingRef = useRef(false);
  const playbackSessionRef = useRef(0);
  const translationDoneRef = useRef("");
  const sentenceStartRef = useRef<number>(Date.now());
  const answersRef = useRef<Record<number, SavedAnswer>>({});
  const tasks = useTasksStore((s) => s.tasks);

  const cancelChunkWait = useCallback(() => {
    if (chunkPauseTimerRef.current) clearTimeout(chunkPauseTimerRef.current);
    chunkPauseTimerRef.current = null;
    chunkWaitingRef.current = false;
  }, []);

  useEffect(() => cancelChunkWait, [cancelChunkWait]);

  // 加载视频与片段
  useEffect(() => {
    Promise.all([fetchVideo(videoId), fetchSegments(videoId), fetchReferenceKinds(videoId)])
      .then(([v, segs, kinds]) => {
        setTitle(v.title);
        setTrackKinds(v.tracks.map((t) => t.kind));
        setSegments(segs);
        setRefKinds(kinds.kinds);
        const def = kinds.default;
        // 上次的参考轨若仍可用则沿用（用户偏好记忆），否则用推荐默认
        const preferred =
          settings.lastConfig.referenceTrack && kinds.kinds.includes(settings.lastConfig.referenceTrack)
            ? settings.lastConfig.referenceTrack
            : def;
        if (preferred) {
          setRefKind(preferred);
          if (preferred !== "en_original") {
            setRefNotice(`本视频没有英文原字幕，参考答案降级为「${KIND_LABELS[preferred]}」`);
          }
        } else {
          setRefNotice("没有可用的参考字幕轨，请先对齐字幕");
        }
        // 断点续练提示
        const saved = loadProgress(videoId);
        if (saved && saved.queueIndex > 0) setResumeNotice(saved.queueIndex);
      })
      .catch((err: Error) => toast.error(err.message));
  }, [videoId]);

  // 就地翻译完成后刷新轨道与字幕，勾选项立即可用
  useEffect(() => {
    if (!translationTaskId) return;
    const task = tasks.find((t) => t.id === translationTaskId);
    if (task?.status !== "succeeded" || translationDoneRef.current === translationTaskId) return;
    translationDoneRef.current = translationTaskId;
    Promise.all([fetchVideo(videoId), fetchSegments(videoId), fetchReferenceKinds(videoId)])
      .then(([v, segs, kinds]) => {
        setTrackKinds(v.tracks.map((t) => t.kind));
        setSegments(segs);
        const byId = new Map(segs.map((seg) => [seg.id, seg]));
        setQueue((prev) => prev.map((seg) => byId.get(seg.id) ?? seg));
        setRefKinds(kinds.kinds);
        toast.info("AI 翻译已生成，现在可以勾选使用");
      })
      .catch((err: Error) => toast.error(err.message));
  }, [tasks, translationTaskId, videoId]);

  const handleTranslate = async () => {
    setTranslationStarting(true);
    try {
      const res = await translateVideo(videoId);
      setTranslationTaskId(res.task_id);
      toast.info("AI 翻译任务已创建，完成后会自动刷新字幕轨");
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setTranslationStarting(false);
    }
  };

  const current = queue[queueIndex] ?? null;
  const reference = current?.texts[refKind] ?? "";

  /** 播放当前句（start~end 自动暂停）。 */
  const playCurrent = useCallback(() => {
    const el = videoRef.current;
    if (!el || !current) return;
    cancelChunkWait();
    playbackSessionRef.current += 1;
    setActiveChunkIndex(-1);
    el.playbackRate = settings.playbackRate;
    el.currentTime = current.start;
    el.play().catch(() => {});
  }, [current, settings.playbackRate, cancelChunkWait]);

  // 分段循环状态机：段尾完整播完 → 暂停等待 chunkPauseMs → 回到段头重播
  const handleTimeUpdate = () => {
    const el = videoRef.current;
    if (!el) return;
    const chunk = chunksOpen ? chunks[activeChunkIndex] : undefined;
    if (chunk) {
      if (el.currentTime < chunk.start - 0.2) {
        el.currentTime = chunk.start;
        el.play().catch(() => {});
        return;
      }
      if (el.currentTime >= chunk.end) {
        el.pause();
        if (chunkWaitingRef.current) return;
        chunkWaitingRef.current = true;
        chunkPauseTimerRef.current = setTimeout(() => {
          chunkPauseTimerRef.current = null;
          chunkWaitingRef.current = false;
          el.currentTime = chunk.start;
          el.play().catch(() => {});
        }, settings.chunkPauseMs);
      }
      return;
    }
    if (current && el.currentTime >= current.end) {
      el.pause();
    }
  };

  /** 进入某句：重置输入/计数，自动播放 N 次。 */
  const gotoSentence = useCallback(
    (idx: number, autoplay: boolean) => {
      cancelChunkWait();
      setQueueIndex(idx);
      const saved = answersRef.current[queue[idx]?.id ?? -1];
      setInput(saved?.input ?? "");
      setReplayCount(0);
      setHintCount(0);
      setResult(saved?.result ?? null);
      setSentenceTranslation("");
      setSentenceTranslating(false);
      setChunks([]);
      setChunksOpen(false);
      setChunksLoading(false);
      setActiveChunkIndex(-1);
      sentenceStartRef.current = Date.now();
      playbackSessionRef.current += 1;
      const playbackSession = playbackSessionRef.current;
      // 已答过的句子拨回不自动播放；新句保持自动播放
      if (autoplay && !saved) {
        // 自动循环播放 N 次（简化：连播 N 遍，每遍播完停顿 pauseSeconds）
        let played = 0;
        const playOnce = () => {
          const el = videoRef.current;
          if (!el || !queue[idx] || playbackSessionRef.current !== playbackSession) return;
          played += 1;
          el.playbackRate = settings.playbackRate;
          el.currentTime = queue[idx].start;
          el.play().catch(() => {});
          const stopAt = queue[idx].end;
          const check = () => {
            if (!el || playbackSessionRef.current !== playbackSession) return;
            if (el.currentTime >= stopAt) {
              el.pause();
              if (played < settings.autoReplayTimes) {
                setTimeout(playOnce, settings.pauseSeconds * 1000);
              }
            } else {
              setTimeout(check, 100);
            }
          };
          setTimeout(check, 100);
        };
        // 等待 video ref 就绪
        setTimeout(playOnce, 150);
      }
    },
    [queue, settings, cancelChunkWait]
  );

  const handleToggleChunks = async () => {
    const el = videoRef.current;
    cancelChunkWait();
    playbackSessionRef.current += 1;
    if (chunksOpen) {
      setChunksOpen(false);
      setActiveChunkIndex(-1);
      el?.pause();
      return;
    }
    setChunksOpen(true);
    if (chunks.length || chunksLoading || !current) return;
    setChunksLoading(true);
    try {
      const res = await fetchSentenceChunks(current.id, refKind);
      setChunks(res.chunks);
      if (res.chunks.length <= 1) toast.info("这句无需再拆分，可直接整句循环");
    } catch (err) {
      setChunksOpen(false);
      toast.error((err as Error).message);
    } finally {
      setChunksLoading(false);
    }
  };

  /** 切段：同段再按=停止，按另一段=停当前并播该段（数字键 1~N 也走这里）。 */
  const handleToggleChunk = useCallback((index: number) => {
    const el = videoRef.current;
    cancelChunkWait();
    playbackSessionRef.current += 1;
    const chunk = chunks[index];
    if (!el || !chunk) return;
    if (activeChunkIndex === index) {
      setActiveChunkIndex(-1);
      el.pause();
      return;
    }
    setActiveChunkIndex(index);
    el.playbackRate = settings.playbackRate;
    el.currentTime = chunk.start;
    el.play().catch(() => {});
  }, [chunks, activeChunkIndex, settings.playbackRate, cancelChunkWait]);

  const handleSentenceTranslate = async () => {
    if (!current || sentenceTranslating) return;
    setSentenceTranslating(true);
    try {
      const res = await translateDictationSentence(current.id);
      setSentenceTranslation(res.translation);
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setSentenceTranslating(false);
    }
  };

  // 手动重播计数（提交后重播只用于对照学习，不计数不扣分——分数已锁定）
  const handleReplay = useCallback(() => {
    if (!result) {
      setReplayCount((c) => c + 1);
    }
    playCurrent();
  }, [playCurrent, result]);

  /** 提交。 */
  const handleSubmit = useCallback(async () => {
    if (!current || submitting || result) return;
    // 提交即停止分段循环（否则分段会继续循环播放，与提交结果打架）
    cancelChunkWait();
    playbackSessionRef.current += 1;
    setActiveChunkIndex(-1);
    videoRef.current?.pause();
    setSubmitting(true);
    try {
      const res = await submitDictation({
        segment_id: current.id,
        user_input: input,
        reference_track: refKind,
        replay_count: replayCount,
        hint_count: hintCount,
        duration_ms: Date.now() - sentenceStartRef.current,
      });
      setResult(res);
      answersRef.current = {
        ...answersRef.current,
        [current.id]: { input, result: res },
      };
      setAttempts((prev) => [
        ...prev,
        {
          segmentIndex: current.index,
          score: res.score,
          diff: res.diff,
          durationMs: Date.now() - sentenceStartRef.current,
        },
      ]);
      // 保存断点
      saveProgress(videoId, {
        config: { referenceTrack: refKind, scope, difficulty },
        queueIndex: queueIndex + 1,
        answers: answersRef.current,
        updatedAt: Date.now(),
      });
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setSubmitting(false);
    }
  }, [current, submitting, result, input, refKind, replayCount, hintCount, videoId, scope, difficulty, queueIndex, cancelChunkWait]);

  /** 下一句 / 结束。 */
  const handleNext = useCallback(() => {
    if (queueIndex + 1 >= queue.length) {
      clearProgress(videoId);
      answersRef.current = {};
      setPhase("summary");
    } else {
      gotoSentence(queueIndex + 1, true);
    }
  }, [queueIndex, queue.length, videoId, gotoSentence]);

  /** 跳过本句：不提交、不计分、不生成错题记录/复习卡。 */
  const handleSkip = useCallback(() => {
    setSkipCount((c) => c + 1);
    // 保存断点（跳过也算前进）
    saveProgress(videoId, {
      config: { referenceTrack: refKind, scope, difficulty },
      queueIndex: queueIndex + 1,
      answers: answersRef.current,
      updatedAt: Date.now(),
    });
    handleNext();
  }, [videoId, refKind, scope, difficulty, queueIndex, handleNext]);

  // 快捷键：Ctrl+Enter 提交、Tab 重播、Ctrl+←/→ 切句、Ctrl+H 提示、Ctrl+. 跳过；分段展开时数字键 1~N 播放/停止对应段
  useEffect(() => {
    if (phase !== "practice") return;
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey && e.key === "Enter") {
        e.preventDefault();
        if (result) handleNext();
        else handleSubmit();
      } else if (e.key === "Tab") {
        e.preventDefault();
        handleReplay();
      } else if (e.ctrlKey && e.key === "ArrowLeft") {
        e.preventDefault();
        if (queueIndex > 0) gotoSentence(queueIndex - 1, true);
      } else if (e.ctrlKey && e.key === "ArrowRight") {
        e.preventDefault();
        if (queueIndex + 1 < queue.length) gotoSentence(queueIndex + 1, true);
      } else if (e.ctrlKey && e.key.toLowerCase() === "h") {
        e.preventDefault();
        // 提示行被隐藏时：Ctrl+H 唤出并同时提示一个词
        if (!settings.hintVisible) settings.set({ hintVisible: true });
        setHintCount((c) => c + 1);
      } else if (chunksOpen && /^[1-9]$/.test(e.key)) {
        const target = e.target as HTMLElement;
        const typing =
          target &&
          (target.tagName === "INPUT" ||
            target.tagName === "TEXTAREA" ||
            target.tagName === "SELECT" ||
            target.isContentEditable);
        if (typing) return;
        e.preventDefault();
        handleToggleChunk(Number(e.key) - 1);
      } else if (e.ctrlKey && e.key === ".") {
        e.preventDefault();
        handleSkip();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [phase, result, handleSubmit, handleNext, handleReplay, handleSkip, queueIndex, queue.length, gotoSentence, settings, chunksOpen, handleToggleChunk]);

  /** 开始练习：构建句子队列。 */
  const startPractice = async (resumeFrom?: number) => {
    let q = segments;
    if (scope === "range") {
      const [s, e] = [Number(rangeStart), Number(rangeEnd)];
      q = segments.filter((seg) => seg.start >= s && seg.end <= e);
    } else if (scope === "wrong") {
      const { segment_ids } = await fetchWrongSegments(videoId);
      q = segments.filter((seg) => segment_ids.includes(seg.id));
      if (!q.length) {
        toast.info("没有错题（先做一轮练习产生记录）");
        return;
      }
    }
    // 只听写有参考文本的句子
    q = q.filter((seg) => seg.texts[refKind]);
    if (!q.length) {
      toast.error("该范围内没有可练习的句子");
      return;
    }
    setQueue(q);
    answersRef.current = resumeFrom !== undefined ? (loadProgress(videoId)?.answers ?? {}) : {};
    setAttempts([]);
    setSkipCount(0);
    // 记住本次配置（用户偏好）
    settings.set({ lastConfig: { referenceTrack: refKind, scope, difficulty } });
    setPhase("practice");
    gotoSentence(resumeFrom ?? 0, true);
  };

  const wrongWordsOfResult = useMemo(
    () =>
      result
        ? [...new Set(result.diff.filter((d) => d.type !== "correct").map((d) => d.ref).filter(Boolean) as string[])]
        : [],
    [result]
  );

  // 生词本徽章（模块 A）：提交后批量查本句所有词的归本（一次调用，不逐词）
  const [bookBadges, setBookBadges] = useState<Record<string, string[]>>({});
  useEffect(() => {
    if (!result) {
      setBookBadges({});
      return;
    }
    const words = [...new Set(
      result.diff.map((d) => (d.type === "missing" ? d.ref : (d.input ?? d.ref)) ?? "")
        .filter(Boolean)
    )];
    whichBooks(words)
      .then(setBookBadges)
      .catch(() => setBookBadges({}));
  }, [result]);

  // ---------- 设置面板 ----------
  if (phase === "setup") {
    return (
      <div className="mx-auto max-w-xl space-y-6">
        <div className="flex items-center gap-3">
          <Link to={`/library/${videoId}`}>
            <Button variant="ghost" size="icon"><ArrowLeft className="h-4 w-4" /></Button>
          </Link>
          <h2 className="text-xl font-bold">开始听写：{title}</h2>
        </div>

        {resumeNotice !== null && (
          <div className="flex items-center justify-between rounded-md border border-blue-500 bg-blue-950/30 p-3 text-sm">
            <span>上次练到第 {resumeNotice + 1} 句</span>
            <div className="flex gap-2">
              <Button size="sm" onClick={() => startPractice(resumeNotice)}>继续</Button>
              <Button size="sm" variant="outline" onClick={() => { clearProgress(videoId); setResumeNotice(null); }}>
                重新开始
              </Button>
            </div>
          </div>
        )}

        <div className="space-y-4 rounded-lg border p-4">
          <label className="block space-y-1 text-sm">
            <span className="text-muted-foreground">参考答案来源</span>
            <select
              className="h-9 w-full rounded-md border border-input bg-background px-2"
              value={refKind}
              onChange={(e) => setRefKind(e.target.value)}
            >
              {refKinds.map((k) => (
                <option key={k} value={k}>{KIND_LABELS[k] ?? k}</option>
              ))}
            </select>
            {refNotice && <p className="text-xs text-amber-500">{refNotice}</p>}
          </label>

          <div className="space-y-1 text-sm">
            <span className="text-muted-foreground">练习范围</span>
            <div className="flex gap-3">
              {([["all", "全部"], ["range", "时间段"], ["wrong", "只练错题"]] as const).map(([v, label]) => (
                <label key={v} className="flex items-center gap-1.5">
                  <input type="radio" checked={scope === v} onChange={() => setScope(v)} />
                  {label}
                </label>
              ))}
            </div>
            {scope === "range" && (
              <div className="flex items-center gap-2 pt-1">
                <Input className="w-24" value={rangeStart} onChange={(e) => setRangeStart(e.target.value)} placeholder="起（秒）" />
                <span className="text-muted-foreground">~</span>
                <Input className="w-24" value={rangeEnd} onChange={(e) => setRangeEnd(e.target.value)} placeholder="止（秒）" />
              </div>
            )}
          </div>

          <div className="space-y-1 text-sm">
            <span className="text-muted-foreground">难度</span>
            <div className="flex gap-3">
              {([["full", "整句听写"], ["cloze", "填空模式"], ["first-letter", "首字母提示"]] as const).map(([v, label]) => (
                <label key={v} className="flex items-center gap-1.5">
                  <input type="radio" checked={difficulty === v} onChange={() => setDifficulty(v)} />
                  {label}
                </label>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-3 gap-3 text-sm">
            <label className="space-y-1">
              <span className="text-muted-foreground">自动循环次数</span>
              <Input type="number" min={1} max={5} value={settings.autoReplayTimes}
                onChange={(e) => settings.set({ autoReplayTimes: Number(e.target.value) })} />
            </label>
            <label className="space-y-1">
              <span className="text-muted-foreground">句间停顿（秒）</span>
              <Input type="number" min={0} max={10} step={0.5} value={settings.pauseSeconds}
                onChange={(e) => settings.set({ pauseSeconds: Number(e.target.value) })} />
            </label>
            <label className="space-y-1">
              <span className="text-muted-foreground">播放速度</span>
              <select className="h-9 w-full rounded-md border border-input bg-background px-2"
                value={settings.playbackRate}
                onChange={(e) => settings.set({ playbackRate: Number(e.target.value) })}>
                {[0.5, 0.75, 1, 1.25, 1.5, 2].map((r) => <option key={r} value={r}>{r}x</option>)}
              </select>
            </label>
          </div>
        </div>

        <Button className="w-full" size="lg" onClick={() => startPractice()} disabled={!refKind}>
          开始练习（{segments.length} 句）
        </Button>
      </div>
    );
  }

  // ---------- 总结页 ----------
  if (phase === "summary") {
    return <SummaryView attempts={attempts} skipCount={skipCount} onRestart={() => setPhase("setup")} />;
  }

  // ---------- 练习界面 ----------
  const videoHeightClass = {
    small: "max-h-56",
    medium: "max-h-[40vh]",
    large: "max-h-[62vh]",
  }[settings.videoSize];

  return (
    <div className="mx-auto flex w-full max-w-4xl flex-col gap-4 overflow-x-hidden px-1">
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground">
        <span className="flex items-center gap-2">
          <Link to={`/library/${videoId}`} title="返回视频详情页">
            <Button variant="ghost" size="sm" className="-ml-2 px-2">
              <ArrowLeft className="h-4 w-4" /> 返回详情
            </Button>
          </Link>
          <span>第 {queueIndex + 1} / {queue.length} 句</span>
        </span>
        <span className="flex flex-wrap items-center gap-3">
          {/* 视频尺寸三档 + 全屏 */}
          <span className="flex items-center gap-1">
            画面
            {(["small", "medium", "large"] as const).map((s) => (
              <button
                key={s}
                className={`rounded px-1.5 py-0.5 text-xs ${settings.videoSize === s ? "bg-primary text-primary-foreground" : "bg-muted"}`}
                onClick={() => settings.set({ videoSize: s })}
              >
                {{ small: "小", medium: "中", large: "大" }[s]}
              </button>
            ))}
            <button
              className="rounded bg-muted px-1.5 py-0.5 text-xs"
              title="视频全屏"
              onClick={() => videoRef.current?.requestFullscreen?.()}
            >
              全屏
            </button>
          </span>
          <span>重播 {replayCount} 次 · 提示 {hintCount} 次</span>
        </span>
      </div>

      {/* 内嵌播放器（只播当前句；滚轮缩放/拖拽平移/双击复位；尺寸可调/可全屏） */}
      <ZoomableVideo
        src={withToken(`${API_BASE}/videos/${videoId}/file`)}
        heightClass={videoHeightClass}
        videoRef={videoRef}
        onTimeUpdate={handleTimeUpdate}
        onError={() => toast.error("视频加载失败：文件可能缺失或已损坏")}
      />

      <SentenceChunks
        open={chunksOpen}
        loading={chunksLoading}
        chunks={chunks}
        activeIndex={activeChunkIndex}
        disabled={!current || !reference}
        pauseMs={settings.chunkPauseMs}
        displayMode={settings.chunkDisplayMode}
        onPauseMsChange={(chunkPauseMs) => settings.set({ chunkPauseMs })}
        onDisplayModeChange={(chunkDisplayMode) => settings.set({ chunkDisplayMode })}
        onToggle={handleToggleChunks}
        onToggleChunk={handleToggleChunk}
      />

      {/* 字幕显示开关（提交前提示用，提交后对照用；默认全隐藏） */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        <span>字幕显示：</span>
        {SUBTITLE_KINDS.map((kind) => {
          const available = trackKinds.includes(kind);
          return (
            <label
              key={kind}
              className={`flex items-center gap-1 ${available ? "" : "cursor-not-allowed opacity-45"}`}
              title={available ? undefined : "该字幕轨未生成"}
            >
              <input
                type="checkbox"
                checked={available && (settings.subtitleVisible[kind] ?? false)}
                onChange={() => settings.toggleSubtitleRow(kind)}
                disabled={!available}
              />
              {KIND_LABELS[kind]}{!available && "（未生成）"}
            </label>
          );
        })}
        {!trackKinds.some((kind) => kind === "zh_ai_translate" || kind === "en_ai_translate") && (
          <Button
            variant="outline"
            size="sm"
            className="h-7 px-2 text-xs"
            onClick={handleTranslate}
            disabled={translationStarting || tasks.some(
              (t) => t.id === translationTaskId && (t.status === "running" || t.status === "pending")
            )}
          >
            {translationStarting ? "创建中…" : "生成 AI 翻译"}
          </Button>
        )}
      </div>

      {/* 提示行（可整体关闭：关闭后零提示纯听写，Ctrl+H 或点击唤出并提示一个词） */}
      {settings.hintVisible ? (
        <div className="relative">
          <p className="min-h-6 break-all rounded bg-muted px-3 py-1.5 pr-9 font-mono text-sm text-muted-foreground">
            {buildHint(reference, difficulty, hintCount)}
          </p>
          <button
            type="button"
            title="隐藏提示行（听写零提示）"
            onClick={() => settings.set({ hintVisible: false })}
            className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-1 text-muted-foreground hover:bg-background"
          >
            <EyeOff className="h-4 w-4" />
          </button>
        </div>
      ) : (
        <button
          type="button"
          onClick={() => settings.set({ hintVisible: true })}
          className="flex w-full items-center gap-2 rounded border border-dashed px-3 py-1 text-xs text-muted-foreground hover:bg-muted"
        >
          <Eye className="h-3.5 w-3.5" /> 提示行已隐藏（点击显示，或 Ctrl+H 直接提示一个词）
        </button>
      )}

      {/* 输入区 */}
      <textarea
        className="min-h-20 w-full rounded-md border border-input bg-background p-3 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        placeholder="输入你听到的内容…（Ctrl+Enter 提交，Tab 重播，Ctrl+H 提示一个单词）"
        value={input}
        onChange={(e) => setInput(e.target.value)}
        disabled={!!result}
        autoFocus
      />

      <div className="flex flex-wrap gap-2">
        {/* 提交后仍可重播（对照学习用，不计数不扣分） */}
        <Button variant="outline" onClick={handleReplay}>
          <Redo2 className="h-4 w-4" /> 重播（Tab）
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => gotoSentence(queueIndex - 1, true)}
          disabled={queueIndex === 0}
          title="上一句（Ctrl+←）"
        >
          <ChevronLeft className="h-4 w-4" /> 上一句
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => gotoSentence(queueIndex + 1, true)}
          disabled={queueIndex + 1 >= queue.length}
          title="下一句（Ctrl+→）"
        >
          <ChevronRight className="h-4 w-4" /> 下一句
        </Button>
        <Button variant="outline" onClick={() => setHintCount((c) => c + 1)} disabled={!!result}>
          <Lightbulb className="h-4 w-4" /> 提示（Ctrl+H）
        </Button>
        <Button variant="ghost" onClick={handleSkip} disabled={!!result} title="跳过本句（不计分不记错题）">
          跳过（Ctrl+.）
        </Button>
        <div className="flex-1" />
        {result ? (
          <Button onClick={handleNext}>
            {queueIndex + 1 >= queue.length ? "完成本轮" : "下一句（Ctrl+Enter）"}
          </Button>
        ) : (
          <Button onClick={handleSubmit} disabled={submitting || !input.trim()}>
            <Play className="h-4 w-4" /> 提交（Ctrl+Enter）
          </Button>
        )}
      </div>

      {/* 提交后：彩色对比 + 得分 + 字幕对照（按用户选择的行显示） + notes + 操作 */}
      {result && current && (
        <div className="max-h-[60vh] space-y-4 overflow-y-auto rounded-lg border p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-2xl font-bold">{result.score} 分</span>
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" size="sm"
                onClick={() => {
                  Promise.all(
                    wrongWordsOfResult.map((w) => addVocabularyWord(w, current.id, true))
                  ).then(() => toast.info(`已把 ${wrongWordsOfResult.length} 个错词加入生词本`))
                    .catch((e: Error) => toast.error(e.message));
                }}
                disabled={!wrongWordsOfResult.length}>
                <BookPlus className="h-4 w-4" /> 错词加入生词本
              </Button>
              <Button variant="outline" size="sm"
                onClick={() => {
                  addReviewCard(current.id)
                    .then(() => toast.info("已加入复习"))
                    .catch((e: Error) => toast.error(e.message));
                }}>
                <RotateCw className="h-4 w-4" /> 加入复习
              </Button>
            </div>
          </div>

          <DiffView diff={result.diff} bookBadges={bookBadges} />

          <SentenceGuide segmentId={current.id} referenceTrack={refKind} />

          {/* 字幕对照：只显示用户开启的行（双击单词可查词） */}
          <div className="space-y-1 rounded-md bg-muted/50 p-3 text-sm">
            {SUBTITLE_KINDS
              .filter((kind) => settings.subtitleVisible[kind])
              .map((kind) => {
                const text = current.texts[kind];
                if (!text) return null;
                return (
                  <p key={kind}>
                    <span className="mr-2 text-xs text-muted-foreground">{KIND_LABELS[kind]}</span>
                    <ClickableText text={text} contextSegmentId={current.id} fromDictation />
                    {current.notes?.[kind] && (
                      <span className="ml-2 text-xs text-amber-500" title="AI 翻译 notes">
                        💡 {current.notes[kind]}
                      </span>
                    )}
                  </p>
                );
              })}
            {!SUBTITLE_KINDS.some(
              (k) => settings.subtitleVisible[k] && current.texts[k]
            ) && (
              <p className="text-xs text-muted-foreground">
                参考答案（{KIND_LABELS[refKind] ?? refKind}）：{result.reference}
              </p>
            )}
            <div className="border-t pt-2">
              <Button variant="outline" size="sm" onClick={handleSentenceTranslate} disabled={sentenceTranslating}>
                <Languages className="h-4 w-4" />
                {sentenceTranslating ? "翻译中…" : sentenceTranslation ? "重新翻译本句" : "翻译本句"}
              </Button>
              {sentenceTranslation && (
                <p className="mt-2 text-sm"><span className="text-muted-foreground">本句翻译：</span>{sentenceTranslation}</p>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
