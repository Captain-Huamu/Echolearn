/** 播放器页：视频区（完整适配）+ 右侧多轨字幕列表 + 自定义控制条 + 快捷键。 */

import { ArrowLeft, Download } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { API_BASE, withToken } from "@/lib/api/client";
import { alignVideo, exportSubtitles, fetchSegments, type SegmentOut } from "@/lib/api/subtitles";
import { fetchVideo } from "@/lib/api/videos";
import { usePlayerSettings } from "@/stores/playerSettings";
import { useTasksStore } from "@/stores/tasks";
import { toast } from "@/stores/toast";
import type { VideoDetail } from "@/types/video";
import { ControlBar, RATE_STEPS } from "./ControlBar";
import { SubtitleList } from "./SubtitleList";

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

export function PlayerPage() {
  const { id } = useParams<{ id: string }>();
  const videoId = Number(id);
  // 生词本出处跳转：?seg=N 定位到第 N 句并播放一次该句区间
  const [searchParams] = useSearchParams();
  const segParam = searchParams.get("seg");
  const segTarget = segParam !== null ? Number(segParam) : null;

  const videoRef = useRef<HTMLVideoElement>(null);
  const [video, setVideo] = useState<VideoDetail | null>(null);
  const [segments, setSegments] = useState<SegmentOut[]>([]);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  // 视频原始宽高比（loadedmetadata 后更新；默认 16:9）
  const [videoAspect, setVideoAspect] = useState(16 / 9);
  const [playing, setPlaying] = useState(false);
  const [abA, setAbA] = useState<number | null>(null);
  const [abB, setAbB] = useState<number | null>(null);
  const [sentenceLoop, setSentenceLoop] = useState(false);

  const { selectedKinds, toggleKind, playbackRate, setPlaybackRate, setSelectedKinds } =
    usePlayerSettings();

  // 加载视频信息与对齐片段
  const load = useCallback(async () => {
    try {
      setVideo(await fetchVideo(videoId));
      setSegments(await fetchSegments(videoId));
    } catch (err) {
      toast.error((err as Error).message);
    }
  }, [videoId]);

  useEffect(() => {
    load();
  }, [load]);

  // 修复：对齐/断句任务完成后自动刷新片段与视频详情（此前只 toast 提示手动刷新，
  // 用户切「AI 语义」后看到的仍是旧片段，误以为没生效）
  const tasks = useTasksStore((s) => s.tasks);
  const alignDoneRef = useRef<string | null>(null);
  useEffect(() => {
    for (const t of tasks) {
      if (
        t.status === "succeeded" &&
        t.metadata?.video_id === videoId &&
        t.title.includes("对齐") &&
        alignDoneRef.current !== t.id
      ) {
        alignDoneRef.current = t.id;
        load().then(() => toast.info("分段已更新"));
      }
    }
  }, [tasks, videoId, load]);

  // 出处定位：片段加载后跳到目标句并播放一次该句
  const segJumpedRef = useRef(false);
  useEffect(() => {
    if (segTarget === null || segJumpedRef.current || !segments.length) return;
    segJumpedRef.current = true;
    const seg = segments.find((s) => s.index === segTarget) ?? null;
    if (!seg) return;
    const el = videoRef.current;
    if (!el) return;
    el.currentTime = seg.start;
    el.play().catch(() => {});
    // 播到句尾暂停（播一次该句）
    const stopCheck = window.setInterval(() => {
      if (el.currentTime >= seg.end) {
        el.pause();
        window.clearInterval(stopCheck);
      }
    }, 100);
  }, [segments, segTarget]);

  // 同步倍速到 video 元素
  useEffect(() => {
    if (videoRef.current) videoRef.current.playbackRate = playbackRate;
  }, [playbackRate]);

  const currentIndex = useMemo(
    () => findSegmentIndex(segments, currentTime),
    [segments, currentTime]
  );
  const currentSegment = currentIndex >= 0 ? segments[currentIndex] : null;

  const seek = useCallback((t: number) => {
    if (videoRef.current) {
      videoRef.current.currentTime = t;
      setCurrentTime(t);
    }
  }, []);

  const togglePlay = useCallback(() => {
    const el = videoRef.current;
    if (!el) return;
    if (el.paused) {
      el.play().catch(() => {});
    } else {
      el.pause();
    }
  }, []);

  /** 跳到上/下一句。 */
  const jumpSegment = useCallback(
    (delta: number) => {
      if (!segments.length) return;
      const idx = Math.max(0, Math.min(segments.length - 1, currentIndex + delta));
      seek(segments[idx].start);
    },
    [segments, currentIndex, seek]
  );

  /** S 键：循环切换倍速。 */
  const cycleRate = useCallback(() => {
    const idx = RATE_STEPS.indexOf(playbackRate);
    const next = RATE_STEPS[(idx + 1) % RATE_STEPS.length];
    setPlaybackRate(next);
    toast.info(`倍速：${next}x`);
  }, [playbackRate, setPlaybackRate]);

  // 快捷键：空格 播放/暂停，←/→ 上/下一句，R 重播本句，S 调速
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // 输入框聚焦时不劫持按键
      if ((e.target as HTMLElement).tagName === "INPUT" && (e.target as HTMLInputElement).type === "text") return;
      switch (e.code) {
        case "Space":
          e.preventDefault();
          togglePlay();
          break;
        case "ArrowLeft":
          e.preventDefault();
          jumpSegment(-1);
          break;
        case "ArrowRight":
          e.preventDefault();
          jumpSegment(1);
          break;
        case "KeyR":
          if (currentSegment) seek(currentSegment.start);
          break;
        case "KeyS":
          cycleRate();
          break;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [togglePlay, jumpSegment, cycleRate, currentSegment, seek]);

  // 播放过程中的循环逻辑：A-B 区间循环优先，其次单句循环
  const handleTimeUpdate = () => {
    const el = videoRef.current;
    if (!el) return;
    const t = el.currentTime;
    if (abA !== null && abB !== null && abB > abA && t >= abB) {
      seek(abA);
      return;
    }
    if (sentenceLoop && currentSegment && t >= currentSegment.end) {
      seek(currentSegment.start);
      return;
    }
    setCurrentTime(t);
  };

  const handleAlign = async () => {
    try {
      await alignVideo(videoId);
      toast.info("对齐任务已创建，完成会自动刷新片段");
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  const handleExport = async () => {
    const kinds = video?.tracks.map((t) => t.kind) ?? [];
    if (!kinds.length) {
      toast.error("没有可导出的字幕轨");
      return;
    }
    try {
      const res = await exportSubtitles(videoId, kinds, "srt", "merged");
      toast.info(`已导出：${res.downloads.map((d) => d.split("/").pop()).join("、")}`);
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  // 只提供已对齐出文本的轨，避免勾选空轨后看不到任何内容
  // 注意：这些 hooks 必须在 `if (!video) return` 之前，否则 React 报「hooks 数量不一致」
  const availableKinds = useMemo(
    () => [...new Set(segments.flatMap((s) => Object.keys(s.texts)))],
    [segments]
  );
  const preferred = selectedKinds.filter((k) => availableKinds.includes(k));
  const effectiveKinds = useMemo(
    () => (preferred.length > 0 ? preferred : availableKinds),
    [preferred, availableKinds]
  );
  const usableTracks = useMemo(
    () => (video ? video.tracks.filter((t) => availableKinds.includes(t.kind)) : []),
    [video, availableKinds]
  );
  // 传给 SubtitleList 的轨信息（memo 化，避免每次 timeupdate 新建数组触发重渲染）
  const trackInfos = useMemo(
    () => usableTracks.map((t) => ({ kind: t.kind, source: t.source })),
    [usableTracks]
  );

  // 拖动排序：更新本视频轨的相对顺序，保留其它视频才有的全局偏好轨
  const reorderKinds = useCallback(
    (ordered: string[]) => {
      const others = selectedKinds.filter((k) => !availableKinds.includes(k));
      setSelectedKinds([...ordered, ...others]);
    },
    [selectedKinds, availableKinds, setSelectedKinds]
  );

  if (!video) return <p className="text-muted-foreground">加载中…</p>;

  return (
    <div className="flex h-full flex-col gap-3">
      {/* 顶部栏 */}
      <div className="flex items-center gap-3">
        <Link to={`/library/${videoId}`}>
          <Button variant="ghost" size="icon">
            <ArrowLeft className="h-4 w-4" />
          </Button>
        </Link>
        <h2 className="flex-1 truncate text-lg font-bold">{video.title}</h2>
        <Link to={`/dictation/${videoId}`}>
          <Button variant="secondary" size="sm">
            开始听写
          </Button>
        </Link>
        <Button variant="outline" size="sm" onClick={handleAlign}>
          重新对齐
        </Button>
        <Button variant="outline" size="sm" onClick={handleExport}>
          <Download className="h-4 w-4" />
          导出 SRT
        </Button>
      </div>

      <div className="flex min-h-0 flex-1 gap-4">
        {/* 左：视频 + 字幕层 + 控制条 */}
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          {/* 视频容器：按原始宽高比完整适配（object-fit contain，黑边不裁切） */}
          <div
            className="mx-auto max-h-[65vh] w-full overflow-hidden rounded-lg bg-black"
            style={{ aspectRatio: `${videoAspect}` }}
          >
            <video
              ref={videoRef}
              src={withToken(`${API_BASE}/videos/${videoId}/file`)}
              className="h-full w-full"
              style={{ objectFit: "contain" }}
              onTimeUpdate={handleTimeUpdate}
              onLoadedMetadata={(e) => {
                setDuration(e.currentTarget.duration);
                const v = e.currentTarget;
                if (v.videoWidth && v.videoHeight) setVideoAspect(v.videoWidth / v.videoHeight);
              }}
              onPlay={() => setPlaying(true)}
              onPause={() => setPlaying(false)}
              onError={() => toast.error("视频加载失败：文件可能缺失或已损坏")}
              onClick={togglePlay}
            />
          </div>
          <ControlBar
            playing={playing}
            currentTime={currentTime}
            duration={duration}
            abA={abA}
            abB={abB}
            sentenceLoop={sentenceLoop}
            onTogglePlay={togglePlay}
            onSeekRatio={(r) => seek(r * duration)}
            onSetA={() => setAbA(currentTime)}
            onSetB={() => setAbB(currentTime)}
            onClearAB={() => {
              setAbA(null);
              setAbB(null);
            }}
            onToggleSentenceLoop={() => setSentenceLoop(!sentenceLoop)}
          />
          <p className="text-xs text-muted-foreground">
            快捷键：空格 播放/暂停 · ←/→ 上/下一句 · R 重播本句 · S 循环调速
          </p>
        </div>

        {/* 右：字幕列表（占满整列高度，最大化字幕展示空间） */}
        <div className="min-h-0 w-80 shrink-0 overflow-hidden rounded-lg border p-2">
          {segments.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-2 p-4 text-center text-sm text-muted-foreground">
              <p>暂无对齐字幕</p>
              <Button variant="outline" size="sm" onClick={handleAlign}>
                执行字幕对齐
              </Button>
            </div>
          ) : (
            <SubtitleList
              segments={segments}
              currentIndex={currentIndex}
              tracks={trackInfos}
              selectedKinds={effectiveKinds}
              onToggleKind={toggleKind}
              onSeek={seek}
              onReorder={reorderKinds}
            />
          )}
        </div>
      </div>
    </div>
  );
}
