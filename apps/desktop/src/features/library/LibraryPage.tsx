/** 素材库页面：卡片网格 + 搜索 + 删除确认 + 添加素材对话框。 */

import { ChevronDown, Film, Pencil, Play, Plus, RotateCcw, Search, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/EmptyState";
import { useTasksStore } from "@/stores/tasks";
import { Input } from "@/components/ui/input";
import { batchAction, deleteVideo, downloadVideo, fetchVideos, redownloadFailed, resegmentDegraded, setVideoAlbum } from "@/lib/api/videos";
import { createAlbum, deleteAlbum, fetchAlbums, renameAlbum, type Album } from "@/lib/api/albums";
import { toast } from "@/stores/toast";
import type { TrackFlags, VideoSummary } from "@/types/video";
import { API_BASE } from "@/lib/api/client";
import { AddVideoDialog, formatDuration } from "./AddVideoDialog";

/** 字幕轨状态标签定义（label + 对应 track_flags 键） */
const TRACK_LABELS: { key: keyof TrackFlags; label: string }[] = [
  { key: "original", label: "原始" },
  { key: "cc", label: "CC" },
  { key: "ocr", label: "OCR" },
  { key: "asr", label: "AI听写" },
  { key: "ai_translate", label: "AI翻译" },
];

/** AI 断句校准模式标签（素材库卡片「AI 断句」徽章后缀与悬浮说明） */
const ALIGN_CORRECTION_LABEL: Record<string, string> = {
  llm: "微校准",
  ocr: "精校准",
  none: "无校对",
};

function AlignBadge({ video }: { video: VideoSummary }) {
  if (video.align_mode === "llm") {
    const corr = video.align_correction ? ALIGN_CORRECTION_LABEL[video.align_correction] : undefined;
    return (
      <Badge
        variant="outline"
        className="border-violet-500/50 text-violet-500"
        title={`AI 语义断句${corr ? ` · ${corr}` : ""} · 来源 ${video.align_provider ?? "未标注"}`}
      >
        AI 断句{corr ? `·${corr}` : ""}
      </Badge>
    );
  }
  if (video.align_mode === "heuristic") {
    return (
      <Badge variant="muted" title="AI 语义断句未成功，已降级启发式断句">
        启发式断句
      </Badge>
    );
  }
  return null;
}

function TrackBadges({ flags }: { flags: TrackFlags }) {
  return (
    <div className="flex flex-wrap gap-1">
      {TRACK_LABELS.map(({ key, label }) => (
        <Badge key={key} variant={flags[key] ? "success" : "muted"}>
          {label}
        </Badge>
      ))}
    </div>
  );
}

function VideoCard({
  video,
  onDelete,
  refreshTick,
  albums,
  onMoveToAlbum,
  onOpenBatchSpace,
}: {
  video: VideoSummary;
  onDelete: (id: number) => void;
  refreshTick: number;
  albums: Album[];
  onMoveToAlbum: (videoId: number, albumId: number | null) => void;
  onOpenBatchSpace: (mid: string) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  // 关联的运行中任务（按 metadata.video_id 匹配），用于卡片内迷你进度条
  const tasks = useTasksStore((s) => s.tasks);
  const activeTask = tasks.find(
    (t) =>
      (t.status === "running" || t.status === "pending") &&
      t.metadata?.video_id === video.id
  );

  const handleDelete = async () => {
    try {
      await deleteVideo(video.id);
      toast.info(`已删除「${video.title}」`);
      onDelete(video.id);
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  const handleRedownload = async () => {
    if (!video.source_url) return;
    try {
      await downloadVideo(video.source_url, video.part_index ?? 1, "");
      toast.info("已开始重新下载（断点续传），可在任务中心查看进度");
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  return (
    <div className="group relative overflow-hidden rounded-lg border bg-card">
      <Link to={`/library/${video.id}`}>
        {/* 封面（refreshTick 防浏览器缓存旧图） */}
        <div className="flex h-36 items-center justify-center bg-muted">
          {video.cover_url ? (
            <img
              src={`${API_BASE}${video.cover_url}?t=${refreshTick}`}
              alt={video.title}
              className="h-full w-full object-cover"
            />
          ) : (
            <Film className="h-10 w-10 text-muted-foreground" />
          )}
        </div>
        {/* 下载/处理中：迷你进度条 */}
        {activeTask && (
          <div className="border-b bg-muted/50 px-3 py-1.5">
            <div className="mb-0.5 flex justify-between text-xs text-muted-foreground">
              <span className="truncate">{activeTask.stage || activeTask.title}</span>
              <span>{Math.round(activeTask.percent)}%</span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-secondary">
              <div
                className="h-full bg-blue-500 transition-all"
                style={{ width: `${activeTask.percent}%` }}
              />
            </div>
          </div>
        )}
        <div className="space-y-2 p-3">
          <p className="line-clamp-2 min-h-10 text-sm font-medium">{video.title}</p>
          <div className="flex items-center justify-between gap-1 text-xs text-muted-foreground">
            <span className="flex min-w-0 items-center gap-1">
              <span>{video.source_type === "bilibili" ? "B站" : "本地"}</span>
              {video.uploader_name && video.uploader_mid && (
                <button
                  type="button"
                  className="max-w-24 truncate rounded-full border bg-secondary px-2 py-0.5 text-xs hover:bg-accent"
                  title={`反推 UP 主「${video.uploader_name}」并批量下载其视频`}
                  onClick={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    onOpenBatchSpace(video.uploader_mid!);
                  }}
                >
                  {video.uploader_name}
                </button>
              )}
              {video.uploader_name && !video.uploader_mid && (
                <Badge variant="secondary" className="truncate">{video.uploader_name}</Badge>
              )}
              {/* 专辑：直接在来源/UP主/专辑这一行选择，不另开一行 */}
              <select
                className="max-w-28 truncate rounded border border-input bg-background px-1 py-0.5 text-xs"
                value={video.album_id ?? ""}
                title="移入专辑"
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                }}
                onChange={(e) => {
                  const v = e.target.value;
                  onMoveToAlbum(video.id, v === "" ? null : Number(v));
                }}
              >
                <option value="">未归类</option>
                {albums.map((a) => (
                  <option key={a.id} value={a.id}>{a.name}</option>
                ))}
              </select>
            </span>
            <span>{formatDuration(video.duration)}</span>
          </div>
          <TrackBadges flags={video.track_flags} />
          <AlignBadge video={video} />
          {/* 下载失败：仅在没有运行中任务时提示（下载中由上方迷你进度条表示，避免误标失败） */}
          {!video.has_file && !activeTask && (
            <div className="flex items-center justify-between gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-2 py-1.5">
              <span className="text-xs font-medium text-amber-500">下载失败</span>
              <Button
                size="sm"
                variant="outline"
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  handleRedownload();
                }}
              >
                重新下载
              </Button>
            </div>
          )}
          {video.dictation?.practiced && (
            <div className="space-y-1" title={`听写进度 ${video.dictation.percent}%`}>
              <div className="flex items-center justify-between text-xs text-muted-foreground">
                <span>已练至第 {video.dictation.last_index}/{video.dictation.total} 句</span>
                <span>{video.dictation.percent}%</span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-secondary">
                <div
                  className="h-full bg-primary transition-all"
                  style={{ width: `${video.dictation.percent}%` }}
                />
              </div>
            </div>
          )}
        </div>
      </Link>

      {/* 播放 + 删除按钮（悬停显示，删除需二次确认） */}
      <div className="absolute right-2 top-2 hidden items-center gap-1 group-hover:flex">
        <Link to={`/player/${video.id}`}>
          <Button size="icon" title="播放">
            <Play className="h-4 w-4" />
          </Button>
        </Link>
        {confirming ? (
          <div className="flex gap-1">
            <Button variant="destructive" size="sm" onClick={handleDelete}>
              确认删除
            </Button>
            <Button variant="outline" size="sm" onClick={() => setConfirming(false)}>
              取消
            </Button>
          </div>
        ) : (
          <Button variant="destructive" size="icon" onClick={() => setConfirming(true)}>
            <Trash2 className="h-4 w-4" />
          </Button>
        )}
      </div>
    </div>
  );
}

export function LibraryPage() {
  const [videos, setVideos] = useState<VideoSummary[]>([]);
  const [search, setSearch] = useState("");
  const [dialogOpen, setDialogOpen] = useState(false);
  // 「反推 UP 主」：素材卡点 UP 主 → 预填空间链接并打开批量下载
  const [batchSpace, setBatchSpace] = useState<string | null>(null);
  const [error, setError] = useState("");
  // 刷新计数：封面 URL 的 cache-busting 参数 & 触发卡片重渲染
  const [refreshTick, setRefreshTick] = useState(0);
  // 批量选择模式
  const [batchMode, setBatchMode] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  // 专辑
  const [albums, setAlbums] = useState<Album[]>([]);
  const [albumFilter, setAlbumFilter] = useState<number | "all" | "none">("all");
  // 专辑管理：新建 + 重命名（所有专辑均可编辑/删除）
  const [creatingAlbum, setCreatingAlbum] = useState(false);
  const [newAlbumName, setNewAlbumName] = useState("");
  const [renamingAlbumId, setRenamingAlbumId] = useState<number | null>(null);
  const [renamingAlbumName, setRenamingAlbumName] = useState("");
  const tasks = useTasksStore((s) => s.tasks);
  const runningCount = tasks.filter(
    (t) => t.status === "running" || t.status === "pending"
  ).length;
  // 正在下载/处理的视频 id（下载中不算「下载失败」）
  const downloadingIds = new Set(
    tasks
      .filter((t) => t.status === "running" || t.status === "pending")
      .map((t) => t.metadata?.video_id)
      .filter((id): id is number => typeof id === "number")
  );
  // 已见过的「已完成」下载/导入任务：用于只在下载完成时刷新封面（避免每 3 秒轮询
  // 都重拉 cover.jpg，刷屏访问日志）
  const completedTasksRef = useRef<Set<string>>(new Set());

  const toggleSelect = (id: number) => {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelected(next);
  };

  const runBatch = async (action: string, label: string, albumId?: number | null) => {
    if (selected.size === 0) return;
    if (action === "delete" && !confirm(`确定删除选中的 ${selected.size} 个视频？（文件与记录都会删除）`)) return;
    try {
      await batchAction([...selected], action, albumId);
      toast.info(`批量${label}任务已创建（${selected.size} 个，串行执行），进度见任务中心`);
      setBatchMode(false);
      setSelected(new Set());
      load();
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  const loadAlbums = useCallback(async () => {
    try {
      setAlbums(await fetchAlbums());
    } catch {
      // 专辑加载失败不阻塞素材库
    }
  }, []);

  const handleCreateAlbum = async () => {
    const name = newAlbumName.trim();
    if (!name) return;
    try {
      await createAlbum(name);
      toast.info(`已创建专辑「${name}」`);
      setNewAlbumName("");
      setCreatingAlbum(false);
      await loadAlbums();
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  const handleDeleteAlbum = async (a: Album) => {
    if (!confirm(`删除专辑「${a.name}」？其中的视频不会被删除，只会解除归类。`)) return;
    try {
      await deleteAlbum(a.id);
      toast.info(`已删除专辑「${a.name}」`);
      if (albumFilter === a.id) setAlbumFilter("all");
      await loadAlbums();
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  const handleRenameAlbum = async (id: number, name: string) => {
    const trimmed = name.trim();
    if (!trimmed) {
      setRenamingAlbumId(null);
      return;
    }
    try {
      await renameAlbum(id, trimmed);
      toast.info("已重命名专辑");
      setRenamingAlbumId(null);
      await loadAlbums();
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  const handleMoveToAlbum = async (videoId: number, albumId: number | null) => {
    try {
      await setVideoAlbum(videoId, albumId);
      toast.info(albumId == null ? "已移回未归类" : "已移入专辑");
      load();
      loadAlbums();
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  const handleBatchCreateAndMove = async () => {
    if (selected.size === 0) return;
    const name = window.prompt("新建专辑名称（选中视频将移入该专辑）：");
    if (!name?.trim()) return;
    try {
      const created = await createAlbum(name.trim());
      await loadAlbums();
      await runBatch("album", "移入专辑", created.id);
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  const handleRedownloadFailed = async () => {
    if (!confirm(`将串行重新下载 ${failedCount} 个下载失败的视频（逐个下载，耗时较长）？`)) return;
    try {
      await redownloadFailed();
      toast.info("重新下载失败项任务已创建，进度见任务中心");
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  const handleResegmentDegraded = async () => {
    if (!confirm(`将串行重新 AI 断句 ${degradedCount} 个视频（逐个调用 LLM，耗时较长）？`)) return;
    try {
      await resegmentDegraded();
      toast.info("重新断句任务已创建，进度见任务中心");
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  const openBatchSpace = (mid: string) => {
    setBatchSpace(`https://space.bilibili.com/${mid}`);
    setDialogOpen(true);
  };

  const load = useCallback(async () => {
    try {
      setVideos(await fetchVideos());
      setError("");
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  useEffect(() => {
    load();
    loadAlbums();
  }, [load, loadAlbums]);

  // 有任务在跑时每 3 秒自动刷新列表（标题/状态标签及时更新；封面不重拉）；
  // 专辑计数也一并刷新——下载自动归入 UP 主专辑后，专辑栏计数需跟着涨
  useEffect(() => {
    if (runningCount === 0) return;
    const timer = setInterval(() => {
      load();
      loadAlbums();
    }, 3000);
    return () => clearInterval(timer);
  }, [runningCount, load, loadAlbums]);

  // 只在下载/导入任务完成时刷新封面（封面可能刚生成/ffmpeg 抽帧兜底）——
  // 不在轮询里重拉，避免每 3 秒刷屏 cover.jpg 请求
  useEffect(() => {
    let bumped = false;
    for (const t of tasks) {
      if (
        t.status === "succeeded" &&
        (t.title.startsWith("下载视频") || t.title.startsWith("本地导入"))
      ) {
        if (!completedTasksRef.current.has(t.id)) {
          completedTasksRef.current.add(t.id);
          bumped = true;
        }
      }
    }
    if (bumped) {
      setRefreshTick(Date.now());
      // 最后一次任务结束后轮询已停，这里补一次视频 + 专辑计数刷新，确保计数与列表一致
      load();
      loadAlbums();
    }
  }, [tasks, load, loadAlbums]);

  const filtered = useMemo(
    () =>
      videos.filter((v) => {
        // 搜索：标题或 UP 主昵称
        const q = search.trim().toLowerCase();
        const matchQ =
          !q ||
          v.title.toLowerCase().includes(q) ||
          (v.uploader_name ?? "").toLowerCase().includes(q);
        // 专辑筛选
        const matchAlbum =
          albumFilter === "all" ||
          (albumFilter === "none" ? v.album_id === null : v.album_id === albumFilter);
        return matchQ && matchAlbum;
      }),
    [videos, search, albumFilter]
  );

  const albumName = (id: number | null) =>
    id == null ? undefined : albums.find((a) => a.id === id)?.name;

  // 下载失败（无视频文件且不在下载中）的数量，供「重新下载失败项」按钮
  const failedCount = videos.filter((v) => !v.has_file && !downloadingIds.has(v.id)).length;
  // AI 断句失败/未对齐（有文件但 align_mode != llm）的数量，供「重新断句失败项」按钮
  const degradedCount = videos.filter((v) => v.has_file && v.align_mode !== "llm").length;

  // 专辑折叠：全部模式下按专辑分组，可折叠避免某专辑过长
  const [collapsedAlbums, setCollapsedAlbums] = useState<Set<number | null>>(new Set());

  const toggleCollapse = (id: number | null) =>
    setCollapsedAlbums((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  const grouped = useMemo(() => {
    if (albumFilter !== "all") return null;
    const map = new Map<number | null, VideoSummary[]>();
    for (const v of filtered) {
      const k = v.album_id;
      if (!map.has(k)) map.set(k, []);
      map.get(k)!.push(v);
    }
    return [...map.entries()].sort(([a], [b]) => {
      if (a === null) return -1;
      if (b === null) return 1;
      return (albumName(a) ?? "").localeCompare(albumName(b) ?? "");
    });
  }, [filtered, albumFilter, albums]);

  return (
    <div className="space-y-4">
      {/* 顶部：标题 + 搜索 + 添加 */}
      <div className="flex items-center gap-3">
        <h2 className="text-xl font-bold">素材库</h2>
        <div className="relative flex-1">
          <Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
          <Input
            className="pl-9"
            placeholder="搜索标题或 UP 主…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        <Button variant={batchMode ? "secondary" : "outline"} onClick={() => {
          setBatchMode(!batchMode);
          setSelected(new Set());
        }}>
          {batchMode ? "退出批量" : "批量选择"}
        </Button>
        {failedCount > 0 && (
          <Button variant="outline" className="text-amber-500" onClick={handleRedownloadFailed}
            title="串行重新下载所有下载失败（无视频文件）的视频">
            <RotateCcw className="mr-1 h-4 w-4" />
            重新下载失败项（{failedCount}）
          </Button>
        )}
        {degradedCount > 0 && (
          <Button variant="outline" className="text-violet-500" onClick={handleResegmentDegraded}
            title="串行重新 AI 断句所有失败/未对齐的视频（断点继续）">
            <RotateCcw className="mr-1 h-4 w-4" />
            重新断句失败项（{degradedCount}）
          </Button>
        )}
        <Button onClick={() => { setBatchSpace(null); setDialogOpen(true); }}>
          <Plus className="h-4 w-4" />
          添加素材
        </Button>
      </div>

      {/* 专辑筛选栏：只要有视频就显示；「未归类」仅在有未归类视频时出现 */}
      {videos.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <button
            className={`rounded-md border px-2 py-1 ${albumFilter === "all" ? "bg-primary text-primary-foreground" : "hover:bg-accent"}`}
            onClick={() => setAlbumFilter("all")}
          >
            全部（{videos.length}）
          </button>
          {videos.some((v) => v.album_id === null) && (
            <button
              className={`rounded-md border px-2 py-1 ${albumFilter === "none" ? "bg-primary text-primary-foreground" : "hover:bg-accent"}`}
              onClick={() => setAlbumFilter("none")}
            >
              未归类（{videos.filter((v) => v.album_id === null).length}）
            </button>
          )}
          {albums.map((a) => (
            <div key={a.id} className="flex items-center overflow-hidden rounded-md border">
              <button
                className={`px-2 py-1 ${albumFilter === a.id ? "bg-primary text-primary-foreground" : "hover:bg-accent"}`}
                onClick={() => setAlbumFilter(a.id)}
              >
                {a.name}（{a.video_count}）
              </button>
              <button
                className="px-1 py-1 text-muted-foreground hover:text-foreground"
                title="重命名专辑"
                onClick={() => { setRenamingAlbumId(a.id); setRenamingAlbumName(a.name); }}
              >
                <Pencil className="h-3 w-3" />
              </button>
              <button
                className="px-1 py-1 text-muted-foreground hover:bg-destructive hover:text-destructive-foreground"
                title="删除专辑（不删视频）"
                onClick={() => handleDeleteAlbum(a)}
              >
                <X className="h-3 w-3" />
              </button>
            </div>
          ))}
          {/* 重命名专辑（内联输入） */}
          {renamingAlbumId !== null && (
            <div className="flex items-center gap-1">
              <input
                autoFocus
                className="h-6 w-32 rounded-md border border-input bg-background px-2 text-xs"
                value={renamingAlbumName}
                onChange={(e) => setRenamingAlbumName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") handleRenameAlbum(renamingAlbumId, renamingAlbumName);
                  if (e.key === "Escape") setRenamingAlbumId(null);
                }}
                onBlur={() => { if (!renamingAlbumName.trim()) setRenamingAlbumId(null); }}
              />
              <Button size="sm" className="h-6 px-2 text-xs" onClick={() => handleRenameAlbum(renamingAlbumId, renamingAlbumName)}>
                保存
              </Button>
            </div>
          )}
          {/* 自建专辑 */}
          {creatingAlbum ? (
            <input
              autoFocus
              className="h-6 w-32 rounded-md border border-input bg-background px-2 text-xs"
              placeholder="专辑名"
              value={newAlbumName}
              onChange={(e) => setNewAlbumName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") handleCreateAlbum();
                if (e.key === "Escape") { setCreatingAlbum(false); setNewAlbumName(""); }
              }}
              onBlur={() => { if (!newAlbumName.trim()) setCreatingAlbum(false); }}
            />
          ) : (
            <button
              className="rounded-md border border-dashed px-2 py-1 text-muted-foreground hover:bg-accent"
              onClick={() => setCreatingAlbum(true)}
            >
              + 新建专辑
            </button>
          )}
        </div>
      )}

      {error && (
        <div className="rounded-md border border-red-500 bg-red-950/30 p-3 text-sm text-red-400">
          无法连接后端：{error}
        </div>
      )}

      {/* 卡片网格 */}
      {filtered.length === 0 && !error ? (
        <EmptyState
          icon={Film}
          title={search ? "没有匹配的素材" : "素材库为空"}
          description="点击右上角「添加素材」，从 B 站链接下载或导入本地视频开始学习。"
          action={
            <Button onClick={() => { setBatchSpace(null); setDialogOpen(true); }}>
              <Plus className="h-4 w-4" /> 添加素材
            </Button>
          }
        />
      ) : grouped ? (
        <div className="space-y-4">
          {grouped.map(([albumId, vids]) => {
            const name = albumId === null ? "未归类" : (albumName(albumId) ?? `专辑 ${albumId}`);
            const collapsed = collapsedAlbums.has(albumId);
            return (
              <section key={String(albumId)} className="space-y-2">
                <button
                  type="button"
                  className="flex w-full items-center gap-2 rounded-md border bg-muted/40 px-3 py-2 text-sm font-medium hover:bg-accent"
                  onClick={() => toggleCollapse(albumId)}
                >
                  <ChevronDown className={`h-4 w-4 transition-transform ${collapsed ? "-rotate-90" : ""}`} />
                  <span>{name}</span>
                  <span className="text-muted-foreground">（{vids.length}）</span>
                </button>
                {!collapsed && (
                  <div className="grid grid-cols-2 gap-4 lg:grid-cols-3 xl:grid-cols-4">
                    {vids.map((v) => (
                      <div key={v.id} className="relative">
                        {batchMode && (
                          <label className="absolute left-2 top-2 z-10 flex h-6 w-6 items-center justify-center rounded border bg-card shadow">
                            <input
                              type="checkbox"
                              checked={selected.has(v.id)}
                              onChange={() => toggleSelect(v.id)}
                            />
                          </label>
                        )}
                        <VideoCard
                          video={v}
                          onDelete={(id) => setVideos((prev) => prev.filter((p) => p.id !== id))}
                          refreshTick={refreshTick}
                          albums={albums}
                          onMoveToAlbum={handleMoveToAlbum}
                          onOpenBatchSpace={openBatchSpace}
                        />
                      </div>
                    ))}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-3 xl:grid-cols-4">
          {filtered.map((v) => (
            <div key={v.id} className="relative">
              {batchMode && (
                <label className="absolute left-2 top-2 z-10 flex h-6 w-6 items-center justify-center rounded border bg-card shadow">
                  <input
                    type="checkbox"
                    checked={selected.has(v.id)}
                    onChange={() => toggleSelect(v.id)}
                  />
                </label>
              )}
              <VideoCard
                video={v}
                onDelete={(id) => setVideos((prev) => prev.filter((p) => p.id !== id))}
                refreshTick={refreshTick}
                albums={albums}
                onMoveToAlbum={handleMoveToAlbum}
                onOpenBatchSpace={openBatchSpace}
              />
            </div>
          ))}
        </div>
      )}

      {/* 批量操作底栏（批量选择模式下浮现） */}
      {batchMode && (
        <div className="sticky bottom-4 z-20 mx-auto flex w-fit flex-wrap items-center gap-2 rounded-lg border bg-card px-4 py-2 shadow-lg">
          <span className="text-sm">已选 {selected.size} 个</span>
          <Button size="sm" variant="outline"
            onClick={() => setSelected(new Set(filtered.map((v) => v.id)))}
            title="选中当前筛选/搜索结果下的全部视频">
            全选
          </Button>
          <Button size="sm" variant="outline" onClick={() => setSelected(new Set())}>
            清空
          </Button>
          <Button size="sm" variant="outline" onClick={() => runBatch("ocr", "OCR")}
            title="本地 CPU 逐帧识别，约 1~2 秒/帧，长视频较久">
            OCR 识别
          </Button>
          <span className="text-xs text-muted-foreground">（OCR 约 1~2s/帧，较慢）</span>
          <Button size="sm" variant="outline" onClick={() => runBatch("transcribe", "Whisper 听写")}>
            Whisper 听写
          </Button>
          <Button size="sm" variant="outline" onClick={() => runBatch("translate", "翻译")}>
            AI 翻译
          </Button>
          <Button size="sm" variant="outline" onClick={() => runBatch("resegment", "AI 断句")}
            title="调用 AI 语义断句，有缓存零成本">
            AI 断句
          </Button>
          <span className="text-xs text-muted-foreground">（有缓存零成本）</span>
          {/* 移入专辑 */}
          <select
            className="h-8 rounded-md border border-input bg-background px-2 text-xs"
            value=""
            onChange={(e) => {
              const v = e.target.value;
              if (v === "") return;
              runBatch("album", "移入专辑", v === "none" ? null : Number(v));
            }}
          >
            <option value="">移入专辑…</option>
            <option value="none">未归类</option>
            {albums.map((a) => (
              <option key={a.id} value={a.id}>{a.name}</option>
            ))}
          </select>
          <Button size="sm" variant="outline" onClick={handleBatchCreateAndMove}
            title="新建一个专辑，并把选中视频移入其中">
            ＋ 新建专辑并移入
          </Button>
          <Button size="sm" variant="destructive" onClick={() => runBatch("delete", "删除")}>
            删除
          </Button>
        </div>
      )}

      <AddVideoDialog open={dialogOpen} onClose={() => setDialogOpen(false)} onAdded={load} initialBatchSpace={batchSpace} />
    </div>
  );
}
