/** 背景播放迷你置顶窗：连播素材库视频，并把当前字幕推给「桌面字幕」浮窗（可选中英）。 */

import { Captions, Minus, Pause, Play, SkipForward, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { API_BASE, withToken } from "@/lib/api/client";
import { logImmersion } from "@/lib/api/immersion";
import { fetchSegments, type SegmentOut } from "@/lib/api/subtitles";
import { fetchVideos, translateVideo } from "@/lib/api/videos";
import { useTasksStore } from "@/stores/tasks";
import { toast } from "@/stores/toast";

interface Item {
  id: number;
  title: string;
}

// 字幕轨优先级：英文优先原字幕/听写，中文优先原字幕/AI 翻译
const EN_KINDS = ["en_original", "en_asr", "en_ai_translate", "en_ocr"];
const ZH_KINDS = ["zh_original", "zh_ai_translate", "zh_ocr"];

function pickText(texts: Record<string, string>, kinds: string[]): string {
  for (const k of kinds) {
    if (texts[k]) return texts[k];
  }
  return "";
}

/** 二分查找当前时间所在片段（start <= t 的最后一个片段）。 */
function findSegmentIndex(segments: SegmentOut[], t: number): number {
  let lo = 0;
  let hi = segments.length - 1;
  let ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (segments[mid].start <= t) {
      ans = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return ans;
}

export function MiniPlayerPage() {
  const [videos, setVideos] = useState<Item[]>([]);
  const [idx, setIdx] = useState(0);
  const [playing, setPlaying] = useState(true);
  const [segments, setSegments] = useState<SegmentOut[]>([]);
  const [currentTime, setCurrentTime] = useState(0);
  const [subtitleOpen, setSubtitleOpen] = useState(true);
  const [translating, setTranslating] = useState(false);
  const [watchTranslateId, setWatchTranslateId] = useState<string | null>(null);
  const tasks = useTasksStore((s) => s.tasks);
  const connect = useTasksStore((s) => s.connect);
  const videoRef = useRef<HTMLVideoElement>(null);
  const sessionStart = useRef(Date.now());
  // 视频加载失败处理：单个失败自动跳到下一个继续连播，全部失败则提示重试
  const [loadError, setLoadError] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const errStreak = useRef(0);

  // 迷你窗是独立窗口，需自行连 WebSocket 才能收到任务状态（翻译完成→刷新字幕）
  useEffect(() => {
    connect();
  }, [connect]);

  useEffect(() => {
    (async () => {
      // 迷你窗读取主窗选定的专辑 id（空数组=全部视频）
      let ids: number[] = [];
      if (window.echolearn?.getMiniPlayerAlbums) {
        try {
          ids = await window.echolearn.getMiniPlayerAlbums();
        } catch {
          ids = [];
        }
      }
      fetchVideos(ids.length ? ids : undefined)
        .then((v) => setVideos(v.map((x) => ({ id: x.id, title: x.title }))))
        .catch(() => {});
    })();
  }, []);

  // 默认打开桌面字幕浮窗（像 QQ 音乐桌面歌词，展示在所有窗口前）
  useEffect(() => {
    window.echolearn?.openSubtitleWindow?.();
  }, []);

  const video = videos[idx];

  // 切换视频时拉取该视频的对齐字幕片段
  useEffect(() => {
    if (!video) {
      setSegments([]);
      return;
    }
    setCurrentTime(0);
    fetchSegments(video.id).then(setSegments).catch(() => setSegments([]));
  }, [video?.id]);

  const currentSegment = useMemo(() => {
    if (!segments.length) return null;
    const i = findSegmentIndex(segments, currentTime);
    return i >= 0 ? segments[i] : null;
  }, [segments, currentTime]);

  const enText = currentSegment ? pickText(currentSegment.texts, EN_KINDS) : "";
  const zhText = currentSegment ? pickText(currentSegment.texts, ZH_KINDS) : "";

  // 整个视频是否已有英/中文字幕（用于「没有中文→询问生成」判断）
  const hasEn = segments.some((s) => EN_KINDS.some((k) => s.texts[k]));
  const hasZh = segments.some((s) => ZH_KINDS.some((k) => s.texts[k]));

  // 字幕变化时推给桌面字幕浮窗（始终同时推英/中，语言显示由字幕窗自己控制）
  useEffect(() => {
    if (!subtitleOpen) {
      window.echolearn?.updateSubtitle?.("", "", { video_id: null, can_generate_zh: false, translating: false });
      return;
    }
    window.echolearn?.updateSubtitle?.(enText, zhText, {
      video_id: video?.id ?? null,
      can_generate_zh: hasEn && !hasZh,
      translating,
    });
  }, [enText, zhText, subtitleOpen, video?.id, hasEn, hasZh, translating]);

  const generateZh = async () => {
    if (!video) return;
    setTranslating(true);
    try {
      const res = await translateVideo(video.id, "en2zh");
      setWatchTranslateId(res.task_id);
      toast.info("中文字幕翻译任务已创建，完成后自动跟上");
    } catch (e) {
      setTranslating(false);
      toast.error((e as Error).message);
    }
  };

  const toggleSubtitleWindow = () => {
    setSubtitleOpen((open) => {
      const next = !open;
      if (next) window.echolearn?.openSubtitleWindow?.();
      else window.echolearn?.closeSubtitleWindow?.();
      return next;
    });
  };

  // 监听翻译任务完成 → 重新拉取片段让中文出现
  useEffect(() => {
    if (!watchTranslateId) return;
    const t = tasks.find((x) => x.id === watchTranslateId);
    if (t?.status === "succeeded") {
      setWatchTranslateId(null);
      setTranslating(false);
      if (video) fetchSegments(video.id).then(setSegments).catch(() => {});
    } else if (t?.status === "failed") {
      setWatchTranslateId(null);
      setTranslating(false);
      toast.error("中文字幕翻译失败");
    }
  }, [tasks, watchTranslateId, video]);

  const report = () => {
    const seconds = Math.round((Date.now() - sessionStart.current) / 1000);
    sessionStart.current = Date.now();
    if (seconds > 0) logImmersion(video?.id ?? null, seconds).catch(() => {});
  };

  const onEnded = () => {
    report();
    setIdx((i) => (i + 1) % Math.max(videos.length, 1));
  };

  const toggle = () => {
    const el = videoRef.current;
    if (!el) return;
    if (el.paused) {
      el.play().catch(() => {});
      setPlaying(true);
    } else {
      el.pause();
      setPlaying(false);
    }
  };

  // 视频加载失败（文件缺失/后端中断等）：自动跳到下一个，避免卡死无法续播
  const handleError = () => {
    errStreak.current += 1;
    if (videos.length > 1 && errStreak.current < videos.length) {
      setIdx((i) => (i + 1) % videos.length);
    } else {
      errStreak.current = 0;
      setLoadError(true);
    }
  };

  const retry = () => {
    errStreak.current = 0;
    setLoadError(false);
    setReloadKey((k) => k + 1); // 强制重新加载当前视频
  };

  const next = () => {
    report();
    setIdx((i) => (i + 1) % Math.max(videos.length, 1));
  };

  const prev = () => {
    report();
    setIdx((i) => (i - 1 + Math.max(videos.length, 1)) % Math.max(videos.length, 1));
  };

  const seekSentence = (delta: number) => {
    if (!segments.length) return;
    // 用 currentTime（字幕显示所依据的时间）定位当前句，避免 el.currentTime 比
    // 显示时间快半拍导致「上句」退回到当前句而非上一句
    const cur = findSegmentIndex(segments, currentTime);
    const target = Math.max(0, Math.min(segments.length - 1, cur + delta));
    const el = videoRef.current;
    if (el) {
      el.currentTime = segments[target].start;
      setCurrentTime(segments[target].start); // 立即同步字幕显示
    }
  };

  // 桌面字幕窗的播放控制（上一部/下一部/上句/下句/暂停/生成中文）
  const ctlRef = useRef({ toggle, next, prev, seekSentence, generateZh });
  ctlRef.current = { toggle, next, prev, seekSentence, generateZh };
  useEffect(() => {
    return window.echolearn?.onSubtitleControl?.((command) => {
      const h = ctlRef.current;
      if (command === "toggle") h.toggle();
      else if (command === "next") h.next();
      else if (command === "prev") h.prev();
      else if (command === "next-sentence") h.seekSentence(1);
      else if (command === "prev-sentence") h.seekSentence(-1);
      else if (command === "translate") h.generateZh();
    });
  }, []);

  const close = () => {
    report();
    window.echolearn?.closeSubtitleWindow?.();
    window.echolearn?.closeMiniPlayer?.();
  };

  const minimize = () => window.echolearn?.minimizeMiniPlayer?.();

  return (
    <div className="flex h-screen flex-col bg-black text-white">
      {/* 标题栏：拖拽区 + 最小化/关闭 */}
      <div className="titlebar-drag flex shrink-0 items-center gap-2 px-3 py-1.5 text-xs">
        <span className="truncate font-medium">{video?.title ?? "背景播放"}</span>
        {videos.length > 0 && (
          <span className="shrink-0 text-white/50">
            {idx + 1}/{videos.length}
          </span>
        )}
        <div className="flex-1" />
        <button
          type="button"
          className="titlebar-no-drag flex h-6 w-6 items-center justify-center rounded text-white/70 hover:bg-white/10"
          title="最小化"
          onClick={minimize}
        >
          <Minus className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          className="titlebar-no-drag flex h-6 w-6 items-center justify-center rounded text-white/70 hover:bg-white/10"
          title="关闭背景播放"
          onClick={close}
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* 视频区 */}
      <div className="relative min-h-0 flex-1 bg-black">
        {video ? (
          <video
            ref={videoRef}
            key={`${video.id}-${reloadKey}`}
            src={withToken(`${API_BASE}/videos/${video.id}/file`)}
            autoPlay
            className="h-full w-full object-contain"
            onEnded={onEnded}
            onError={handleError}
            onPlay={() => {
              errStreak.current = 0;
              setLoadError(false);
              setPlaying(true);
            }}
            onPause={() => setPlaying(false)}
            onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
          />
        ) : (
          <p className="p-4 text-xs text-white/60">素材库为空，先到「素材库」添加视频。</p>
        )}
        {loadError && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-black/85">
            <p className="text-xs text-white/70">视频无法播放（文件可能缺失或正在下载）</p>
            <button
              type="button"
              className="rounded border border-white/30 px-3 py-1 text-xs text-white hover:bg-white/10"
              onClick={retry}
            >
              重试
            </button>
          </div>
        )}
      </div>

      {/* 控制条 */}
      <div className="flex shrink-0 items-center gap-1 px-2 py-1.5">
        <button
          type="button"
          className="flex h-7 w-7 items-center justify-center rounded text-white/80 hover:bg-white/10"
          onClick={toggle}
          disabled={!video}
          title="播放/暂停"
        >
          {playing ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
        </button>
        <button
          type="button"
          className="flex h-7 w-7 items-center justify-center rounded text-white/80 hover:bg-white/10"
          onClick={next}
          disabled={!video}
          title="下一个"
        >
          <SkipForward className="h-4 w-4" />
        </button>
        <button
          type="button"
          className={`flex h-7 items-center gap-1 rounded px-1.5 text-xs ${subtitleOpen ? "text-white/90" : "text-white/40"} hover:bg-white/10`}
          onClick={toggleSubtitleWindow}
          title={subtitleOpen ? "关闭桌面字幕浮窗" : "打开桌面字幕浮窗"}
        >
          <Captions className="h-4 w-4" />
          字幕
        </button>
        <span className="ml-1 truncate text-xs text-white/50">{video?.title}</span>
      </div>
    </div>
  );
}
